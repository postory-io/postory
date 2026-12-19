"""Cancel really cancels, and a retry publishes what the user fixed.

Two behaviours the delivery snapshot got wrong:

* A cancel recorded while the row sat in the retry window (nothing in flight for
  up to 5 minutes) was only stored as ``cancel_requested_at``; the Celery retry
  read status alone and published the post anyway, ending 'published' despite an
  explicit cancel. ``PATCH /scheduled-posts/{id}`` cannot do better on its own —
  it answers 202 "may still go live" — so the publisher has to honour it.
* The whole delivery plan was frozen on the first attempt, not just the parts
  that went live. A thread that died on part 2 re-sent the same rejected part 2
  forever, however many times the user did what the alert asked and fixed it.

Only ``publish_to_x`` is faked — the task, the session and the rows are real.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.models.scheduled_post import ScheduledPost
from tests.factories import (
    make_credit_purchase,
    make_post,
    make_post_segment,
    make_scheduled_post,
    make_x_connection,
)


@pytest.fixture(autouse=True)
def _quiet_analytics(monkeypatch):
    import app.tasks.publisher as publisher

    monkeypatch.setattr(publisher.outcomes, "capture_post_published", lambda **kw: None)
    monkeypatch.setattr(
        "app.tasks.telegram_send.enqueue_notification", lambda *a, **kw: None
    )


@pytest.fixture()
def thread(db, test_user):
    """A 3-part X thread + a 'publishing' row, funded so credits aren't the gate."""
    make_credit_purchase(db, test_user, credits=20)
    conn = make_x_connection(db, test_user, platform_username="tester")
    post = make_post(
        db, test_user, content="part 1", status="scheduled",
        social_connection_id=conn.id, is_thread=True,
    )
    make_post_segment(db, post, position=1, content="part 2")
    make_post_segment(db, post, position=2, content="part 3")
    sp = make_scheduled_post(
        db, test_user, post, conn,
        scheduled_at=datetime.now(timezone.utc), status="publishing",
    )
    return SimpleNamespace(conn=conn, post=post, sp=sp)


def _fake_x(monkeypatch, calls: list):
    async def fake_publish_to_x(**kwargs):
        calls.append(kwargs)
        return {
            "tweet_id": f"new{len(calls)}",
            "permalink": "https://x.com/tester/status/new",
        }

    monkeypatch.setattr("app.services.x_connector.publish_to_x", fake_publish_to_x)


def _fresh(db, sp_id) -> ScheduledPost:
    db.expire_all()
    return db.query(ScheduledPost).filter(ScheduledPost.id == sp_id).one()


# ─── cancel in the retry window ──────────────────────────────────────────────


def test_cancel_request_with_nothing_published_cancels_before_any_platform_call(
    db, thread, monkeypatch
):
    import app.tasks.publisher as publisher

    thread.sp.cancel_requested_at = datetime.now(timezone.utc)
    thread.sp.next_retry_at = datetime.now(timezone.utc) + timedelta(seconds=300)
    thread.sp.retry_count = 1
    db.commit()

    calls: list = []
    _fake_x(monkeypatch, calls)

    result = publisher.publish_scheduled_post.apply(args=[str(thread.sp.id)]).get()

    assert result == {"status": "cancelled"}
    assert calls == []
    fresh = _fresh(db, thread.sp.id)
    assert fresh.status == "cancelled"
    assert fresh.next_retry_at is None


def test_cancel_request_after_part_one_is_live_stops_the_chain(
    db, thread, monkeypatch
):
    """A live part cannot be un-published, but nothing more goes out: the cancel
    is read before every next part and the row ends
    ``published`` with the delivered prefix."""
    import app.tasks.publisher as publisher

    thread.sp.cancel_requested_at = datetime.now(timezone.utc)
    thread.sp.published_part_count = 1
    thread.sp.platform_post_ids = ["live-1"]
    thread.sp.platform_post_id = "live-1"
    thread.sp.resolved_parts = [
        {"text": "part 1", "media_ids": []},
        {"text": "part 2", "media_ids": []},
        {"text": "part 3", "media_ids": []},
    ]
    db.commit()

    calls: list = []
    _fake_x(monkeypatch, calls)

    result = publisher.publish_scheduled_post.apply(args=[str(thread.sp.id)]).get()

    assert result == {"status": "cancelled"}
    assert calls == []
    fresh = _fresh(db, thread.sp.id)
    assert fresh.status == "published"
    assert fresh.resolved_parts == [{"text": "part 1", "media_ids": []}]
    assert fresh.platform_post_ids == ["live-1"]


