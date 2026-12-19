"""B4 (P0): a crash in post-publish bookkeeping on the DIRECT publish task must
NOT be reported as a publish failure.

`publish_post_task` (the manual/direct publish path — the twin of
`publish_scheduled_post`) posts every part to the platform, then runs bookkeeping:
the Redis "completed" result, the auto-archive commit and the analytics event. Those steps used to sit inside the same `try` as the platform
write, so a post-publish infra blip (e.g. Redis down for `set_publish_result`)
fell through to the task's `except`, which reports a *publish* failure and fires
`notify_publish_failure`. The user, told their post failed, republishes it by
hand — and the content goes out twice (the platform APIs have no idempotency key).

The fix isolates the bookkeeping in its own try/except (publisher.py). These tests
prove:
  * a bookkeeping exception is swallowed → the task returns 'completed',
  * the platform connector is called exactly ONCE (no retry, no double-post),
  * NO publish-failure alert is raised.

Crucially, the guard wraps only post-loop bookkeeping — a genuine platform-write
failure mid-thread must still be reported (covered by the second test).

Only the connector, the Redis helper and the alert are faked — the task, the
session and the rows are real.
"""

from types import SimpleNamespace

import pytest

from tests.factories import (
    make_credit_purchase,
    make_post,
    make_post_segment,
    make_scheduled_post,
    make_x_connection,
)


@pytest.fixture()
def direct_x_post(db, test_user):
    """A single-part X post + its connection, ready for a direct publish."""
    from app.services.publish_credits import publish_cost

    make_credit_purchase(db, test_user, credits=publish_cost(test_user))
    conn = make_x_connection(db, test_user, platform_username="tester")
    post = make_post(
        db,
        test_user,
        content="only part",
        status="draft",
        social_connection_id=conn.id,
        is_thread=False,
    )
    return SimpleNamespace(conn=conn, post=post)


def test_bookkeeping_crash_reports_completed_and_does_not_alert(
    db, direct_x_post, monkeypatch
):
    """Force a bookkeeping step (`set_publish_result`) to raise after the tweet is
    live → the guard swallows it, the task returns 'completed', and no
    publish-failure alert is fired.

    `set_publish_result` is no longer the FIRST bookkeeping step — step 8 moved
    it to the END, after the meter row and the credit, so a Redis outage cannot
    stop the delivery from being settled and paid for. It is still the step this
    test raises from, and it is still guarded — by its own try/except now, since
    Redis is a cache for the FE poller and not the record — which is the property
    being pinned.
    """
    import app.services.publish_failure_alert as pfa
    import app.services.task_redis as task_redis
    import app.tasks.publisher as publisher

    calls = []

    async def fake_publish_to_x(**kwargs):
        calls.append(kwargs)
        return {"tweet_id": "id1", "permalink": "https://x.com/tester/status/id1"}

    def boom_set_publish_result(*args, **kwargs):
        raise RuntimeError("redis down right after the tweet went live")

    alerts = []

    monkeypatch.setattr("app.services.x_connector.publish_to_x", fake_publish_to_x)
    monkeypatch.setattr(task_redis, "set_publish_result", boom_set_publish_result)
    monkeypatch.setattr(task_redis, "clear_publish_task", lambda *a, **k: None)
    monkeypatch.setattr(publisher.outcomes, "capture_post_published", lambda **kw: None)
    monkeypatch.setattr(
        pfa, "notify_publish_failure", lambda *a, **kw: alerts.append((a, kw))
    )

    result = publisher.publish_post_task.apply(
        args=[
            str(direct_x_post.conn.user_id),
            str(direct_x_post.post.id),
            "x",
            str(direct_x_post.conn.id),
            "only part",
        ]
    )

    # The bookkeeping error was swallowed: no crash, reported as completed.
    assert not result.failed(), (
        f"task raised instead of swallowing bookkeeping error: {result.result!r}"
    )
    assert result.result == {
        "status": "completed",
        "permalink": "https://x.com/tester/status/id1",
    }
    # Exactly one platform POST — no retry, no double-post.
    assert len(calls) == 1
    # The user is NOT told their (already-live) post failed.
    assert alerts == []


