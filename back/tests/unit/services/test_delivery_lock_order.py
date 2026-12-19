"""Every writer of an existing delivery takes the post row before its delivery lock.

The one order (``publish/locks.lock_post_delivery``) is account
pace lock → post row → advisory delivery lock → delivery rows; a publish of a
post holds the post row while it waits for the delivery lock. PATCH (revive,
Back-to-Draft cancel), DELETE, the MCP and Studio cancels, the reconnect re-arm,
the TikTok confirmation and the worker's own entry locks (``chain.lock_row``,
``claim_attempt``, the reaper) took the delivery lock first and wrote (or
locked) the post row or its media rows later, so beside a publish of the same post Postgres found a
deadlock and aborted one request — a 500 for the user.

The spy records the post row locks (``lock_post``, ``load_post_for_schedule``)
and the delivery locks in the order a path takes them. The real two-session
deadlock against a publish holding the post row is
``tests/integration/concurrency/test_delivery_lock_order_races.py``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.schemas.scheduled_post import UpdateScheduledPostRequest
from tests.factories import (
    make_connection,
    make_credit_purchase,
    make_post,
    make_publish_task,
    make_scheduled_post,
    make_user,
    make_x_connection,
)

pytestmark = pytest.mark.db


@pytest.fixture()
def probe(db, monkeypatch) -> list[tuple]:
    """``("post" | "delivery", post_id)`` for every lock taken, in order."""
    from app.services.posts import locking
    from app.services.publish import locks, schedule

    seen: list[tuple] = []
    real_take, real_lock, real_load = (
        locks.take_delivery_lock, locking.lock_post, schedule.load_post_for_schedule,
    )

    def take(session, user_id, post_id, connection_id):
        seen.append(("delivery", post_id))
        return real_take(session, user_id, post_id, connection_id)

    def lock(session, user_id, post_id):
        seen.append(("post", post_id))
        return real_lock(session, user_id, post_id)

    def load(session, user, post_id):
        seen.append(("post", post_id))
        return real_load(session, user, post_id)

    monkeypatch.setattr(locks, "take_delivery_lock", take)
    monkeypatch.setattr(locking, "lock_post", lock)
    monkeypatch.setattr(schedule, "load_post_for_schedule", load)
    monkeypatch.setattr("app.api.routes.posts_tiktok.load_post_for_schedule", load)
    return seen


@pytest.fixture()
def funded(db):
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    conn = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    db.commit()
    return user, conn


def _soon(minutes: int = 45) -> datetime:
    return datetime.now(timezone.utc) + timedelta(minutes=minutes)


def _post(db, user, conn, *, status: str) -> Post:
    post = make_post(db, user, content="the post", status=status, social_connection_id=conn.id)
    db.commit()
    return post


def _all_after_the_post_lock(probe, *post_ids) -> None:
    """Every delivery lock comes after its post's row lock."""
    deliveries = [pid for kind, pid in probe if kind == "delivery"]
    assert set(deliveries) == set(post_ids), probe
    for pid in post_ids:
        assert probe.index(("post", pid)) < probe.index(("delivery", pid)), probe


def test_patch_revive_of_an_archived_post(db, funded, probe):
    """An archived post moved back to scheduled: the revive re-arms its post."""
    from app.services.scheduled_posts_write import _update_scheduled_post

    user, conn = funded
    post = _post(db, user, conn, status="archived")
    row = make_scheduled_post(db, user, post, conn, status="cancelled")
    db.commit()

    _update_scheduled_post(row.id, UpdateScheduledPostRequest(scheduled_at=_soon()), user, db)

    _all_after_the_post_lock(probe, post.id)
    db.expire_all()
    assert db.get(ScheduledPost, row.id).status == "pending"
    assert db.get(Post, post.id).status == "scheduled"


def test_patch_back_to_draft_cancel(db, funded, probe):
    from app.services.scheduled_posts_write import _update_scheduled_post

    user, conn = funded
    post = _post(db, user, conn, status="scheduled")
    row = make_scheduled_post(db, user, post, conn, status="pending")
    db.commit()

    _update_scheduled_post(
        row.id, UpdateScheduledPostRequest(status="cancelled", return_to_draft=True), user, db
    )

    _all_after_the_post_lock(probe, post.id)
    db.expire_all()
    assert db.get(Post, post.id).status == "draft"


def test_patch_of_a_row_whose_post_is_gone_is_a_404(db, funded, monkeypatch):
    from fastapi import HTTPException

    from app.services.scheduled_posts_write import _update_scheduled_post

    user, conn = funded
    post = _post(db, user, conn, status="scheduled")
    row = make_scheduled_post(db, user, post, conn, status="failed")
    db.commit()
    monkeypatch.setattr("app.services.posts.locking.lock_post", lambda *a, **k: False)

    with pytest.raises(HTTPException) as exc:
        _update_scheduled_post(row.id, UpdateScheduledPostRequest(scheduled_at=_soon()), user, db)

    assert exc.value.status_code == 404