def test_is_waiting_for_retry():
    from app.tasks.publisher import is_waiting_for_retry

    now = datetime(2026, 8, 30, 12, 0, tzinfo=timezone.utc)
    soon = now + timedelta(seconds=60)
    past = now - timedelta(seconds=60)

    waiting = SimpleNamespace(status="publishing", next_retry_at=soon)
    in_flight = SimpleNamespace(status="publishing", next_retry_at=None)
    overdue = SimpleNamespace(status="publishing", next_retry_at=past)
    pending = SimpleNamespace(status="pending", next_retry_at=soon)

    assert is_waiting_for_retry(waiting, now) is True
    assert is_waiting_for_retry(in_flight, now) is False
    assert is_waiting_for_retry(overdue, now) is False
    assert is_waiting_for_retry(pending, now) is False
    # A naive timestamp (legacy rows) is read as UTC rather than exploding.
    naive = SimpleNamespace(status="publishing", next_retry_at=soon.replace(tzinfo=None))
    assert is_waiting_for_retry(naive, now) is True


# ─── the frozen tail ─────────────────────────────────────────────────────────


def test_partial_chain_publishes_the_edited_tail(db, thread, monkeypatch):
    """Part 1 is live from the frozen version; parts 2..N come from the post as
    it is NOW, which is what "fix it and republish" promises."""
    import app.tasks.publisher as publisher

    thread.sp.published_part_count = 1
    thread.sp.platform_post_ids = ["live-1"]
    thread.sp.platform_post_id = "live-1"
    thread.sp.resolved_parts = [
        {"text": "old part 1", "media_ids": []},
        {"text": "old part 2", "media_ids": []},
        {"text": "old part 3", "media_ids": []},
    ]
    db.commit()

    calls: list = []
    _fake_x(monkeypatch, calls)

    publisher.publish_scheduled_post.apply(args=[str(thread.sp.id)])

    assert [c["text"] for c in calls] == ["part 2", "part 3"]
    # Part 2 still replies to the id that is actually live.
    assert calls[0]["reply_to"] == "live-1"
    fresh = _fresh(db, thread.sp.id)
    assert fresh.status == "published"
    # The record keeps what really went out for part 1.
    assert [p["text"] for p in fresh.resolved_parts] == [
        "old part 1", "part 2", "part 3",
    ]


def test_a_retry_that_goes_out_drops_the_earlier_tries_failure(db, thread, monkeypatch):
    """A lost answer marked the row ``retries_exhausted``; the retry that
    then went out left it ``published`` still carrying that error and code."""
    import app.tasks.publisher as publisher

    thread.sp.last_error = "The platform did not answer"
    thread.sp.failure_code = "retries_exhausted"
    db.commit()
    _fake_x(monkeypatch, [])

    publisher.publish_scheduled_post.apply(args=[str(thread.sp.id)])

    fresh = _fresh(db, thread.sp.id)
    assert fresh.status == "published"
    assert fresh.last_error is None
    assert fresh.failure_code is None


def test_shortened_current_version_finalizes_without_republishing(db, thread, monkeypatch):
    """The user deleted the parts that were failing. Nothing is left to send, so
    the row settles as published instead of re-sending the frozen tail forever."""
    import app.tasks.publisher as publisher
    from app.models.post_segment import PostSegment

    db.query(PostSegment).filter(PostSegment.post_id == thread.post.id).delete(
        synchronize_session=False
    )
    thread.post.is_thread = False
    thread.sp.published_part_count = 1
    thread.sp.platform_post_ids = ["live-1"]
    thread.sp.platform_post_id = "live-1"
    thread.sp.resolved_parts = [
        {"text": "part 1", "media_ids": []},
        {"text": "doomed part 2", "media_ids": []},
    ]
    db.commit()

    calls: list = []
    _fake_x(monkeypatch, calls)

    publisher.publish_scheduled_post.apply(args=[str(thread.sp.id)])

    assert calls == []
    assert _fresh(db, thread.sp.id).status == "published"


