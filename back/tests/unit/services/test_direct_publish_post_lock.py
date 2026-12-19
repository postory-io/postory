"""A direct publish takes the post's row lock and reads the post under it.

``dispatch_direct_publish`` took only the advisory delivery lock
and built the delivery from the caller's in-memory post, so a delete committed
between the caller's read and the insert (another tab, a chat's Cancel) left a
queued send for a post the user had deleted. Every deleter locks the post's row
(``posts/locking.lock_post``) and refuses while a delivery is pending, so the
dispatch taking that same lock first closes the gap.

The race is driven deterministically: the post row is deleted (or edited) with
plain SQL while the caller still holds its stale ORM copy — exactly what the
caller sees when the other session's commit lands between its read and the
dispatch.
"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.models.publish_task import PublishTask
from app.services import publish_failure_codes as failure_codes
from app.services.publish.direct import dispatch_direct_publish
from tests.factories import make_credit_purchase, make_post, make_publish_task, make_user, make_x_connection

pytestmark = pytest.mark.db


@pytest.fixture()
def draft(db):
    user = make_user(db)
    conn = make_x_connection(db, user, platform_username="tester")
    post = make_post(db, user, content="the draft", status="draft", social_connection_id=conn.id)
    db.commit()
    return user, conn, post


@pytest.fixture()
def dispatched(monkeypatch) -> list[dict]:
    sent: list[dict] = []

    def fake_delay(**kwargs):
        sent.append(kwargs)
        return SimpleNamespace(id=f"celery-{len(sent)}")

    monkeypatch.setattr("app.tasks.publisher.publish_post_task.delay", fake_delay)
    monkeypatch.setattr("app.services.task_redis.try_acquire_publish_task", lambda *a, **k: None)
    return sent


def _delete_behind_the_caller(db, post) -> None:
    """Another session's committed delete: the row goes, the caller's copy stays."""
    db.execute(text("DELETE FROM posts WHERE id = :id"), {"id": post.id})


def _rows(db, post) -> int:
    return db.query(PublishTask).filter(PublishTask.post_id == post.id).count()


def test_a_post_deleted_before_the_lock_is_not_dispatched(db, draft, dispatched):
    user, conn, post = draft
    charged: list[bool] = []
    _delete_behind_the_caller(db, post)

    with pytest.raises(HTTPException) as exc:
        dispatch_direct_publish(
            db, user, post, conn, created_via="web", on_created=lambda: charged.append(True),
        )

    assert exc.value.status_code == 404
    assert exc.value.detail == "Post not found"
    assert _rows(db, post) == 0
    assert dispatched == []
    assert charged == []


def test_a_present_post_is_dispatched_from_the_locked_row(db, draft, dispatched):
    """What goes out is the draft as it stands at the lock, not the caller's copy."""
    user, conn, post = draft
    db.execute(text("UPDATE posts SET content = 'edited elsewhere' WHERE id = :id"), {"id": post.id})

    row = dispatch_direct_publish(db, user, post, conn, created_via="web")

    assert row.status == "pending"
    assert [call["publish_task_id"] for call in dispatched] == [str(row.id)]
    assert dispatched[0]["text"] == "edited elsewhere"
    assert row.resolved_parts[0]["text"] == "edited elsewhere"


def test_the_post_row_lock_comes_before_the_delivery_lock(db, draft, dispatched, monkeypatch):
    """account → post row → delivery: the order schedule_post and reply sends take."""
    from app.services.posts import locking
    from app.services.publish import direct

    order: list[str] = []
    real_lock_post = locking.lock_post
    real_delivery_lock = direct.delivery_lock

    def spy_lock_post(*args, **kwargs):
        order.append("post")
        return real_lock_post(*args, **kwargs)

    def spy_delivery_lock(*args, **kwargs):
        order.append("delivery")
        return real_delivery_lock(*args, **kwargs)

    monkeypatch.setattr(locking, "lock_post", spy_lock_post)
    monkeypatch.setattr(direct, "delivery_lock", spy_delivery_lock)
    user, conn, post = draft

    dispatch_direct_publish(db, user, post, conn, created_via="web")

    assert order == ["post", "delivery"]


