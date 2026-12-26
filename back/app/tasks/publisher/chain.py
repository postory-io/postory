"""Waiting between the parts of one delivery — the cursor, the lease, the stop.

A part with a delay is never slept for in a worker (the publish task's hard
limit is 150 s, a Celery ETA of hours is lost on a restart). The row waits on a
cursor instead, and both publish loops share these rules (

* **The cursor.** ``next_part_at`` is set, moved or cleared ONLY in the commit
  that records a sent part (:func:`record_part`): set when the next part has a
  delay, cleared otherwise. The status stays ``publishing`` — but a comment
  added to a post that already went out waits on the delivered row, which is
  ``publishing`` only while it is sent (``services/publish/added_comment``).
  A row with a cursor is led by the continuation scanner alone — stuck recovery
  (``tasks/scheduler.py``) and the reaper (``reaper.py``) skip it.
* **The lease and its generation.** The scanner (``continuation.py``) claims a
  due row whose lease (``continuation_claimed_at``) is absent or older than
  :data:`LEASE_SECONDS`, bumps ``continuation_attempts`` and dispatches with
  that number. The worker, under the delivery lock, takes the generation in
  one UPDATE conditioned on ``continuation_attempts = <its generation>`` and
  the part it was sent for, which restarts the lease AND turns the number to
  ``-<generation>`` (:func:`entry_verdict`). Queue ownership and execution
  ownership differ: ``g`` is "dispatched", ``-g`` "taken by a worker". The
  UPDATE changes a column its own condition reads, so of several runs of one
  dispatch exactly one takes it; the others — and a stale task — send
  nothing. The scanner counts claims by the magnitude (:func:`claims`), and
  progress writes are conditioned on ``-g`` (:func:`run_generation`).
* **Before every next part** the stop conditions are read fresh
  (:func:`next_part_stop`): a cancel, or an AI-app grant that may no longer
  deliver. Either ends the chain with what went out (:func:`stop_chain`):
  a ``ScheduledPost`` becomes ``published``, a ``PublishTask`` ``success``
  through ``record_publish_task_outcome`` (charged, batch settled), the cursor
  cleared and ``resolved_parts`` cut to the delivered prefix.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import update

from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost

from .constants import PUBLISH_HARD_TIME_LIMIT, get_logger

logger = get_logger()

#: A continuation lease outlives the task that holds it: the hard time limit
#: has killed any execution by then. Only after it may a replacement go out.
LEASE_SECONDS = PUBLISH_HARD_TIME_LIMIT + 30
#: Claims of one waiting part before the chain fails like any delivery would.
MAX_CONTINUATION_ATTEMPTS = 3


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: Optional[datetime]) -> Optional[datetime]:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def is_waiting(row) -> bool:
    """The row waits for its next part (whether or not it is due yet)."""
    from app.services.publish import added_comment

    if getattr(row, "next_part_at", None) is None:
        return False
    return getattr(row, "status", None) == "publishing" or added_comment.is_open(row)


def lease_live(row, now: Optional[datetime] = None) -> bool:
    """A continuation may be in flight: claimed less than a lease ago."""
    claimed = _aware(getattr(row, "continuation_claimed_at", None))
    return claimed is not None and claimed > (now or _now()) - timedelta(seconds=LEASE_SECONDS)


def lock_row(db, row):
    """The post row, the delivery lock, then the row re-read ``FOR UPDATE`` —
    the order every writer of a delivery row takes (``locks.lock_post_delivery``).
    The post first because a stop under this lock writes the post's media rows
    (retention) and rows keyed to it (webhook event, Auto-plug run), and a
    publish of the same post holds them while it waits for the delivery lock."""
    from app.services.publish.locks import lock_post_delivery

    lock_post_delivery(db, row.user_id, row.post_id, row.social_connection_id, require_post=False)
    return (
        db.query(type(row))
        .populate_existing()
        .filter(type(row).id == row.id)
        .with_for_update()
        .first()
    )


# --------------------------------------------------------------------------- #
# The worker's side
# --------------------------------------------------------------------------- #
def entry_verdict(db, row, *, generation: Optional[int], part_index: Optional[int]):
    """Under the delivery lock, at a publish task's entry: ``None`` to send,
    else the task's result.

    * A row with a cursor is the scanner's: a task without a generation (a
      duplicate dispatch) answers ``waiting``. A generation task takes the
      generation — only while the row is still at it (not yet taken), at its
      part and due — and is ``stale`` otherwise. A cancel found by the task
      that holds the generation ends the chain.
    * A generation task for a row with no cursor is ``stale``: the chain moved.

    Taking it is one UPDATE that sets ``continuation_attempts`` to
    ``-generation`` under the condition ``= generation``: the first of several
    concurrent runs of one dispatch wins, every later one finds ``-generation``
    and sends nothing. A stale run never stops the chain: the live worker or
    the scanner does.
    """
    if row.next_part_at is None:
        if generation is not None:
            return {"status": "stale"}
        return None
    if generation is None:
        return {"status": "waiting", "next_part_at": _aware(row.next_part_at).isoformat()}
    model = type(row)
    now = _now()
    if (
        row.continuation_attempts != generation
        or int(row.published_part_count or 0) != part_index
        or _aware(row.next_part_at) > now
    ):
        logger.info("Continuation of %s %s is stale (generation %s)", model.__tablename__, row.id, generation)
        return {"status": "stale"}
    if row.cancel_requested_at is not None and (row.published_part_count or 0) > 0:
        stop_chain(db, row, cancelled=True)
        return {"status": "cancelled"}
    values = {"continuation_attempts": -generation, "continuation_claimed_at": now, "updated_at": now}
    if model is PublishTask:
        values["attempt_started_at"] = now
    hit = db.execute(
        update(model)
        .where(
            model.id == row.id,
            model.status == "publishing",
            model.next_part_at.isnot(None),
            model.next_part_at <= now,
            model.continuation_attempts == generation,
            model.published_part_count == part_index,
        )
        .values(**values)
        .execution_options(synchronize_session=False)
    ).rowcount
    if not hit:
        logger.info("Continuation of %s %s is stale (generation %s)", model.__tablename__, row.id, generation)
        return {"status": "stale"}
    return None


def run_generation(generation: Optional[int], row) -> int:
    """The generation a run's progress writes (:func:`record_part`) are
    conditioned on: ``-generation`` for a continuation that took its row at
    entry, else what the row holds (``0`` outside a wait)."""
    if generation is not None:
        return -generation
    return int(getattr(row, "continuation_attempts", 0) or 0)


def claims(row) -> int:
    """How many times the scanner has claimed the waiting part: the
    generation's magnitude, whether dispatched (``g``) or taken (``-g``)."""
    return abs(int(row.continuation_attempts or 0))


