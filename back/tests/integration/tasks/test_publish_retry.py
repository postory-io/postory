"""M7 (P0): a crash in post-publish bookkeeping must NOT double-post.

`publish_scheduled_post` posts to the platform, then commits `status='published'`
(publisher.py line ~316). Everything after that commit — reconcile, calendar sync,
analytics — is bookkeeping and is wrapped in a try/except that swallows failures
(the B4 guard, publisher.py lines ~324-357).

Why the guard matters: the platform publish APIs (X/Threads/LinkedIn) have no
idempotency key. If a bookkeeping error escaped this handler it would be reported
as a *publish* failure, the task's `except` at the bottom would schedule a Celery
retry, and the retry would post the SAME content to the platform a second time —
the one idempotency failure that costs the user their reputation.

These tests prove the guard holds:
  * a bookkeeping exception is swallowed (no retry, task returns 'published'),
  * the platform connector is called exactly ONCE, and
  * a redelivery/retry of the same row is turned away by the entry guard
    (status is already 'published'), so the total platform POST count stays 1.

Only `publish_to_x` and the bookkeeping helper are faked — the task, the session
and the rows are real.
"""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.models.scheduled_post import ScheduledPost
from tests.factories import (
    make_credit_purchase,
    make_post,
    make_scheduled_post,
    make_x_connection,
)


@pytest.fixture()
def single_post_setup(db, test_user):
    """A single-part X post + a `publishing` ScheduledPost ready to dispatch."""
    # Publishing costs an credit on Free, and these tests are about delivery
    # mechanics, not billing — without a balance every one of them would fail at
    # the credit hold and prove nothing about the thing it is named after.
    make_credit_purchase(db, test_user, credits=20)
    conn = make_x_connection(db, test_user, platform_username="tester")
    post = make_post(
        db,
        test_user,
        content="only part",
        status="draft",
        social_connection_id=conn.id,
        is_thread=False,
    )
    sp = make_scheduled_post(
        db,
        test_user,
        post,
        conn,
        scheduled_at=datetime.now(timezone.utc),
        status="publishing",
    )
    return SimpleNamespace(conn=conn, post=post, sp=sp)


def test_bookkeeping_crash_does_not_retry_or_double_post(
    db, single_post_setup, monkeypatch
):
    """Force post-commit bookkeeping to raise → guard swallows it, no retry.

    The connector succeeds (1 platform POST) and `status='published'` is committed.
    The very next step, `reconcile_post_scheduled_status`, raises. If the guard did
    NOT hold, the handler's `except` would fire `self.retry` and a redelivery would
    re-POST. We assert the opposite: the task completes as 'published' with exactly
    one connector call.
    """
    import app.tasks.publisher as publisher

    calls = []

    async def fake_publish_to_x(**kwargs):
        calls.append(kwargs)
        return {"tweet_id": "id1", "permalink": "https://x.com/tester/status/id1"}

    # First bookkeeping call (in the publishing path) blows up; any later call
    # (the entry-guard reconcile on a redelivery) is a no-op so the second
    # dispatch can be observed cleanly.
    reconcile_calls = {"n": 0}

    def fake_reconcile(*args, **kwargs):
        reconcile_calls["n"] += 1
        if reconcile_calls["n"] == 1:
            raise RuntimeError("bookkeeping exploded after publish committed")
        return None

    monkeypatch.setattr("app.services.x_connector.publish_to_x", fake_publish_to_x)
    monkeypatch.setattr(publisher.scheduled, "reconcile_post_scheduled_status", fake_reconcile)
    monkeypatch.setattr(publisher.outcomes, "capture_post_published", lambda **kw: None)

    result = publisher.publish_scheduled_post.apply(args=[str(single_post_setup.sp.id)])

    # The bookkeeping error was swallowed: the task did NOT fail, and it did NOT
    # schedule a retry. A guard breach would surface here as result.failed() (the
    # RuntimeError) or as a retry outcome instead of a clean 'published'.
    assert not result.failed(), f"task raised instead of swallowing bookkeeping error: {result.result!r}"
    assert result.result == {"status": "published", "result": {
        "tweet_id": "id1",
        "permalink": "https://x.com/tester/status/id1",
    }}

    # Exactly ONE platform POST, and the bookkeeping step really did raise.
    assert len(calls) == 1
    assert reconcile_calls["n"] == 1

    # status='published' was durably committed BEFORE the bookkeeping blew up.
    db.expire_all()
    sp = db.query(ScheduledPost).filter(ScheduledPost.id == single_post_setup.sp.id).first()
    assert sp.status == "published"
    assert sp.platform_post_id == "id1"
    assert sp.next_retry_at is None