def test_a_replay_still_answers_with_its_row(db, draft, dispatched):
    user, conn, post = draft
    key = uuid4()
    first = dispatch_direct_publish(db, user, post, conn, created_via="web", idempotency_key=key)

    again = dispatch_direct_publish(db, user, post, conn, created_via="web", idempotency_key=key)

    assert again.id == first.id
    assert len(dispatched) == 1


def test_a_replay_answers_even_after_its_post_is_gone(db, draft, dispatched):
    """A lost response retried after the post was deleted is still the same delivery."""
    user, conn, post = draft
    key = uuid4()
    first = dispatch_direct_publish(db, user, post, conn, created_via="web", idempotency_key=key)
    db.execute(text("UPDATE publish_tasks SET status = 'success' WHERE id = :id"), {"id": first.id})
    _delete_behind_the_caller(db, post)

    again = dispatch_direct_publish(db, user, post, conn, created_via="web", idempotency_key=key)

    assert again.id == first.id
    assert len(dispatched) == 1


def test_frozen_mcp_parts_are_stored_as_passed(db, draft, dispatched):
    """The preview's fingerprinted parts win over the re-read draft."""
    user, conn, post = draft
    db.execute(text("UPDATE posts SET content = 'edited after preview' WHERE id = :id"), {"id": post.id})

    row = dispatch_direct_publish(
        db, user, post, conn, created_via="mcp", resolved_parts=[("approved in preview", [])],
    )

    assert [part["text"] for part in row.resolved_parts] == ["approved in preview"]


def test_a_batch_publish_locks_the_post_and_refuses_a_deleted_one(db, draft, dispatched, monkeypatch):
    """The composer's multi-account publish-now takes the same row lock."""
    from app.schemas.publish_tasks import PublishBatchRequest
    from app.services.posts import locking
    from app.services.publish.batch import dispatch_batch

    locked: list = []
    real_lock_post = locking.lock_post

    def spy_lock_post(db_, user_id, post_id):
        locked.append(post_id)
        return real_lock_post(db_, user_id, post_id)

    monkeypatch.setattr(locking, "lock_post", spy_lock_post)
    user, conn, post = draft
    make_credit_purchase(db, user, credits=100)
    dispatch_batch(db, user, PublishBatchRequest(post_id=post.id, connection_ids=[conn.id]))
    assert locked == [post.id] and len(dispatched) == 1
    db.execute(text("DELETE FROM publish_tasks WHERE post_id = :id"), {"id": post.id})
    dispatched.clear()
    _delete_behind_the_caller(db, post)

    with pytest.raises(HTTPException) as exc:
        dispatch_batch(db, user, PublishBatchRequest(post_id=post.id, connection_ids=[conn.id]))

    assert exc.value.status_code == 404
    assert _rows(db, post) == 0
    assert dispatched == []


# --------------------------------------------------------------------------- #
# The worker's last line: a saved post's delivery whose post is gone sends nothing.
# --------------------------------------------------------------------------- #
@pytest.fixture()
def platform(monkeypatch):
    import app.services.task_redis as task_redis

    calls: list[dict] = []

    async def fake_publish_to_x(**kwargs):
        calls.append(kwargs)
        return {"tweet_id": "id1", "permalink": "https://x.com/tester/status/id1"}

    monkeypatch.setattr("app.services.x_connector.publish_to_x", fake_publish_to_x)
    monkeypatch.setattr(task_redis, "set_publish_result", lambda *a, **k: None)
    monkeypatch.setattr(task_redis, "clear_publish_task", lambda *a, **k: None)
    monkeypatch.setattr("app.services.publish_failure_alert.notify_publish_failure", lambda *a, **kw: None)
    return calls


def _run(user, conn, post_id, row):
    from app.tasks.publisher import publish_post_task

    return publish_post_task.apply(
        args=[str(user.id), str(post_id), "x", str(conn.id), "the draft"],
        kwargs={"publish_task_id": str(row.id)},
    )