def test_delete_of_a_failed_delivery(db, funded, probe):
    from app.api.routes.scheduled_posts import delete_scheduled_post

    user, conn = funded
    post = _post(db, user, conn, status="scheduled")
    row = make_scheduled_post(db, user, post, conn, status="failed")
    db.commit()

    delete_scheduled_post(row.id, user, db)

    _all_after_the_post_lock(probe, post.id)
    db.expire_all()
    assert db.get(ScheduledPost, row.id) is None
    assert db.get(Post, post.id).status == "draft"


def test_studio_cancel(db, funded, probe):
    from app.services.studio_actions import cancel_delivery

    user, conn = funded
    post = _post(db, user, conn, status="scheduled")
    row = make_scheduled_post(db, user, post, conn, status="pending")
    db.commit()

    result = cancel_delivery(db, user, row.id)

    assert result.ok and result.code == "cancelled"
    _all_after_the_post_lock(probe, post.id)


def test_reconnect_rearm_locks_every_post_first(db, funded, probe):
    """Two posts on the account: both rows locked before either delivery lock."""
    from app.services.delivery_rearm import rearm_connection_failures

    user, conn = funded
    one = _post(db, user, conn, status="archived")
    two = _post(db, user, conn, status="draft")
    for post in (one, two):
        make_scheduled_post(db, user, post, conn, status="failed")
    db.commit()

    rows = rearm_connection_failures(db, user, conn.id)

    assert len(rows) == 2 and {r.status for r in rows} == {"pending"}
    # Both posts, sorted, then both delivery locks, sorted: two re-arms of one
    # account take every key in one order.
    ids = sorted([one.id, two.id], key=str)
    assert probe == [("post", ids[0]), ("post", ids[1]), ("delivery", ids[0]), ("delivery", ids[1])]
    db.expire_all()
    assert {db.get(Post, p.id).status for p in (one, two)} == {"scheduled"}


async def test_mcp_cancel(db, solo, fake_redis, probe):
    from app.mcp.tools_publish import cancel_scheduled, schedule_draft

    user, conn, _grant = solo
    post = _post(db, user, conn, status="draft")
    queued = await schedule_draft(
        post_id=str(post.id), scheduled_at=_soon().isoformat(),
    )
    probe.clear()

    body = await cancel_scheduled(scheduled_post_id=queued["scheduled_post_id"])

    assert body["status"] == "cancelled"
    _all_after_the_post_lock(probe, post.id)


async def test_tiktok_confirmation(db, probe):
    """The confirmation locks the draft, then the delivery (refused after both here)."""
    from fastapi import HTTPException

    from app.api.routes.posts_tiktok import Confirmation, confirm

    user = make_user(db)
    conn = make_connection(db, user, platform="tiktok", platform_username="creator")
    post = _post(db, user, conn, status="draft")
    body = Confirmation.model_construct(
        idempotency_key=uuid4(),
        options=SimpleNamespace(post_mode="MEDIA_UPLOAD"),
        previous_delivery="a delivery this account never had",
    )

    with pytest.raises(HTTPException):
        await confirm(post.id, conn.id, body, user, db)

    _all_after_the_post_lock(probe, post.id)


def test_worker_lock_row(db, funded, probe):
    """The worker's entry lock (``chain.lock_row``): a stop under it writes the
    post's media rows, so the post row comes first."""
    from app.tasks.publisher import chain

    user, conn = funded
    post = _post(db, user, conn, status="scheduled")
    row = make_scheduled_post(db, user, post, conn, status="publishing")
    db.commit()

    assert chain.lock_row(db, row).id == row.id
    _all_after_the_post_lock(probe, post.id)


def test_direct_claim_attempt(db, funded, probe):
    from app.tasks.publisher.direct_setup import claim_attempt

    user, conn = funded
    post = _post(db, user, conn, status="draft")
    task = make_publish_task(db, user, post=post, connection=conn, status="pending")
    db.commit()

    assert claim_attempt(
        db, task.id, user_id=user.id, post_id=post.id, connection_id=conn.id,
    ) is None
    _all_after_the_post_lock(probe, post.id)


def test_direct_claim_attempt_of_a_session_post_still_takes_the_delivery_lock(db, funded, probe):
    """A session-only post has no row to lock; the claim is still serialised."""
    from app.tasks.publisher.direct_setup import claim_attempt

    user, conn = funded
    task = make_publish_task(db, user, connection=conn, status="pending")
    db.commit()

    assert claim_attempt(
        db, task.id, user_id=user.id, post_id=task.post_id, connection_id=conn.id,
    ) is None
    assert probe == [("post", task.post_id), ("delivery", task.post_id)]


def test_reaper(db, funded, probe):
    from app.tasks.publisher import reap_stale_publish_tasks

    user, conn = funded
    post = _post(db, user, conn, status="draft")
    make_publish_task(
        db, user, post=post, connection=conn, status="pending",
        attempt_started_at=datetime.now(timezone.utc) - timedelta(hours=2),
    )
    db.commit()

    assert reap_stale_publish_tasks()["reaped"] == 1
    _all_after_the_post_lock(probe, post.id)


# The MCP caller fixtures (``solo`` connects the funded user as an AI app).
from tests.support.fakes.redis import fake_redis  # noqa: E402,F401
from tests.unit.mcp._publish_support import solo  # noqa: E402,F401