def test_redelivery_of_published_row_is_skipped(db, single_post_setup, monkeypatch):
    """A retry/redelivery of an already-published row must NOT re-POST.

    This is the second half of the guard: even if the task is dispatched again for
    the same scheduled row (broker redelivery, or the scheduler's stuck-post
    recovery), the entry guard sees `status='published'` and turns it away — the
    connector is never called a second time.
    """
    import app.tasks.publisher as publisher

    calls = []

    async def fake_publish_to_x(**kwargs):
        calls.append(kwargs)
        n = len(calls)
        return {"tweet_id": f"id{n}", "permalink": f"https://x.com/tester/status/id{n}"}

    monkeypatch.setattr("app.services.x_connector.publish_to_x", fake_publish_to_x)
    monkeypatch.setattr(publisher.scheduled, "reconcile_post_scheduled_status", lambda *a, **k: None)
    monkeypatch.setattr(publisher.outcomes, "capture_post_published", lambda **kw: None)

    sp_id = str(single_post_setup.sp.id)

    # First dispatch: publishes normally, commits status='published'.
    first = publisher.publish_scheduled_post.apply(args=[sp_id])
    assert not first.failed()
    assert len(calls) == 1

    db.expire_all()
    sp = db.query(ScheduledPost).filter(ScheduledPost.id == single_post_setup.sp.id).first()
    assert sp.status == "published"

    # Second dispatch (simulated retry/redelivery of the same row).
    second = publisher.publish_scheduled_post.apply(args=[sp_id])
    assert not second.failed()
    assert second.result["status"] == "skipped"

    # No second platform POST for the same scheduled row — total stays at 1.
    assert len(calls) == 1
    assert sp.platform_post_id == "id1"


def test_platform_rejection_fails_once_with_a_clean_message(
    db, single_post_setup, monkeypatch
):
    """A 4xx from the connector: one attempt, terminal 'failed', no retry armed.

    The prod case was an X 403 — the account was not permitted to
    post. It came back as a 502, so the task retried it 3× over ~6 minutes and
    then showed the user the raw exception string, prefix and all. Both halves
    are pinned here: the attempt is not repeated, and `last_error` — which is
    read verbatim into the failure email/telegram — carries the platform's own
    message with no "400: " glued to the front.
    """
    import app.tasks.publisher as publisher
    from fastapi import HTTPException

    calls = []

    async def fake_publish_to_x(**kwargs):
        calls.append(kwargs)
        raise HTTPException(
            status_code=400,
            detail="X rejected the post: You are not permitted to perform this action.",
        )

    monkeypatch.setattr("app.services.x_connector.publish_to_x", fake_publish_to_x)
    monkeypatch.setattr(publisher.scheduled, "reconcile_post_scheduled_status", lambda *a, **k: None)
    monkeypatch.setattr(publisher.outcomes, "capture_post_published", lambda **kw: None)
    monkeypatch.setattr(
        "app.services.publish_failure_alert.notify_publish_failure",
        lambda *a, **k: None,
    )

    result = publisher.publish_scheduled_post.apply(args=[str(single_post_setup.sp.id)])

    assert not result.failed(), f"task raised instead of failing cleanly: {result.result!r}"
    assert result.result["status"] == "failed"
    # ONE attempt — a retry here would re-upload media and delay the user's
    # failure notice by minutes for an outcome that cannot change.
    assert len(calls) == 1

    db.expire_all()
    sp = db.query(ScheduledPost).filter(ScheduledPost.id == single_post_setup.sp.id).first()
    assert sp.status == "failed"
    assert sp.next_retry_at is None, "a permanent rejection must not arm a retry"
    assert sp.last_error == (
        "X rejected the post: You are not permitted to perform this action."
    ), f"status-code prefix leaked into the user-facing error: {sp.last_error!r}"