def test_the_worker_fails_a_delivery_whose_post_is_gone(db, draft, platform):
    user, conn, post = draft
    row = make_publish_task(
        db, user, post=post, connection=conn, created_via="web",
        resolved_parts=[{"text": "the draft", "media_ids": []}],
    )
    db.commit()
    _delete_behind_the_caller(db, post)

    result = _run(user, conn, post.id, row).get()

    db.refresh(row)
    assert platform == []
    assert result["status"] == "failed"
    assert row.status == "failed"
    assert row.failure_code == failure_codes.INTERNAL_ERROR
    assert row.last_error == "The post was deleted before it was sent."


def test_a_session_draft_with_no_post_row_still_sends(db, draft, platform):
    """Session publishes never had a post row — the guard is for saved posts only."""
    user, conn, _post = draft
    # Since a delivery's price is checked when it is sent: the owner can pay for it.
    make_credit_purchase(db, user, credits=100)
    session_post_id = uuid4()
    row = make_publish_task(
        db, user, post_id=session_post_id, connection=conn, created_via="session",
        resolved_parts=[{"text": "the draft", "media_ids": []}],
    )
    db.commit()

    _run(user, conn, session_post_id, row).get()

    db.refresh(row)
    assert len(platform) == 1
    assert row.status == "success"


def test_a_chain_with_live_parts_whose_post_is_gone_stops_with_what_went_out(db, draft, platform):
    from app.tasks.publisher.direct import _post_gone

    user, conn, post = draft
    row = make_publish_task(
        db, user, post=post, connection=conn, created_via="web", status="publishing",
        published_part_count=1, platform_post_ids=["id1"], platform_post_id="id1",
        resolved_parts=[{"text": "one", "media_ids": []}, {"text": "two", "media_ids": []}],
    )
    db.commit()
    _delete_behind_the_caller(db, post)
    recorded: list = []

    result = _post_gone(db, row, task_id="t", user_id=str(user.id), platform="x",
                        record=lambda *a, **k: recorded.append(a))

    db.refresh(row)
    assert result == {"status": "cancelled"}
    assert recorded == []
    assert platform == []
    assert row.status == "success"
    assert [part["text"] for part in row.resolved_parts] == ["one"]


# --------------------------------------------------------------------------- #
# POST /api/publish-tasks: a post id that does not resolve is never a session draft.
# --------------------------------------------------------------------------- #
@pytest.fixture()
def session_dispatched(monkeypatch) -> list[dict]:
    from app.services.publish import session_direct

    sent: list[dict] = []

    def fake_delay(**kwargs):
        sent.append(kwargs)
        return SimpleNamespace(id=f"celery-{len(sent)}")

    monkeypatch.setattr(session_direct.publish_post_task, "delay", fake_delay)
    monkeypatch.setattr(session_direct, "try_acquire_publish_task", lambda *a, **k: True)
    monkeypatch.setattr(session_direct, "get_user_publish_tasks", lambda *a, **k: set())
    return sent


def _request(conn, post_id):
    from app.schemas.publish_tasks import PublishTaskRequest

    return PublishTaskRequest(
        post_id=post_id, connection_id=conn.id, text="the composer's text", platform="x",
    )


def test_a_deleted_post_id_is_a_404_not_a_session_draft(db, draft, dispatched, session_dispatched):
    """No row is a 404, never a never-saved session draft dispatched with the request's text."""
    from app.services.publish.request_dispatch import create_publish_request

    user, conn, post = draft
    make_credit_purchase(db, user, credits=100)
    _delete_behind_the_caller(db, post)

    with pytest.raises(HTTPException) as exc:
        create_publish_request(_request(conn, post.id), user, db)

    assert exc.value.status_code == 404
    assert exc.value.detail == "Post not found"
    assert _rows(db, post) == 0
    assert dispatched == [] and session_dispatched == []


def test_another_users_post_id_is_a_404(db, draft, dispatched, session_dispatched):
    from app.services.publish.request_dispatch import create_publish_request

    _owner, _conn, post = draft
    other = make_user(db)
    other_conn = make_x_connection(db, other, platform_username="other")
    make_credit_purchase(db, other, credits=100)

    with pytest.raises(HTTPException) as exc:
        create_publish_request(_request(other_conn, post.id), other, db)

    assert exc.value.status_code == 404
    assert _rows(db, post) == 0
    assert dispatched == [] and session_dispatched == []