def test_partial_thread_failure_is_still_reported(db, direct_x_post, monkeypatch):
    """The guard wraps only post-loop bookkeeping — a genuine platform-write failure
    PART-WAY through a thread (part 1 live, part 2 fails) must still be reported as a
    failure, never swallowed into a false 'completed'. This is the blast-radius the
    dossier's own proposed `published_count>0 -> success` shortcut would have broken.
    """
    import app.services.publish_failure_alert as pfa
    import app.services.task_redis as task_redis
    import app.tasks.publisher as publisher

    # The publisher resolves parts from the DB post (authoritative since
    # multi-account multipart posts) — the `parts` kwarg is only a fallback for
    # tasks with no DB row. Make the fixture post a real 2-part thread.
    make_post_segment(db, direct_x_post.post, content="part 2", position=1)
    direct_x_post.post.content = "part 1"
    direct_x_post.post.is_thread = True
    db.commit()

    calls = []
    captured = []

    async def fake_publish_to_x(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            return {"tweet_id": "id1", "permalink": "https://x.com/tester/status/id1"}
        raise RuntimeError("X rejected part 2")

    monkeypatch.setattr("app.services.x_connector.publish_to_x", fake_publish_to_x)
    monkeypatch.setattr(task_redis, "set_publish_result", lambda *a, **k: None)
    monkeypatch.setattr(task_redis, "clear_publish_task", lambda *a, **k: None)
    monkeypatch.setattr(
        publisher.outcomes, "capture_post_published", lambda **kw: captured.append(kw)
    )
    monkeypatch.setattr(pfa, "notify_publish_failure", lambda *a, **kw: None)

    result = publisher.publish_post_task.apply(
        args=[
            str(direct_x_post.conn.user_id),
            str(direct_x_post.post.id),
            "x",
            str(direct_x_post.conn.id),
            "part 1",
        ],
    )

    # published_count == 1 (> 0) → terminal report, NOT a transient retry and NOT a
    # false success.
    assert not result.failed()
    assert result.result == {"status": "failed"}
    assert len(calls) == 2
    # Analytics recorded a failure, not a success.
    assert captured, "expected a _capture_post_published call on partial failure"
    assert all(kw.get("success") is False for kw in captured)


# --------------------------------------------------------------------------- #
# The archive on the SINGLE direct publish (no batch): "Post now, keep
# deliveries" leaves a schedule row queued, and `archive_post_if_settled` must
# keep the post in Scheduled until that row lands.
# --------------------------------------------------------------------------- #


def _run_direct_publish(monkeypatch, setup):
    """Publish ``setup.post`` to X with no ``publish_task_id`` — i.e. the single
    direct path (``task_batch_id`` is None), which is the one under test."""
    import app.services.task_redis as task_redis
    import app.tasks.publisher as publisher

    async def fake_publish_to_x(**kwargs):
        return {"tweet_id": "id1", "permalink": "https://x.com/tester/status/id1"}

    monkeypatch.setattr("app.services.x_connector.publish_to_x", fake_publish_to_x)
    monkeypatch.setattr(task_redis, "set_publish_result", lambda *a, **k: None)
    monkeypatch.setattr(task_redis, "clear_publish_task", lambda *a, **k: None)
    monkeypatch.setattr(
        publisher.outcomes, "capture_post_published", lambda **kw: None
    )

    return publisher.publish_post_task.apply(
        args=[
            str(setup.conn.user_id),
            str(setup.post.id),
            "x",
            str(setup.conn.id),
            "only part",
        ]
    )


def test_live_delivery_keeps_the_post_scheduled(
    db, test_user, direct_x_post, monkeypatch
):
    """"Post now, keep deliveries": one account goes out immediately, a pending
    row stays queued for another. The post must stay in Scheduled until the
    last delivery lands."""
    make_scheduled_post(
        db, test_user, direct_x_post.post, direct_x_post.conn, status="pending"
    )
    direct_x_post.post.status = "scheduled"
    db.commit()

    result = _run_direct_publish(monkeypatch, direct_x_post)

    assert not result.failed(), f"task raised: {result.result!r}"
    assert result.result["status"] == "completed"
    db.refresh(direct_x_post.post)
    assert direct_x_post.post.status == "scheduled"


def test_settled_direct_publish_archives_the_post(
    db, direct_x_post, monkeypatch
):
    """Nothing else queued: the ordinary Publish now archives the post."""
    result = _run_direct_publish(monkeypatch, direct_x_post)

    assert not result.failed(), f"task raised: {result.result!r}"
    assert result.result["status"] == "completed"
    db.refresh(direct_x_post.post)
    assert direct_x_post.post.status == "archived"