def test_nothing_published_still_prefers_the_current_copy(db, test_user, monkeypatch):
    """Unchanged behaviour, pinned: a re-armed row with a stale snapshot and a
    zero cursor delivers the edited post."""
    import app.tasks.publisher as publisher

    make_credit_purchase(db, test_user, credits=20)
    conn = make_x_connection(db, test_user, platform_username="tester")
    post = make_post(
        db, test_user, content="new copy", status="scheduled",
        social_connection_id=conn.id,
    )
    sp = make_scheduled_post(
        db, test_user, post, conn,
        scheduled_at=datetime.now(timezone.utc), status="publishing",
        resolved_parts=[{"text": "old copy", "media_ids": []}],
    )
    db.commit()

    calls: list = []
    _fake_x(monkeypatch, calls)

    publisher.publish_scheduled_post.apply(args=[str(sp.id)])

    assert [c["text"] for c in calls] == ["new copy"]
    assert _fresh(db, sp.id).resolved_parts == [{"text": "new copy", "media_ids": []}]


# ─── direct publish (publish_post_task) ──────────────────────────────────────


def test_direct_retry_publishes_the_rows_snapshot_not_the_current_draft(
    db, test_user, monkeypatch
):
    """The worker sends what the ROW says, from part 1.

    This case used to assert the opposite — that the worker re-reads the post
    when nothing of the row is live — and the user-facing guarantee behind it
    ("Retry failed account" after an edit sends the edit) has not changed. What
    changed is WHERE it is decided: the re-arm re-resolves the snapshot from the
    current post whenever nothing of that row has published
    (`routes/publish_tasks.py`, covered by
    `test_publish_batch_api.py::test_batch_retry_publishes_the_copy_the_user_just_fixed`),
    so the decision is made once, where the user's intent is known.

    The worker deciding it a second time is what made the MCP publish handshake
    unsound: a confirmation token fingerprints the copy the user approved in the
    preview, and a worker that re-read the mutable draft could publish something
    the preview never showed.
    """
    import app.tasks.publisher as publisher
    from tests.factories import make_publish_task

    make_credit_purchase(db, test_user, credits=20)
    conn = make_x_connection(db, test_user, platform_username="tester")
    # A row whose snapshot disagrees with the post — the state a re-arm that
    # forgot to re-resolve would leave behind. The worker does not arbitrate.
    post = make_post(
        db, test_user, content="edited after dispatch", status="draft",
        social_connection_id=conn.id,
    )
    task = make_publish_task(
        db, test_user, connection=conn, platform="x", post=post,
        status="publishing",
        resolved_parts=[{"text": "rejected copy", "media_ids": []}],
        published_part_count=0,
    )
    db.commit()

    calls: list = []
    _fake_x(monkeypatch, calls)
    monkeypatch.setattr(
        "app.services.task_redis.set_publish_result", lambda *a, **kw: None
    )
    monkeypatch.setattr(
        "app.services.task_redis.clear_publish_task", lambda *a, **kw: None
    )

    publisher.publish_post_task.apply(
        kwargs={
            "user_id": str(test_user.id),
            "post_id": str(post.id),
            "platform": "x",
            "connection_id": str(conn.id),
            "text": "rejected copy",
            "publish_task_id": str(task.id),
        }
    )

    assert [c["text"] for c in calls] == ["rejected copy"]


def test_direct_retry_of_a_partial_chain_keeps_the_frozen_prefix(
    db, test_user, monkeypatch
):
    import app.tasks.publisher as publisher
    from tests.factories import make_publish_task

    make_credit_purchase(db, test_user, credits=20)
    conn = make_x_connection(db, test_user, platform_username="tester")
    post = make_post(
        db, test_user, content="edited one", status="draft",
        social_connection_id=conn.id, is_thread=True,
    )
    make_post_segment(db, post, position=1, content="edited two")
    task = make_publish_task(
        db, test_user, connection=conn, platform="x", post=post,
        status="publishing",
        resolved_parts=[
            {"text": "frozen one", "media_ids": []},
            {"text": "frozen two", "media_ids": []},
        ],
        published_part_count=1,
        platform_post_ids=["live-1"],
        platform_post_id="live-1",
    )
    db.commit()

    calls: list = []
    _fake_x(monkeypatch, calls)
    monkeypatch.setattr(
        "app.services.task_redis.set_publish_result", lambda *a, **kw: None
    )
    monkeypatch.setattr(
        "app.services.task_redis.clear_publish_task", lambda *a, **kw: None
    )

    publisher.publish_post_task.apply(
        kwargs={
            "user_id": str(test_user.id),
            "post_id": str(post.id),
            "platform": "x",
            "connection_id": str(conn.id),
            "text": "frozen one",
            "publish_task_id": str(task.id),
        }
    )

    # Resumes at part 2 of the FROZEN plan — part 1 is live and the chain must
    # not be renumbered under it.
    assert [c["text"] for c in calls] == ["frozen two"]