def test_platform_rejection_is_not_reported_as_a_backend_exception(
    db, single_post_setup, monkeypatch, caplog
):
    """A terminal 4xx is logged at WARNING, without a traceback.

    The product analytics handler turns any ERROR record carrying exc_info into a captured
    `$exception`, so logging a platform refusal at ERROR filed it in Error
    Tracking as a publisher crash — a stack ending at `raise HTTPException` in
    x_connector_publish, which no code change can prevent because the platform,
    not the publisher, decided. The failure still has to be visible (this logger
    is on the product analytics WARNING whitelist), so the level is what's pinned here,
    not the silence.
    """
    import logging

    import app.tasks.publisher as publisher
    from fastapi import HTTPException

    async def fake_publish_to_x(**kwargs):
        raise HTTPException(status_code=400, detail="X rejected the post: nope.")

    monkeypatch.setattr("app.services.x_connector.publish_to_x", fake_publish_to_x)
    monkeypatch.setattr(publisher.scheduled, "reconcile_post_scheduled_status", lambda *a, **k: None)
    monkeypatch.setattr(publisher.outcomes, "capture_post_published", lambda **kw: None)
    monkeypatch.setattr(
        "app.services.publish_failure_alert.notify_publish_failure",
        lambda *a, **k: None,
    )

    with caplog.at_level(logging.WARNING, logger="app.tasks.publisher"):
        publisher.publish_scheduled_post.apply(args=[str(single_post_setup.sp.id)])

    failures = [
        r for r in caplog.records
        if r.name == "app.tasks.publisher" and "Failed to publish" in r.getMessage()
    ]
    assert failures, "the failure must still be logged — it is the only ops signal"
    for record in failures:
        assert record.levelno == logging.WARNING, (
            "a platform rejection logged at ERROR becomes an error-tracking issue"
        )
        # `exc_info=False` leaves the attribute False, not None — either way the
        # Product analytics handler falls through to its non-exception branch.
        assert not record.exc_info, (
            "a traceback here is unactionable: the raise site is our own 4xx translation"
        )


def test_unexpected_publish_failure_still_reports_with_a_traceback(
    db, single_post_setup, monkeypatch, caplog
):
    """The other half: a non-HTTP crash keeps ERROR + exc_info.

    Without this, the fix above could be over-applied and turn every publish bug
    into a warning nobody reads.
    """
    import logging

    import app.tasks.publisher as publisher

    async def fake_publish_to_x(**kwargs):
        raise RuntimeError("connector blew up")

    monkeypatch.setattr("app.services.x_connector.publish_to_x", fake_publish_to_x)
    monkeypatch.setattr(publisher.scheduled, "reconcile_post_scheduled_status", lambda *a, **k: None)
    monkeypatch.setattr(publisher.outcomes, "capture_post_published", lambda **kw: None)
    monkeypatch.setattr(
        "app.services.publish_failure_alert.notify_publish_failure",
        lambda *a, **k: None,
    )

    with caplog.at_level(logging.WARNING, logger="app.tasks.publisher"):
        publisher.publish_scheduled_post.apply(args=[str(single_post_setup.sp.id)])

    failures = [
        r for r in caplog.records
        if r.name == "app.tasks.publisher" and "Failed to publish" in r.getMessage()
    ]
    assert failures, "an unexpected crash must be logged"
    assert any(
        r.levelno == logging.ERROR and r.exc_info is not None for r in failures
    ), "an unexpected crash must keep ERROR + traceback so error tracking captures it"
