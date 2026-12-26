"""What a failed delivery does: classify, record, notify, decide whether to retry.

The two handlers are deliberately parallel — same classification (auth 401/403 →
permanent, other 4xx → permanent, everything else → transient), same WARNING-vs-
ERROR rule (a platform's terminal rejection is a user outcome, not a backend
fault), same "a terminal outcome fires post_published exactly once". They differ
only in what they have to record: a ScheduledPost row, or a PublishTask meter row
plus the Redis result the FE poller reads. Keeping them side by side is what
makes a divergence between the two paths visible. Every terminal branch writes
the row's ``failure_code`` (``services/publish_failure_codes.py``) with its status.

A handler either returns the task's result dict or raises ``self.retry``.
"""

import logging

from app.services import publish_failure_codes as failure_codes

from . import outcomes
from .constants import (
    MAX_RETRIES,
    RETRY_DELAYS,
    SCHEDULED_MAX_RETRIES,
    SCHEDULED_RETRY_DELAYS,
    get_logger,
)
from .outcomes import notify_scheduled_failure
from .settlement import record_publish_task_outcome

logger = get_logger()


def _is_mcp_authorization_error(exc) -> bool:
    """A 403 ``require_mcp_delivery`` raised — ours, not the platform's.

    It carries ``ai_app_not_authorized`` for all three of its reasons (paused,
    revoked/denied, stale approval); each means the
    AI app may not deliver. None of them means the X grant is broken: the token
    was never used. Routing them through the auth branch told the user
    "Authentication failed — reconnect your X account", sent the failure alert
    to /accounts, recorded ``is_auth_error=true`` on ``post_published``, and —
    since the reconnect link shipped — handed the agent a reconnect_url for a
    healthy account (an ``auth`` code, which ``mcp/reconnect.reconnect_for_delivery``
    acts on).
    Only the pause was excluded; the other two are the same mistake.

    They stay terminal either way — the plain client-error branch is also
    no-retry — so this changes what the user is told, not what is attempted.
    """
    from app.services import publish_failure_codes as failure_codes

    # The same holds for a network in preview refused to its owner
    # (``publish/delivery._require_network_open``): ours, the grant is fine.
    return failure_codes.carried_code(exc) in (
        failure_codes.AI_APP_NOT_AUTHORIZED, failure_codes.UNSUPPORTED_PLATFORM,
    )


def _failure_log_level(exc, *, is_client_error: bool, will_retry: bool) -> tuple[int, bool]:
    """(level, exc_info) for a failed delivery attempt.

    4xx: WARNING, no stack — the platform refused the post, a user outcome.
    A connector's 5xx (its classified platform-side transient) that is about to
    be retried: INFO, no stack — not an exception yet; exhausted, it is ERROR.
    Anything that is not an HTTPException is our own fault: ERROR with a stack
    on every attempt, retried or not, so it reaches product analytics at first sight.
    """
    from fastapi import HTTPException as FastAPIHTTPException

    if is_client_error:
        return logging.WARNING, False
    if will_retry and isinstance(exc, FastAPIHTTPException) and exc.status_code >= 500:
        return logging.INFO, False
    return logging.ERROR, True


#: How long a publish that went out speaks against "this account is barred".
_PUBLISHED_LATELY_HOURS = 24


def _exhausted_code(db, exc, *, connection_id, live_parts: int) -> str:
    """The code of a transient failure out of retries (``exhausted_code``), with
    the connector's ``account_restricted`` checked against what the account did.

    Only Threads carries that code on a 5xx: its outage and a barred account
    answer alike, and the connector tells them apart by one quota read. That
    read can be wrong, and send the owner to look for a restriction that is
    not there. An account with a part or a post out in the last day is
    not barred: the platform failed, and that is what the row says. A lasting
    block (days of refusals) still ends as ``account_restricted``.
    """
    from datetime import datetime, timedelta, timezone

    from app.models.publish_task import PublishTask
    from app.models.scheduled_post import ScheduledPost

    code = failure_codes.exhausted_code(exc)
    if code != failure_codes.ACCOUNT_RESTRICTED:
        return code
    since = datetime.now(timezone.utc) - timedelta(hours=_PUBLISHED_LATELY_HOURS)
    if live_parts or db.query(PublishTask.id).filter(
        PublishTask.social_connection_id == connection_id,
        PublishTask.status == "success",
        PublishTask.completed_at >= since,
    ).first() or db.query(ScheduledPost.id).filter(
        ScheduledPost.social_connection_id == connection_id,
        ScheduledPost.status == "published",
        ScheduledPost.published_at >= since,
    ).first():
        return failure_codes.RETRIES_EXHAUSTED
    return code