def next_part_stop(db, row, index: int):
    """Before part ``index`` (> 0) goes out: ``None`` to send, else the result
    after the chain was stopped (a cancel, or an AI-app grant that may no
    longer deliver). Read fresh, under the lock — another session writes them."""
    if index <= 0 or (row.published_part_count or 0) <= 0:
        return None
    from app.services.publish.mcp_authorization import (
        delivery_grant, denial_error, grant_client_kind, mcp_delivery_denial,
    )

    db.expire(row)
    locked = lock_row(db, row)
    if locked is None or locked.status != "publishing":
        db.commit()
        return {"status": "skipped"}
    if locked.cancel_requested_at is not None:
        stop_chain(db, locked, cancelled=True)
        return {"status": "cancelled"}
    denial = mcp_delivery_denial(db, locked)
    if denial:
        from app.services import publish_failure_codes as failure_codes

        kind = grant_client_kind(db, delivery_grant(db, locked))
        # The code ``require_mcp_delivery`` gives the same refusal before part
        # one: what every public surface words the stop from.
        stop_chain(
            db, locked, cancelled=False, error=denial_error(denial, kind),
            failure_code=failure_codes.AI_APP_NOT_AUTHORIZED,
        )
        return {"status": "stopped", "detail": "ai app access revoked"}
    db.commit()
    return None