def test_a_session_board_post_still_publishes_as_a_session_draft(db, draft, dispatched, session_dispatched):
    from app.services.publish.request_dispatch import create_publish_request
    from tests.support.session_drafts import seed_session_post

    user, conn, _post = draft
    make_credit_purchase(db, user, credits=100)
    session_post_id = uuid4()
    seed_session_post(db, user.id, session_post_id)

    response = create_publish_request(_request(conn, session_post_id), user, db)

    row = db.get(PublishTask, response.publish_task_id)
    assert row.created_via == "session" and row.post_id == session_post_id
    assert [call["text"] for call in session_dispatched] == ["the composer's text"]
    assert dispatched == []


def test_another_users_session_post_is_a_404(db, draft, session_dispatched):
    from app.services.publish.request_dispatch import create_publish_request
    from tests.support.session_drafts import seed_session_post

    user, conn, _post = draft
    make_credit_purchase(db, user, credits=100)
    session_post_id = uuid4()
    seed_session_post(db, make_user(db).id, session_post_id)

    with pytest.raises(HTTPException) as exc:
        create_publish_request(_request(conn, session_post_id), user, db)

    assert exc.value.status_code == 404
    assert session_dispatched == []


# --------------------------------------------------------------------------- #
# Lock order: post row before the delivery lock on publish-now and the owner's edit.
# --------------------------------------------------------------------------- #
@pytest.fixture()
def lock_order(monkeypatch) -> list[str]:
    from app.services.posts import locking
    from app.services.publish import locks

    order: list[str] = []
    real_lock_post = locking.lock_post
    real_take = locks.take_delivery_lock

    def spy_lock_post(*args, **kwargs):
        order.append("post")
        return real_lock_post(*args, **kwargs)

    def spy_take(*args, **kwargs):
        order.append("delivery")
        return real_take(*args, **kwargs)

    monkeypatch.setattr(locking, "lock_post", spy_lock_post)
    monkeypatch.setattr(locks, "take_delivery_lock", spy_take)
    return order


def test_publish_now_locks_the_post_before_the_delivery(db, draft, lock_order, monkeypatch):
    from app.services.publish.publish_now import publish_now
    from tests.factories import make_scheduled_post

    sent: list = []
    monkeypatch.setattr("app.tasks.publisher.publish_scheduled_post.delay", lambda *a: sent.append(a))
    user, conn, post = draft
    make_credit_purchase(db, user, credits=100)
    row = make_scheduled_post(db, user, post, conn)
    db.commit()

    response = publish_now(row.id, user, db)

    assert lock_order[:2] == ["post", "delivery"]
    assert response.status == "publishing"
    assert sent == [(str(row.id),)]


def test_publish_now_of_a_row_whose_post_is_gone_is_a_404(db, draft, monkeypatch):
    from app.services import delivery_rearm
    from tests.factories import make_scheduled_post

    user, conn, post = draft
    row = make_scheduled_post(db, user, post, conn)
    db.commit()
    monkeypatch.setattr("app.services.posts.locking.lock_post", lambda *a, **k: False)

    with pytest.raises(HTTPException) as exc:
        delivery_rearm.gate_publish_now(db, user, row)

    assert exc.value.status_code == 404


def test_owner_edit_release_locks_the_post_before_the_delivery(db, draft, lock_order):
    from datetime import datetime, timezone

    from app.services.delivery_rearm import release_for_owner_edit
    from tests.factories import make_scheduled_post

    user, conn, post = draft
    row = make_scheduled_post(
        db, user, post, conn, created_via="mcp",
        parts_confirmed_at=datetime.now(timezone.utc),
        resolved_parts=[{"text": "approved", "media_ids": []}],
    )
    db.commit()

    released = release_for_owner_edit(db, user_id=user.id, post_id=post.id)

    assert released == 1
    assert lock_order == ["post", "delivery"]
    db.flush()
    db.expire_all()
    assert db.get(type(row), row.id).parts_confirmed_at is None


def test_owner_edit_with_nothing_frozen_takes_no_lock(db, draft, lock_order):
    from app.services.delivery_rearm import release_for_owner_edit

    user, _conn, post = draft

    assert release_for_owner_edit(db, user_id=user.id, post_id=post.id) == 0
    assert lock_order == []