def _retry(task, *, countdown, exc, continuation: bool):
    """The transient retry. A continuation run (dispatched with a generation)
    retries WITHOUT it: by now ``chain.record_part`` may have reset the
    generation and cleared the cursor, and a retry carrying the old one is
    ``stale`` at entry (``chain.entry_verdict``) — the chain then stranded
    ``publishing`` with no cursor for the scanner to lead. Without it the
    retry resumes from ``published_part_count`` under the same claim and
    conditioned writes as any retry; a row that still waits answers
    ``waiting`` and the scanner re-claims it after the lease, as before."""
    if not continuation:
        return task.retry(countdown=countdown, exc=exc)
    kwargs = {**(task.request.kwargs or {}), "generation": None, "part_index": None}
    return task.retry(countdown=countdown, exc=exc, kwargs=kwargs)


def handle_scheduled_publish_failure(
    task, db, sp, conn, exc, *, scheduled_post_id, started_at, continuation: bool = False,
) -> dict:
    """Terminal/transient handling for ``publish_scheduled_post``.

    ``started_at`` is a ``time.monotonic()`` reading taken when the task began;
    ``continuation``: the run carried a generation (:func:`_retry`).
    """
    import time

    from fastapi import HTTPException as FastAPIHTTPException

    e = exc

    # Don't retry auth errors (401/403) — they won't fix themselves. Our own
    # refusal of an AI-app delivery is a 403 too, but not a broken connection:
    # it takes the plain client-error branch, so nobody is told to reconnect.
    is_auth_error = (
        isinstance(e, FastAPIHTTPException) and e.status_code in (401, 403)
        and not _is_mcp_authorization_error(e)
    )
    # Don't retry other client errors (4xx) — they're permanent
    is_client_error = (
        isinstance(e, FastAPIHTTPException) and 400 <= e.status_code < 500
    )

    # Classify BEFORE logging: a 4xx from a connector is the platform
    # deliberately refusing the post (restricted account, duplicate
    # content, media too large, reconnect required) — a user-facing
    # outcome, not an application fault. Logged at ERROR with a
    # traceback it landed in product analytics Error Tracking as a backend
    # exception, so an X account that X won't let post read like a bug
    # in the publisher, with a stack nobody can act on. WARNING keeps it
    # visible (this logger is on the product analytics warning whitelist) without
    # the error stream; the outcome itself is already carried by the
    # post_published(success=False) event and the user's failure alert.
    # A connector's 5xx is a classified platform-side transient: while it is
    # about to be retried it is INFO with no stack (Instagram's
    # 2207003 media-download timeout paged a P1 for a post its retry
    # published). Exhausted, it is ERROR; our own bug (not an HTTPException)
    # is ERROR with a stack on every attempt.
    attempt = (sp.retry_count or 0) + 1
    level, with_stack = _failure_log_level(
        e, is_client_error=is_client_error, will_retry=attempt <= SCHEDULED_MAX_RETRIES,
    )
    logger.log(
        level,
        # The text stays as is: prod-watch's hogql BURST_ONLY matches it.
        "Failed to publish scheduled post %s: %s", scheduled_post_id, str(e),
        exc_info=with_stack,
        extra={
            "scheduled_post_id": scheduled_post_id,
            "user_id": str(sp.user_id),
            "platform": conn.platform if conn else None,
            "post_id": str(sp.post_id),
            "attempt": attempt,
        },
    )

    # `str(HTTPException)` is "<code>: <detail>": take the detail alone for
    # the stored diagnostic; a dict detail (the 409 reauth body) would not
    # fit the text column, so those keep the string form and are overwritten
    # by their own branch. No user surface reads this text — the API, MCP
    # and the failure alerts word the row's ``failure_code``.
    if isinstance(e, FastAPIHTTPException) and isinstance(e.detail, str):
        sp.last_error = e.detail
    else:
        sp.last_error = str(e)
    # Only the client_error branch below sets one: every other outcome of this
    # attempt carries no media reason.
    sp.media_reason = None

    def _emit_failure(*, auth: bool) -> None:
        notify_scheduled_failure(
            db,
            sp,
            conn,
            error=sp.last_error or str(e),
            duration_ms=int((time.monotonic() - started_at) * 1000),
            is_auth_error=auth,
            # Why the platform refused the media, from its fixed code (Threads'
            # container error_message); the alert says it beside client_error.
            media_reason=sp.media_reason,
        )

    # Missing Threads reply permission (Meta code 10). Empirically flip
    # the connection flag so the FE shows the reconnect notice and future
    # multi-part attempts are blocked pre-flight; fail permanently (no
    # retry — a reconnect is required, retrying won't help).
    from app.services.connectors import ThreadsReplyPermissionError
    if isinstance(e, ThreadsReplyPermissionError):
        if conn is not None:
            conn.reply_permission = False
        sp.status = "failed"
        sp.failure_code = failure_codes.REPLY_PERMISSION
        sp.next_retry_at = None
        sp.last_error = (
            "Reconnect your Threads account to enable multi-part thread "
            "posts (reply permission missing)."
        )
        outcomes.commit_scheduled_outcome(db, sp, success=False)
        logger.info(
            "Threads reply permission missing for connection %s; failed thread post %s (no retry)",
            sp.social_connection_id, scheduled_post_id,
        )
        _emit_failure(auth=True)
        return {"status": "failed", "error": sp.last_error}

    # Legacy X connection blocked by the OAuth 2.0 migration gate (409).
    # Permanent until the user reconnects — fail with a clear reason, no retry.
    from app.services.x_connector import X_REAUTH_CODE
    if (
        isinstance(e, FastAPIHTTPException)
        and isinstance(e.detail, dict)
        and e.detail.get("code") == X_REAUTH_CODE
    ):
        sp.status = "failed"
        sp.failure_code = failure_codes.X_REAUTH_REQUIRED
        sp.next_retry_at = None
        sp.last_error = (
            "Reconnect your X account to publish — X sign-in was upgraded "
            "to a more secure version."
        )
        outcomes.commit_scheduled_outcome(db, sp, success=False)
        logger.info(
            "X reauth required for scheduled post %s; failed (no retry)",
            scheduled_post_id,
        )
        _emit_failure(auth=True)
        return {"status": "failed", "error": sp.last_error}

    if is_auth_error:
        sp.status = "failed"
        sp.failure_code = failure_codes.carried_code(e) or failure_codes.AUTH
        sp.last_error = f"{sp.last_error} (not retried — reconnect your account)"
        sp.next_retry_at = None
        outcomes.commit_scheduled_outcome(db, sp, success=False)
        logger.info("Auth error for scheduled post %s, marking as failed immediately", scheduled_post_id)
        _emit_failure(auth=True)
        return {"status": "failed", "error": str(e)}

    if is_client_error:
        # 4xx other than auth: permanent, do not retry.
        sp.status = "failed"
        sp.failure_code = failure_codes.client_failure_code(e)
        # Stored so the planner says why, as the alert does.
        sp.media_reason = (
            failure_codes.carried_media_reason(e)
            if sp.failure_code == failure_codes.CLIENT_ERROR else None
        )
        sp.next_retry_at = None
        outcomes.commit_scheduled_outcome(db, sp, success=False)
        logger.info(
            "Client error (%s) for scheduled post %s, marking as failed without retry",
            getattr(e, "status_code", "?"),
            scheduled_post_id,
        )
        _emit_failure(auth=False)
        return {"status": "failed", "error": str(e)}

    sp.retry_count += 1
    if sp.retry_count <= SCHEDULED_MAX_RETRIES:
        from datetime import datetime, timedelta, timezone

        delay = SCHEDULED_RETRY_DELAYS[sp.retry_count - 1]
        sp.next_retry_at = datetime.now(timezone.utc) + timedelta(seconds=delay)
        db.commit()
        # Transient retry — don't emit post_published yet. Only the
        # terminal outcome (success or exhausted retries) gets reported.
        raise _retry(task, countdown=delay, exc=e, continuation=continuation)
    else:
        sp.status = "failed"
        sp.failure_code = _exhausted_code(
            db, e, connection_id=sp.social_connection_id,
            live_parts=sp.published_part_count or 0,
        )
        sp.next_retry_at = None
        outcomes.commit_scheduled_outcome(db, sp, success=False)
        _emit_failure(auth=False)
        return {"status": "failed", "error": str(e)}