def record_part(db, row, *, index: int, part_id: str, part_url, generation: int, next_part) -> bool:
    """Record a sent part, in the one transaction that moves the cursor.

    ``next_part``'s delay sets ``next_part_at``; none clears it. The lease and
    the generation reset with every recorded part, and the write is
    conditioned on the part and the generation this task holds: False means
    the row is no longer this task's to advance — send nothing more.
    """
    from app.services.publish import added_comment

    model = type(row)
    now = _now()
    delay = getattr(next_part, "delay_seconds", None) if next_part is not None else None
    values = {
        "platform_post_ids": list(row.platform_post_ids or []) + ([part_id] if part_id else []),
        "published_part_count": index + 1,
        "next_part_at": now + timedelta(seconds=int(delay)) if delay else None,
        "continuation_claimed_at": None,
        "continuation_attempts": 0,
        "updated_at": now,
    }
    if delay and added_comment.is_open(row):
        values["status"] = added_comment.delivered_status(model)  # the next comment waits on a live post
    if index == 0:
        values["platform_post_id"] = part_id or None
        values["platform_post_url"] = part_url
    hit = db.execute(
        update(model)
        .where(
            model.id == row.id,
            model.status == "publishing",
            model.published_part_count == index,
            model.continuation_attempts == generation,
        )
        .values(**values)
        .execution_options(synchronize_session=False)
    ).rowcount
    db.commit()
    if not hit:
        logger.error(
            "Part %d of %s %s went out but the row moved on (generation %s); stopping",
            index + 1, model.__tablename__, row.id, generation,
        )
    return bool(hit)


# --------------------------------------------------------------------------- #
# Ending a chain early (cancel, a grant gone) — everyone's
# --------------------------------------------------------------------------- #
def stop_chain(
    db, row, *, cancelled: bool, error: Optional[str] = None, failure_code: Optional[str] = None,
) -> None:
    """End a partly published chain with what went out. The caller holds the
    lock (:func:`lock_row`) and nothing of this row is in flight.

    Terminal in its model's own terms, and settled like any delivery that
    went out: a ``ScheduledPost`` → ``published`` (charged, archived write-back,
    post reconciled); a ``PublishTask`` → ``success`` through
    ``record_publish_task_outcome`` (charged, batch closed, ``completed_at``).
    ``resolved_parts`` keeps only the delivered prefix, so neither the web tail
    nor recovery can resume the rest, and the duplicate guards and the
    delivered-accounts read see the live prefix.

    A stop with a ``failure_code`` (an AI-app grant that may no longer deliver)
    keeps it on the ``published``/``success`` row — the one terminal row that
    carries a code without failing — and alerts the user like any partial
    failure ("1 of 3 parts were published") instead of "an AI app published".
    The planned part count is read here, before the cut, for that alert.
    """
    from app.services.publish import added_comment, live_comment

    now = _now()
    count = int(row.published_part_count or 0)
    planned = len(list(row.resolved_parts or []))
    comment = added_comment.is_open(row)
    if comment:
        live_comment.take_off_post(db, row, list(row.resolved_parts or [])[count:])
    row.resolved_parts = list(row.resolved_parts or [])[:count]
    row.next_part_at = None
    row.continuation_claimed_at = None
    row.continuation_attempts = 0
    if cancelled and row.cancel_requested_at is None:
        row.cancel_requested_at = now
    if error:
        row.last_error = error
    if failure_code:
        row.failure_code = failure_code
    logger.info(
        "Stopped %s %s after %d part(s) (%s)",
        type(row).__tablename__, row.id, count, "cancel" if cancelled else "authority",
    )
    if isinstance(row, ScheduledPost):
        _stop_scheduled(db, row, now, failure_code=failure_code, planned=planned)
    else:
        db.commit()
        _stop_direct(db, row, failure_code=failure_code, planned=planned)
        if not comment and not row.batch_id:
            # A batch's end archives its post; a single one's here, as after its last part
            # (``direct.py``): the live prefix never stays under a "Draft".
            from app.services.publish.settlement import archive_post_if_settled

            archive_post_if_settled(db, row.post_id, row.user_id)


