"""Every failed delivery says why as a code.

``scheduled_posts.failure_code`` and ``publish_tasks.failure_code`` are written
in the same commit as ``status='failed'`` — so prod-watch's wall, the MCP
reconnect hand-off and the error summary can read a code instead of re-reading
the prose in ``last_error``. Each failure branch is driven here against real
rows; only the outbound channels (and the platform call) are faked.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.services import publish_failure_codes as codes
from app.tasks.publisher.constants import SCHEDULED_MAX_RETRIES
from tests.factories import (
    make_credit_purchase,
    make_post,
    make_publish_task,
    make_scheduled_post,
    make_threads_connection,
    make_x_connection,
)


@pytest.fixture(autouse=True)
def _quiet_channels(monkeypatch):
    import app.tasks.publisher as publisher

    monkeypatch.setattr(publisher.outcomes, "capture_post_published", lambda **kw: None)
    monkeypatch.setattr("app.tasks.telegram_send.enqueue_notification", lambda *a, **kw: None)
    monkeypatch.setattr(
        "app.services.publish_failure_alert._deliver_email", lambda *a, **kw: True
    )
    monkeypatch.setattr("app.services.task_redis.set_publish_result", lambda *a, **kw: None)
    monkeypatch.setattr("app.services.task_redis.clear_publish_task", lambda *a, **kw: None)


class _Task:
    """The bits of a bound Celery task the handlers read."""

    max_retries = 2

    def __init__(self, retries: int = 0):
        self.request = SimpleNamespace(retries=retries)

    def retry(self, countdown, exc):
        raise _Retried()


class _Retried(Exception):
    pass


def _publishing_row(db, user, conn=None, **kw) -> ScheduledPost:
    conn = conn or make_x_connection(db, user, platform_username="tester")
    post = make_post(db, user, content="hi", status="scheduled", social_connection_id=conn.id)
    return make_scheduled_post(
        db, user, post, conn,
        scheduled_at=datetime.now(timezone.utc) - timedelta(minutes=1),
        status="publishing", **kw,
    )


def _sp(db, sp_id) -> ScheduledPost:
    db.expire_all()
    return db.query(ScheduledPost).filter(ScheduledPost.id == sp_id).one()


def _pt(db, pt_id) -> PublishTask:
    db.expire_all()
    return db.query(PublishTask).filter(PublishTask.id == pt_id).one()


def _restricted() -> HTTPException:
    return codes.with_failure_code(
        HTTPException(status_code=400, detail="blocked"), codes.ACCOUNT_RESTRICTED
    )


def _reply_permission():
    from app.services.connectors import ThreadsReplyPermissionError

    return ThreadsReplyPermissionError()


# ─── the vocabulary ───────────────────────────────────────────────────────────


def test_every_code_fits_the_column_and_unknown_codes_are_refused():
    assert all(len(code) <= 40 for code in codes.FAILURE_CODES)
    with pytest.raises(ValueError):
        codes.with_failure_code(HTTPException(status_code=400), "made_up")


# ─── handle_scheduled_publish_failure ─────────────────────────────────────────


@pytest.mark.parametrize(
    "make_exc,expected",
    [
        (lambda: HTTPException(status_code=403, detail="Account authorization expired. Please reconnect."), codes.AUTH),
        (lambda: HTTPException(status_code=401, detail="whatever"), codes.AUTH),
        (_reply_permission, codes.REPLY_PERMISSION),
        (lambda: HTTPException(status_code=409, detail={"code": "x_reauth_required", "message": "m"}), codes.X_REAUTH_REQUIRED),
        (_restricted, codes.ACCOUNT_RESTRICTED),
        (lambda: HTTPException(status_code=400, detail="X rejected the post: duplicate"), codes.CLIENT_ERROR),
        (lambda: HTTPException(status_code=429, detail="slow down"), codes.RATE_LIMITED),
    ],
)
def test_scheduled_terminal_failures_carry_their_code(db, test_user, make_exc, expected):
    from app.tasks.publisher.failures import handle_scheduled_publish_failure

    sp = _publishing_row(db, test_user)
    conn = sp.social_connection
    db.commit()

    result = handle_scheduled_publish_failure(
        _Task(), db, sp, conn, make_exc(), scheduled_post_id=str(sp.id), started_at=0.0
    )

    assert result["status"] == "failed"
    fresh = _sp(db, sp.id)
    assert (fresh.status, fresh.failure_code) == ("failed", expected)


def test_scheduled_mcp_refusal_is_not_auth(db, test_user):
    from app.services.publish.mcp_authorization import MCP_ACCESS_DENIED_ERROR
    from app.tasks.publisher.failures import handle_scheduled_publish_failure

    sp = _publishing_row(db, test_user)
    db.commit()
    # Our refusal is known by the code it carries, never its sentence.
    exc = codes.with_failure_code(
        HTTPException(status_code=403, detail=MCP_ACCESS_DENIED_ERROR), codes.AI_APP_NOT_AUTHORIZED
    )

    handle_scheduled_publish_failure(
        _Task(), db, sp, None, exc, scheduled_post_id=str(sp.id), started_at=0.0
    )

    assert _sp(db, sp.id).failure_code == codes.AI_APP_NOT_AUTHORIZED


def test_scheduled_transient_retry_writes_no_code_and_exhaustion_does(db, test_user):
    from app.tasks.publisher.constants import SCHEDULED_MAX_RETRIES
    from app.tasks.publisher.failures import handle_scheduled_publish_failure

    sp = _publishing_row(db, test_user)
    db.commit()
    with pytest.raises(_Retried):
        handle_scheduled_publish_failure(
            _Task(), db, sp, None, HTTPException(status_code=502, detail="down"),
            scheduled_post_id=str(sp.id), started_at=0.0,
        )
    fresh = _sp(db, sp.id)
    assert (fresh.status, fresh.failure_code) == ("publishing", None)

    fresh.retry_count = SCHEDULED_MAX_RETRIES
    db.commit()
    handle_scheduled_publish_failure(
        _Task(), db, fresh, None, TimeoutError("timed out"),
        scheduled_post_id=str(sp.id), started_at=0.0,
    )
    fresh = _sp(db, sp.id)
    assert (fresh.status, fresh.failure_code) == ("failed", codes.RETRIES_EXHAUSTED)


# ─── handle_direct_publish_failure ────────────────────────────────────────────


def _direct(db, user, exc, *, retries=0):
    from app.tasks.publisher.failures import handle_direct_publish_failure

    conn = make_x_connection(db, user, platform_username="tester")
    row = make_publish_task(db, user, connection=conn, platform="x", status="publishing")
    db.commit()
    handle_direct_publish_failure(
        _Task(retries), db, exc,
        task_id="t-1", user_id=str(user.id), post_id=str(row.post_id), platform="x",
        connection_id=str(conn.id), publish_task_id=str(row.id), has_checkpoint_row=True,
        text="hi", published_count=0, part_count=1, started_at=0.0,
        batch_id=None, batch_size=None,
    )
    return _pt(db, row.id)


@pytest.mark.parametrize(
    "make_exc,expected",
    [
        (lambda: HTTPException(status_code=403, detail="Account authorization expired. Please reconnect."), codes.AUTH),
        (_reply_permission, codes.REPLY_PERMISSION),
        (lambda: HTTPException(status_code=409, detail={"code": "x_reauth_required", "message": "m"}), codes.X_REAUTH_REQUIRED),
        (_restricted, codes.ACCOUNT_RESTRICTED),
        (lambda: HTTPException(status_code=400, detail="too long"), codes.CLIENT_ERROR),
        (lambda: HTTPException(status_code=429, detail="slow down"), codes.RATE_LIMITED),
    ],
)
def test_direct_terminal_failures_carry_their_code(db, test_user, make_exc, expected):
    row = _direct(db, test_user, make_exc())
    assert (row.status, row.failure_code) == ("failed", expected)


def test_direct_retries_exhausted(db, test_user):
    row = _direct(db, test_user, HTTPException(status_code=502, detail="down"), retries=2)
    assert (row.status, row.failure_code) == ("failed", codes.RETRIES_EXHAUSTED)


def _storage_unreadable() -> HTTPException:
    """The 502 a connector raises when it cannot read the post's own media from
    our storage (`linkedin_connector`) — retried, but ours when it runs out."""
    return codes.with_failure_code(
        HTTPException(status_code=502, detail="Could not read the post's media."),
        codes.INTERNAL_ERROR,
    )


def test_direct_exhaustion_on_our_storage_is_internal_error(db, test_user):
    """An unreadable attachment ended as retries_exhausted ("the
    platform didn't respond") though the platform was never called."""
    row = _direct(db, test_user, _storage_unreadable(), retries=2)
    assert (row.status, row.failure_code) == ("failed", codes.INTERNAL_ERROR)


def _threads_account_scoped() -> HTTPException:
    """Threads' code-2 write refusal with its quota probe at 200 (connectors.errors
    ``_raise_threads_write_error``): retried, account_restricted when it lasts."""
    return codes.with_failure_code(
        HTTPException(status_code=502, detail="Threads refused to publish from @a."),
        codes.ACCOUNT_RESTRICTED,
    )


def test_direct_threads_account_scoped_retries_then_ends_restricted(db, test_user):
    """INFRA: a one-off code 2 failed a post fast as account_restricted;
    the same post published 57 s later. First sight retries; exhausted, restricted."""
    with pytest.raises(_Retried):
        _direct(db, test_user, _threads_account_scoped(), retries=0)
    row = _direct(db, test_user, _threads_account_scoped(), retries=2)
    assert (row.status, row.failure_code) == ("failed", codes.ACCOUNT_RESTRICTED)


@pytest.mark.parametrize("hours_ago,expected", [
    (10, codes.RETRIES_EXHAUSTED),
    (72, codes.ACCOUNT_RESTRICTED),
])
def test_threads_outage_is_no_restriction_for_an_account_that_published_lately(
    db, test_user, hours_ago, expected,
):
    """Prod 12-14: an outage longer than the direct retries ended "account
    restricted" for an account that had published ten hours before. A block that
    has lasted past a day still says so. Both publishers, either table's proof."""
    from app.tasks.publisher.failures import (
        handle_direct_publish_failure,
        handle_scheduled_publish_failure,
    )

    at = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
    conn = make_threads_connection(db, test_user)
    other = make_threads_connection(db, test_user, platform_username="other")

    def direct(connection):
        post = make_post(db, test_user, content="now", status="draft", social_connection_id=connection.id)
        pt = make_publish_task(db, test_user, connection=connection, platform="threads", post=post, status="publishing")
        db.commit()
        handle_direct_publish_failure(
            _Task(2), db, _threads_account_scoped(), task_id="t", user_id=str(test_user.id),
            post_id=str(post.id), platform="threads", connection_id=str(connection.id),
            publish_task_id=str(pt.id), has_checkpoint_row=True, text="now",
            published_count=0, part_count=1, started_at=0.0, batch_id=None, batch_size=None,
        )
        return _pt(db, pt.id).failure_code

    before = make_post(db, test_user, content="before", status="archived", social_connection_id=conn.id)
    make_publish_task(db, test_user, connection=conn, platform="threads", post=before,
                      status="success", completed_at=at)
    sp = _publishing_row(db, test_user, conn=conn, retry_count=SCHEDULED_MAX_RETRIES)
    db.commit()

    assert direct(conn) == expected
    assert direct(other) == codes.ACCOUNT_RESTRICTED  # another channel's post proves nothing
    handle_scheduled_publish_failure(
        _Task(), db, _sp(db, sp.id), conn, _threads_account_scoped(),
        scheduled_post_id=str(sp.id), started_at=0.0,
    )
    assert _sp(db, sp.id).failure_code == expected

    scheduled = _publishing_row(db, test_user, conn=other)
    scheduled.status, scheduled.published_at = "published", at
    db.commit()
    assert direct(other) == expected


def test_scheduled_exhaustion_on_our_storage_is_internal_error(db, test_user):
    from app.tasks.publisher.constants import SCHEDULED_MAX_RETRIES
    from app.tasks.publisher.failures import handle_scheduled_publish_failure

    sp = _publishing_row(db, test_user, retry_count=SCHEDULED_MAX_RETRIES)
    db.commit()
    handle_scheduled_publish_failure(
        _Task(), db, sp, None, _storage_unreadable(),
        scheduled_post_id=str(sp.id), started_at=0.0,
    )
    fresh = _sp(db, sp.id)
    assert (fresh.status, fresh.failure_code) == ("failed", codes.INTERNAL_ERROR)


# ─── the real task path: a dead grant on both tables ──────────────────────────


def test_an_auth_failure_through_both_publishers_writes_auth(db, test_user, monkeypatch):
    """The acceptance case: X answers 403 on the grant → failure_code='auth'."""
    import app.tasks.publisher as publisher

    async def dead_grant(**kwargs):
        raise HTTPException(status_code=403, detail="Account authorization expired. Please reconnect.")

    monkeypatch.setattr("app.services.x_connector.publish_to_x", dead_grant)
    make_credit_purchase(db, test_user, credits=20)
    sp = _publishing_row(db, test_user)
    conn = make_x_connection(db, test_user, platform_username="other")
    post = make_post(db, test_user, content="now", status="draft", social_connection_id=conn.id)
    pt = make_publish_task(
        db, test_user, connection=conn, platform="x", post=post, status="publishing",
        resolved_parts=[{"text": "now", "media_ids": []}], published_part_count=0,
    )
    db.commit()

    publisher.publish_scheduled_post.apply(args=[str(sp.id)])
    publisher.publish_post_task.apply(kwargs={
        "user_id": str(test_user.id), "post_id": str(post.id), "platform": "x",
        "connection_id": str(conn.id), "text": "now", "publish_task_id": str(pt.id),
    })

    assert (_sp(db, sp.id).status, _sp(db, sp.id).failure_code) == ("failed", codes.AUTH)
    assert (_pt(db, pt.id).status, _pt(db, pt.id).failure_code) == ("failed", codes.AUTH)


# ─── the scheduled publisher's early returns ─────────────────────────────────


def test_scheduled_unsupported_platform(db, test_user):
    import app.tasks.publisher as publisher

    make_credit_purchase(db, test_user, credits=20)
    conn = make_x_connection(db, test_user, platform_username="tester")
    sp = _publishing_row(db, test_user, conn=conn)
    conn.platform = "myspace"
    db.commit()
    publisher.publish_scheduled_post.apply(args=[str(sp.id)])
    assert _sp(db, sp.id).failure_code == codes.UNSUPPORTED_PLATFORM


def test_dead_connection_pass_fails_due_rows_as_auth(db, test_user, monkeypatch):
    from app.services.dead_connection_deliveries import fail_due_deliveries_on_dead_connections

    monkeypatch.setattr(
        "app.services.publish_failure_alert.notify_dead_connection_deliveries",
        lambda *a, **kw: None,
    )
    conn = make_threads_connection(db, test_user, token_status="expired")
    post = make_post(db, test_user, content="hi", status="scheduled", social_connection_id=conn.id)
    sp = make_scheduled_post(
        db, test_user, post, conn,
        scheduled_at=datetime.now(timezone.utc) - timedelta(minutes=1), status="pending",
    )
    db.commit()

    assert fail_due_deliveries_on_dead_connections(db, datetime.now(timezone.utc)) == 1
    assert (_sp(db, sp.id).status, _sp(db, sp.id).failure_code) == ("failed", codes.AUTH)


# ─── direct-row writers outside the task ─────────────────────────────────────


def test_reaper_writes_reaped(db, test_user):
    from app.tasks.publisher import reap_stale_publish_tasks

    stale = datetime.now(timezone.utc) - timedelta(minutes=30)
    row = make_publish_task(db, test_user, status="pending", created_at=stale, attempt_started_at=stale)
    db.commit()
    reap_stale_publish_tasks()
    assert (_pt(db, row.id).status, _pt(db, row.id).failure_code) == ("failed", codes.REAPED)


def test_paced_out_reply_writes_reply_paced(db, test_user, monkeypatch):
    from app.tasks.publisher import reply_gate

    monkeypatch.setattr(reply_gate, "_notify_skipped", lambda *a, **kw: None)
    row = make_publish_task(db, test_user, status="publishing")
    db.commit()
    reply_gate._skip_direct(db, row)
    assert _pt(db, row.id).failure_code == codes.REPLY_PACED


def test_disconnect_fails_live_rows_as_connection_missing(db, test_user):
    from app.services.publish.cancel import fail_publish_tasks_for_disconnect

    conn = make_x_connection(db, test_user)
    row = make_publish_task(db, test_user, connection=conn, status="pending")
    db.commit()
    fail_publish_tasks_for_disconnect(db, test_user.id, conn.id)
    db.commit()
    assert _pt(db, row.id).failure_code == codes.CONNECTION_MISSING


# ─── a failed row that goes again carries no stale code ──────────────────────


def test_success_and_rearm_clear_the_code(db, test_user):
    from app.services.publish.direct import rearm_publish_task
    from app.tasks.publisher.settlement import record_publish_task_outcome

    row = make_publish_task(db, test_user, status="publishing")
    db.commit()
    record_publish_task_outcome(
        db, row.id, "failed", "x", failure_code=codes.CLIENT_ERROR,
        media_reason=codes.THREADS_VIDEO_TOO_LONG,
    )
    assert _pt(db, row.id).failure_code == codes.CLIENT_ERROR
    assert _pt(db, row.id).media_reason == codes.THREADS_VIDEO_TOO_LONG

    rearm_publish_task(_pt(db, row.id))
    db.commit()
    assert (_pt(db, row.id).status, _pt(db, row.id).failure_code, _pt(db, row.id).media_reason) == (
        "pending", None, None,
    )

    record_publish_task_outcome(
        db, row.id, "failed", "x", failure_code=codes.CLIENT_ERROR,
        media_reason=codes.THREADS_VIDEO_TOO_LONG,
    )
    record_publish_task_outcome(db, row.id, "publishing")
    assert (_pt(db, row.id).failure_code, _pt(db, row.id).media_reason) == (None, None)


def test_a_whole_success_drops_an_earlier_error_and_a_partial_one_keeps_it(db, test_user):
    """A retry that went out whole keeps no earlier try's error; a chain stopped
    with its prefix live (``chain._stop_direct``) keeps the reason it stopped."""
    from app.tasks.publisher.settlement import record_publish_task_outcome

    whole = make_publish_task(db, test_user, status="publishing", last_error="The platform did not answer")
    stopped = make_publish_task(db, test_user, status="publishing", last_error="AI app access revoked/paused")
    db.commit()

    record_publish_task_outcome(db, whole.id, "success")
    record_publish_task_outcome(db, stopped.id, "success", partial=True)

    assert (_pt(db, whole.id).status, _pt(db, whole.id).last_error) == ("success", None)
    assert (_pt(db, stopped.id).status, _pt(db, stopped.id).last_error) == (
        "success", "AI app access revoked/paused",
    )


def test_a_chain_stopped_by_policy_keeps_its_code_and_says_it_stopped(db, test_user):
    """A partial ``success`` (``chain._stop_direct``) writes the stop's code; the
    public text says the thread stopped part-way, then why — by the code and
    the status, never by ``last_error``'s words."""
    from app.services.publish.error_summary import STOPPED_PREFIX, public_delivery_error
    from app.tasks.publisher.settlement import record_publish_task_outcome

    stopped = make_publish_task(db, test_user, status="publishing", last_error="AI app access revoked/paused")
    db.commit()
    record_publish_task_outcome(
        db, stopped.id, "success", partial=True, failure_code=codes.AI_APP_NOT_AUTHORIZED,
    )
    row = _pt(db, stopped.id)
    assert (row.status, row.failure_code) == ("success", codes.AI_APP_NOT_AUTHORIZED)

    for status in ("success", "published"):
        text = public_delivery_error(row.failure_code, row.last_error, status)
        assert text.startswith(STOPPED_PREFIX) and "approve" in text
    assert not public_delivery_error(row.failure_code, row.last_error, "failed").startswith(STOPPED_PREFIX)
    # A whole delivery has no code and no stop line.
    assert public_delivery_error(None, None, "published") is None


def test_the_stop_alert_says_how_many_parts_went_out_and_why(db, test_user):
    """The bell, Telegram and the letter of a stopped chain: the code's reason
    and the planned count, no reconnect."""
    from app.models.notification import Notification
    from app.services.publish_failure_alert import notify_publish_failure

    notify_publish_failure(
        db, user_id=test_user.id, post_id=None, connection=None, platform="x",
        failure_code=codes.AI_APP_NOT_AUTHORIZED, dedup_key="stop-test", is_scheduled=True,
        published_part_count=1, part_count=3,
    )
    note = db.query(Notification).filter(Notification.user_id == test_user.id).one()
    assert note.type == "post_failed"
    assert "may no longer publish" in note.body and "1 of 3 parts were published" in note.body
    assert "reconnect" not in note.body.lower()


# ─── log level of a failed attempt ──────────────────────────────
# A connector's 5xx about to be retried is INFO with no stack (no product analytics
# $exception); exhausted it is ERROR with a stack; our own bug is ERROR with a
# stack on every attempt.


def _failed_records(caplog):
    return [
        (r.levelno, bool(r.exc_info))
        for r in caplog.records if r.getMessage().startswith("Failed to publish")
    ]


@pytest.mark.parametrize(
    "make_exc,retry_count,expected",
    [
        (lambda: HTTPException(status_code=502, detail="Instagram had a temporary problem."), 0, (logging.INFO, False)),
        (lambda: HTTPException(status_code=502, detail="Instagram had a temporary problem."), SCHEDULED_MAX_RETRIES, (logging.ERROR, True)),
        (lambda: RuntimeError("our bug"), 0, (logging.ERROR, True)),
    ],
)
def test_scheduled_failure_log_level(db, test_user, caplog, make_exc, retry_count, expected):
    from app.tasks.publisher.failures import handle_scheduled_publish_failure, logger

    sp = _publishing_row(db, test_user, retry_count=retry_count)
    db.commit()
    caplog.set_level(logging.INFO, logger=logger.name)
    try:
        handle_scheduled_publish_failure(
            _Task(), db, sp, None, make_exc(), scheduled_post_id=str(sp.id), started_at=0.0,
        )
    except _Retried:
        assert retry_count == 0
    assert _failed_records(caplog) == [expected]


@pytest.mark.parametrize(
    "make_exc,retries,expected",
    [
        (lambda: HTTPException(status_code=502, detail="Instagram had a temporary problem."), 0, (logging.INFO, False)),
        (lambda: HTTPException(status_code=502, detail="Instagram had a temporary problem."), SCHEDULED_MAX_RETRIES, (logging.ERROR, True)),
        (lambda: RuntimeError("our bug"), 0, (logging.ERROR, True)),
    ],
)
def test_direct_failure_log_level(db, test_user, caplog, make_exc, retries, expected):
    from app.tasks.publisher.failures import logger

    caplog.set_level(logging.INFO, logger=logger.name)
    try:
        _direct(db, test_user, make_exc(), retries=retries)
    except _Retried:
        assert retries == 0
    assert _failed_records(caplog) == [expected]