def handle_direct_publish_failure(
    task,
    db,
    exc,
    *,
    task_id,
    user_id: str,
    post_id: str,
    platform: str,
    connection_id: str,
    publish_task_id: str | None,
    has_checkpoint_row: bool,
    text: str,
    published_count: int,
    part_count: int,
    started_at,
    batch_id,
    batch_size,
    continuation: bool = False,
    media_count: int | None = None,
) -> dict:
    """Terminal/transient handling for ``publish_post_task``.

    ``published_count`` / ``part_count`` describe how far the chain got, which
    decides both the user-facing "(2 of 3 parts published)" suffix and whether a
    retry is safe at all. ``has_checkpoint_row`` is whether the PublishTask row
    was actually loaded — NOT whether an id was passed: an id whose row is gone
    checkpoints nothing, so it may not license a resume. ``media_count``: the
    media the delivery carried, for ``post_published`` (None: unknown).
    """
    import time

    from fastapi import HTTPException as FastAPIHTTPException

    from app.models.social_connection import SocialConnection
    from app.services.task_redis import clear_publish_task, set_publish_result

    e = exc

    # An AI-app authorization refusal is a 403 but not an auth failure — see above.
    is_auth_error = (
        isinstance(e, FastAPIHTTPException) and e.status_code in (401, 403)
        and not _is_mcp_authorization_error(e)
    )
    # Don't retry client errors (4xx) — they're permanent
    is_client_error = (
        isinstance(e, FastAPIHTTPException) and 400 <= e.status_code < 500
    )
    # Same reasoning as publish_scheduled_post: a terminal platform
    # rejection is an outcome to report to the user, not an exception to
    # file against the backend. Only unexpected failures carry a stack; a
    # platform transient about to be retried is INFO.
    #
    # With a PublishTask row every part is checkpointed above, so a
    # transient retry resumes after a partial chain without duplicating
    # earlier parts. Without a row there is no checkpoint — a retry would
    # restart at part 1 and double-post it (no idempotency key on the
    # platform APIs), so a partial chain must fail terminally instead.
    can_resume = has_checkpoint_row or published_count == 0
    will_retry = can_resume and task.request.retries < task.max_retries
    level, with_stack = _failure_log_level(
        e, is_client_error=is_client_error, will_retry=will_retry,
    )
    logger.log(
        level,
        # The text stays as is: prod-watch's hogql BURST_ONLY matches it.
        "Failed to publish post %s to %s: %s", post_id, platform, str(e),
        exc_info=with_stack,
        extra={
            "user_id": user_id,
            "post_id": post_id,
            "platform": platform,
            "connection_id": connection_id,
            "attempt": task.request.retries + 1,
        },
    )

    if media_count is None:
        media_count = outcomes.delivery_media_count(db, None, post_id)

    def _emit_failure(*, auth: bool, err_msg: str, code: str) -> None:
        media_reason = (
            failure_codes.carried_media_reason(e)
            if code == failure_codes.CLIENT_ERROR else None
        )
        from app.models.publish_task import PublishTask

        # A comment added to a post that is out fails on the post's own row: both reports read it there.
        delivery = db.query(PublishTask).filter(PublishTask.id == publish_task_id).first() if publish_task_id else None
        outcomes.capture_post_published(
            user_id=user_id,
            post_id=post_id,
            platform=platform,
            source="manual",
            duration_ms=int((time.monotonic() - started_at) * 1000),
            success=False,
            error=err_msg,
            is_auth_error=auth,
            retry_count=task.request.retries,
            char_count=len(text) if text else None,
            batch_id=batch_id,
            target_count=batch_size,
            failure_code=code,
            media_reason=media_reason,
            media_count=media_count,
            delivery=delivery,
        )
        # The FE poller surfaces this live, but only while the tab is
        # open — deduped per (post, connection) so the alert and the
        # in-app toast can't stack up.
        from app.services.publish_failure_alert import notify_publish_failure
        conn = (
            db.query(SocialConnection)
            .filter(SocialConnection.id == connection_id)
            .first()
        )
        # One alert per attempt, not one per (post, account) forever.
        # upsert() is ON CONFLICT DO NOTHING, so with the old key a
        # second Publish now of the same post to the same account was
        # completely silent — no bell row, no Telegram, no email — and a
        # closed tab showed nothing at all. The PublishTask id is the
        # attempt; rows created before it existed keep the old key.
        dedup_key = (
            f"post:{post_id}:{connection_id}:{publish_task_id}"
            if publish_task_id
            else f"post:{post_id}:{connection_id}"
        )
        notify_publish_failure(
            db,
            user_id=user_id,
            post_id=post_id,
            connection=conn,
            platform=platform,
            # Fixed copy from the code; err_msg (raw) is product analytics' only.
            failure_code=code,
            dedup_key=dedup_key,
            is_auth_error=auth,
            # Nothing was scheduled — the email said "we tried to publish
            # your scheduled post" for a Publish now.
            is_scheduled=False,
            published_part_count=published_count,
            part_count=part_count,
            media_reason=media_reason,
            delivery=delivery,
        )

    def _with_partial_progress(message: str) -> str:
        if published_count <= 0:
            return message
        return (
            f"{message} ({published_count} of "
            f"{part_count} parts published)"
        )

    if is_auth_error:
        # Display label, not the wire slug: this text is shown verbatim
        # in the publish modal, the bell row, Telegram and the email
        # ("reconnect your x account").
        from app.services.publish_failure_alert import platform_label

        auth_error = _with_partial_progress(
            f"Authentication failed — reconnect your "
            f"{platform_label(platform)} account"
        )
        auth_code = failure_codes.carried_code(e) or failure_codes.AUTH
        set_publish_result(task_id, {
            "status": "failed",
            "error": auth_error,
            "failure_code": auth_code,
            "published_part_count": published_count,
            "part_count": part_count,
            "platform": platform,
            "is_auth_error": True,
        })
        clear_publish_task(user_id, task_id)
        record_publish_task_outcome(
            db, publish_task_id, "failed", auth_error, failure_code=auth_code,
        )
        _emit_failure(auth=True, err_msg=auth_error, code=auth_code)
        return {"status": "failed"}

    if is_client_error:
        # HTTPException.detail may be a structured dict (e.g. the 409
        # x_reauth_required body). Coerce to a string — PublishTaskStatus.error
        # is a str and a stored dict would 500 the status endpoint, hanging
        # the FE poller on "Publishing..." forever.
        from app.services.x_connector import X_REAUTH_CODE
        detail = e.detail if isinstance(e, FastAPIHTTPException) else str(e)
        is_reauth = isinstance(detail, dict) and detail.get("code") == X_REAUTH_CODE
        error_msg = (
            (detail.get("message") or detail.get("detail") or detail.get("code") or str(detail))
            if isinstance(detail, dict) else str(detail)
        )
        error_msg = _with_partial_progress(error_msg)
        client_code = failure_codes.client_failure_code(e)
        media_reason = (
            failure_codes.carried_media_reason(e)
            if client_code == failure_codes.CLIENT_ERROR else None
        )
        set_publish_result(task_id, {
            "status": "failed",
            "error": error_msg,
            "failure_code": client_code,
            "media_reason": media_reason,
            "published_part_count": published_count,
            "part_count": part_count,
            "platform": platform,
            # Route the OAuth 2.0 migration gate through the reconnect flow
            # (FE shows a reconnect prompt) rather than a generic failure.
            "is_auth_error": is_reauth,
        })
        clear_publish_task(user_id, task_id)
        record_publish_task_outcome(
            db, publish_task_id, "failed", error_msg, failure_code=client_code,
            media_reason=media_reason,
        )
        _emit_failure(auth=is_reauth, err_msg=error_msg, code=client_code)
        return {"status": "failed"}

    if will_retry:
        delay = RETRY_DELAYS[min(task.request.retries, len(RETRY_DELAYS) - 1)]
        # Transient retry — no terminal post_published event yet.
        raise _retry(task, countdown=delay, exc=e, continuation=continuation)

    error_msg = _with_partial_progress(str(e))
    exhausted = _exhausted_code(
        db, e, connection_id=connection_id, live_parts=published_count,
    )
    set_publish_result(task_id, {
        "status": "failed",
        "error": error_msg,
        "failure_code": exhausted,
        "published_part_count": published_count,
        "part_count": part_count,
        "platform": platform,
        "is_auth_error": False,
    })
    clear_publish_task(user_id, task_id)
    record_publish_task_outcome(
        db, publish_task_id, "failed", error_msg,
        failure_code=exhausted,
    )
    _emit_failure(auth=False, err_msg=error_msg, code=exhausted)
    return {"status": "failed"}