def _write_back(db, row, connection) -> None:
    """The archive rows of the delivered prefix. Never raises (post is live)."""
    from app.services.networks.registry import supports

    if connection is None or not supports(connection.platform, "archive"):
        return
    try:
        from app.services.post_plan import plan_from_snapshot
        from app.services.x_data import writeback

        writeback.record_published_post(
            db,
            connection,
            post_id=row.post_id,
            parts=plan_from_snapshot(row.resolved_parts),
            tweet_ids=list(row.platform_post_ids or []),
            permalink=row.platform_post_url,
            published_at=getattr(row, "published_at", None) or _now(),
        )
    except Exception:
        logger.error("Archive write-back failed for stopped chain %s", row.id, exc_info=True)


def _notify_stopped(db, row, conn, *, failure_code: str, planned: int, is_scheduled: bool) -> None:
    """The partial-failure alert of a chain stopped by ``failure_code``: the
    reason worded from the code, with how many of the planned parts went out.
    Never raises (``notify_publish_failure``)."""
    from app.services.publish_failure_alert import notify_publish_failure

    dedup_key = (
        f"scheduled_post:{row.id}" if is_scheduled
        else f"post:{row.post_id}:{row.social_connection_id}:{row.id}"
    )
    notify_publish_failure(
        db, user_id=row.user_id, post_id=row.post_id, connection=conn,
        platform=conn.platform if conn is not None else getattr(row, "platform", None),
        failure_code=failure_code, dedup_key=dedup_key, is_scheduled=is_scheduled,
        published_part_count=int(row.published_part_count or 0), part_count=planned, delivery=row,
    )


def _stop_scheduled(db, sp, now: datetime, *, failure_code: Optional[str] = None, planned: int = 0) -> None:
    from app.models.social_connection import SocialConnection
    from app.services.media import refresh_media_retention_after_publish
    from app.services.post_status import reconcile_post_scheduled_status
    from app.services.publish import notify

    from .credits import charge_publish_credit
    from .outcomes import commit_scheduled_outcome

    # A stop is a partial delivery: its reason (``stop_chain``'s error) or an
    # earlier try's failure stays on the row; only a whole delivery clears them.
    sp.status = "published"
    sp.next_retry_at = None
    if sp.published_at is None:
        sp.published_at = now
    refresh_media_retention_after_publish(db, sp.post_id, sp.published_at)
    # What went out, reported in the status's own commit.
    commit_scheduled_outcome(db, sp, success=True)
    charge_publish_credit(db, sp.user_id, scheduled_post_id=sp.id)
    conn = db.get(SocialConnection, sp.social_connection_id)
    if failure_code:
        _notify_stopped(db, sp, conn, failure_code=failure_code, planned=planned, is_scheduled=True)
    elif sp.mcp_grant_id is not None:
        notify.notify_mcp_publish(
            db, user_id=sp.user_id, post_id=sp.post_id, dedup_key=sp.id,
            grant_id=sp.mcp_grant_id, handle=conn.platform_username if conn else None,
            permalink=sp.platform_post_url, connection_id=sp.social_connection_id,
            resolved_parts=sp.resolved_parts,
        )
    _write_back(db, sp, conn)
    try:
        reconcile_post_scheduled_status(db, sp.post_id, lock=True)
    except Exception:
        logger.error("Reconcile failed after stopping scheduled post %s", sp.id, exc_info=True)


def _stop_direct(db, pt, *, failure_code: Optional[str] = None, planned: int = 0) -> None:
    from app.models.social_connection import SocialConnection

    from .settlement import record_publish_task_outcome

    record_publish_task_outcome(
        db, pt.id, "success", permalink=pt.platform_post_url, platform_post_id=pt.platform_post_id,
        partial=True, failure_code=failure_code,
    )
    conn = db.get(SocialConnection, pt.social_connection_id) if pt.social_connection_id else None
    if failure_code:
        _notify_stopped(db, pt, conn, failure_code=failure_code, planned=planned, is_scheduled=False)
    _write_back(db, pt, conn)


def fail_chain(db, row, *, error: str) -> None:
    """A waiting part that could not be sent in :data:`MAX_CONTINUATION_ATTEMPTS`
    claims: the path's ordinary terminal failure, the delivered prefix kept on
    the row (``failed`` with ``published_part_count > 0`` — what every
    duplicate guard reads as a live partial delivery). Caller holds the lock."""
    from app.services import publish_failure_codes as failure_codes

    row.next_part_at = None
    row.continuation_claimed_at = None
    row.continuation_attempts = 0
    if isinstance(row, ScheduledPost):
        from app.models.social_connection import SocialConnection

        from .outcomes import commit_scheduled_outcome, notify_scheduled_failure

        row.status = "failed"
        row.failure_code = failure_codes.RETRIES_EXHAUSTED
        row.last_error = error
        row.next_retry_at = None
        commit_scheduled_outcome(db, row, success=False)
        notify_scheduled_failure(
            db, row, db.get(SocialConnection, row.social_connection_id), error=error, duration_ms=0,
        )
        return
    db.commit()
    from app.models.social_connection import SocialConnection
    from app.services.publish_failure_alert import notify_publish_failure

    from .settlement import record_publish_task_outcome

    record_publish_task_outcome(db, row.id, "failed", error, failure_code=failure_codes.RETRIES_EXHAUSTED)
    conn = db.get(SocialConnection, row.social_connection_id) if row.social_connection_id else None
    notify_publish_failure(
        db, user_id=row.user_id, post_id=row.post_id, connection=conn, platform=row.platform,
        failure_code=failure_codes.RETRIES_EXHAUSTED, dedup_key=f"post:{row.post_id}:{row.social_connection_id}:{row.id}",
        is_scheduled=False, published_part_count=int(row.published_part_count or 0),
        part_count=len(list(row.resolved_parts or [])), delivery=row,
    )


def clear_cursor_if_terminal(db, row) -> None:
    """After a terminal failure: a failed row never keeps a cursor (a re-arm
    resumes it as an ordinary delivery, the delay not re-applied)."""
    try:
        db.refresh(row)
        if row.status != "publishing" and (row.next_part_at is not None or row.continuation_claimed_at is not None):
            row.next_part_at = None
            row.continuation_claimed_at = None
            row.continuation_attempts = 0
            db.commit()
    except Exception:
        db.rollback()
        logger.error("Could not clear the part cursor of %s", getattr(row, "id", None), exc_info=True)


def row_gone(db, model, row_id, *, cause: Exception) -> bool:
    """Whether a failed run's delivery row no longer exists (a Disconnect deletes its
    channel's rows, its post back to drafts): rolled back, nothing left to record
    a failure on. Read with no autoflush: the deleted row's pending change would
    fail the flush."""
    from sqlalchemy import select
    from sqlalchemy.exc import SQLAlchemyError

    query = select(model.id).where(model.id == row_id)
    with db.no_autoflush:
        try:
            gone = db.execute(query).first() is None
        except SQLAlchemyError:  # a failed transaction: read it afresh
            db.rollback()
            gone = db.execute(query).first() is None
    if gone:
        db.rollback()
        logger.info("%s %s was deleted mid-run (%s); stale", model.__name__, row_id, type(cause).__name__)
    return gone


__all__ = [
    "LEASE_SECONDS",
    "MAX_CONTINUATION_ATTEMPTS",
    "claims",
    "clear_cursor_if_terminal",
    "entry_verdict",
    "fail_chain",
    "is_waiting",
    "lease_live",
    "lock_row",
    "next_part_stop",
    "record_part",
    "row_gone",
    "run_generation",
    "stop_chain",
]
