"""Ending a delivery: cancel one, cancel a grant's, take a post out of the queue.

The seam with ``schedule.py`` is the direction of travel. That module creates
deliveries and answers what is queued; this one takes them back out, and the
three ways that happens share one rule — **a row that is history or mid-flight
is never deleted** (``rows_to_keep_clause``). Both web surfaces and the MCP
``cancel_scheduled`` tool end a schedule through exactly these functions.

Split out of ``schedule.py`` when it crossed the 500-line cap.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.models.user import User
from app.services import publish_failure_codes as failure_codes
from app.services.delivery_supersede import superseded_clause
from app.services.publish.schedule import ACTIVE_DELIVERY_STATUSES


def rows_to_keep_clause():
    """Rows an unschedule / Back-to-Draft must NOT delete.

    ``published`` is history and ``publishing`` is mid-flight (deleting it races
    the publisher). A ``failed`` row with ``published_part_count > 0`` is the only
    record of the thread parts that DID go live — dropping it orphans them on the
    platform and lets a later publish re-post part 1 — so it is kept too, and so
    is a ``failed`` row a later delivery to its account replaced: it is the
    record of that attempt, and the post went out there (``delivery_supersede``).
    """
    return or_(
        ScheduledPost.status.in_(["published", "publishing"]),
        ScheduledPost.published_part_count > 0,
        and_(ScheduledPost.status == "failed", superseded_clause()),
    )


def lock_for_cancel(db: Session, user: User, scheduled_post_id) -> Optional[ScheduledPost]:
    """Re-read one delivery row under a row lock, for the cancel decision.

    ``cancel_scheduled_post`` branches on ``sp.status``, and that status is only
    worth branching on if it is the committed one AND cannot change while the
    branch runs. The scheduler claims a due row with its own
    ``UPDATE … WHERE status = 'pending' … FOR UPDATE SKIP LOCKED``
    (``tasks/scheduler.py``) and takes no advisory lock, so nothing orders the
    two on its own: a row read as ``pending`` a moment earlier may already be
    ``publishing``, and cancelling THAT flips it to ``cancelled`` and — with
    ``return_to_draft`` — deletes a row a worker is mid-flight on, while telling
    the caller the post will not go out. It goes out anyway, with no record.

    ``FOR UPDATE`` is what orders them, because it is the lock the scheduler
    does take. Whoever reaches the row first wins: a row we hold is skipped by
    the claim for that tick and no longer matches ``status = 'pending'`` after
    our commit; if the claim got there first we block until it commits and then
    read ``publishing``, which is the branch that records the request and keeps
    the row.

    ``populate_existing`` because the row is normally already in the caller's
    identity map from its own lookup, and a plain query would hand the stale
    instance straight back unrefreshed. Returns None if the row is gone.
    """
    return (
        db.query(ScheduledPost)
        .populate_existing()
        .filter(
            ScheduledPost.id == scheduled_post_id,
            ScheduledPost.user_id == user.id,
        )
        .with_for_update()
        .first()
    )


def cancel_scheduled_post(
    db: Session,
    user: User,
    sp: ScheduledPost,
    *,
    return_to_draft: bool = False,
) -> dict:
    """Cancel one delivery. Returns ``{status, post_status}``.

    The ``publishing`` branch is the route's: a row sitting out a retry backoff
    with nothing live yet is really cancelled; a partially published thread
    cannot be un-published, so the request is recorded and the publisher logs
    the conflict if the post lands anyway (``status`` comes back
    ``cancel_requested``).

    ``return_to_draft`` runs the web's unschedule rules afterwards when no other
    active or published delivery remains, so a cancelled MCP schedule leaves an
    editable draft instead of a post stuck in ``scheduled`` that no draft tool
    can touch (``derive_scheduled_status`` keeps a post with cancelled rows
    there on purpose, which is right for the composer and wrong for an agent).

    **``sp`` must carry the row's committed status.** The branch below is only
    as good as the value it reads, and a row loaded before a lock was taken can
    be a claimed delivery wearing a stale ``pending``. ``lock_for_cancel`` above
    is how a caller gets one it can branch on.
    """
    from app.services.post_status import reconcile_post_scheduled_status
    from app.services.publish import added_comment
    from app.services.publish.settlement import is_waiting_for_retry

    post_id = sp.post_id
    if (sp.status == "publishing" or added_comment.is_open(sp)) and _stop_if_waiting(db, sp):
        # A thread waiting between parts (or a comment added to a live post) with
        # nothing in flight: the chain ends with what went out (the row is
        # ``published``, history kept).
        result_status = sp.status
        db.commit()
        return {"status": result_status, "post_status": _post_status(db, post_id)}
    if sp.status == "publishing":
        from app.services.publish.async_delivery import transfer_committed, transfer_started
        from app.tasks.publisher import chain

        accepted = transfer_committed(sp)
        # An uncommitted transfer parked between runs has nothing in flight.
        parked = transfer_started(sp) and chain.is_waiting(sp) and not chain.lease_live(sp)
        if not accepted and (is_waiting_for_retry(sp) or parked) and (sp.published_part_count or 0) == 0:
            sp.status = "cancelled"
            sp.next_retry_at = None
            sp.next_part_at = None
            sp.continuation_claimed_at = None
            sp.cancel_requested_at = datetime.now(timezone.utc)
            db.flush()
            reconcile_post_scheduled_status(db, post_id, commit=False)
        else:
            sp.cancel_requested_at = datetime.now(timezone.utc)
            db.commit()
            return {
                "status": "cancel_requested",
                "post_status": _post_status(db, post_id),
            }
    elif sp.status in ("pending", "reminded", "failed"):
        sp.status = "cancelled"
        sp.next_retry_at = None
        db.flush()
        reconcile_post_scheduled_status(db, post_id, commit=False)
    elif sp.status in ("cancelled", "skipped"):
        # Already terminal: allow the same safe recovery after disconnect or
        # a missed due time. Keep the recorded outcome if no recovery is asked.
        pass
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot cancel a scheduled post with status '{sp.status}'.",
        )

    result_status = sp.status
    if return_to_draft and not _has_active_or_published(db, post_id):
        post = db.query(Post).filter(
            Post.id == post_id, Post.user_id == user.id
        ).first()
        if post is not None:
            unschedule_post(db, user, post)
    db.commit()
    return {"status": result_status, "post_status": _post_status(db, post_id)}


def _stop_if_waiting(db: Session, row) -> bool:
    """End a chain that waits between parts with no continuation in flight.

    Under the delivery lock and the row lock (re-taken here; both are
    re-entrant within a transaction), so a continuation claim and this cannot
    interleave. A row whose continuation lease is live may be sending right now:
    that is left to the request (``cancel_requested_at``), which the worker
    reads before its next part and the scanner on its next claim.
    """
    from app.tasks.publisher import chain

    if not chain.is_waiting(row) or (row.published_part_count or 0) <= 0:
        return False
    locked = chain.lock_row(db, row)
    if locked is None or not chain.is_waiting(locked) or chain.lease_live(locked):
        return False
    chain.stop_chain(db, locked, cancelled=True)
    return True


def cancel_publish_task(db: Session, user: User, task_id) -> dict:
    """Stop a direct ("Publish now") thread mid-chain. Returns
    ``{"status": "success" | "cancel_requested" | "cancelled", "task_id"}``.

    Nothing already live is touched. A row waiting between parts with nothing
    in flight ends now as ``success`` with its delivered prefix (charged, batch
    closed — ``chain.stop_chain``); a row with a part in flight records the
    request, and no further part is sent. A committed async transfer
    (``async_delivery``) only records it, as on the scheduled path: the network
    holds something of it, so its delivery runs to its end; an uncommitted one
    (YouTube's before its upload session) parked between runs ends now
    (``cancelled``), one in flight at its run's next check. Refused
    (``ValueError``) for a row that is not mid-chain: nothing out yet, or
    already terminal.
    """
    from app.models.publish_task import PublishTask
    from app.services.publish.async_delivery import cancel_abandons, transfer_started
    from app.tasks.publisher import chain

    row = (
        db.query(PublishTask)
        .filter(PublishTask.id == task_id, PublishTask.user_id == user.id)
        .first()
    )
    if row is None:
        raise LookupError("publish task not found")
    locked = chain.lock_row(db, row)
    sent = (locked.published_part_count or 0) > 0 if locked is not None else False
    mid_chain = locked is not None and (locked.status == "publishing" or chain.is_waiting(locked))
    if not mid_chain or not (sent or transfer_started(locked)):
        db.commit()
        raise ValueError("not mid-chain")
    if sent and chain.is_waiting(locked) and not chain.lease_live(locked):
        chain.stop_chain(db, locked, cancelled=True)
        return {"status": "success", "task_id": str(locked.id)}
    if locked.cancel_requested_at is None:
        locked.cancel_requested_at = datetime.now(timezone.utc)
    if cancel_abandons(locked) and chain.is_waiting(locked) and not chain.lease_live(locked):
        # An uncommitted transfer parked between runs: abandoned now.
        from app.tasks.publisher.direct_settle import abandon_transfer

        abandon_transfer(db, locked)
        return {"status": "cancelled", "task_id": str(locked.id)}
    db.commit()
    return {"status": "cancel_requested", "task_id": str(locked.id)}


def grant_queued_schedules(user_id: UUID, grant_ids: list) -> tuple:
    """The scheduled rows a grant's cancellation unqueues: still ``pending`` or
    ``reminded``. One filter for ``cancel_grant_schedules`` and the count
    Settings shows before it (``mcp_cancel.queued_counts``), so the warning's
    number is what the cancel takes out."""
    return (
        ScheduledPost.user_id == user_id,
        ScheduledPost.mcp_grant_id.in_(grant_ids),
        ScheduledPost.status.in_(("pending", "reminded")),
    )


def cancel_grant_schedules(
    db: Session, user: User, grant_id: UUID, *, reason="user", commit=True,
) -> list:
    """Cancel every still-queued delivery one AI-app grant created.

    Called when the grant is revoked or loses its publish scope. Only
    ``pending``/``reminded`` rows are touched: a ``publishing`` row is already
    at the platform, and a delivered one is history. The post is deliberately
    NOT returned to draft here — the user disconnected an app, they did not ask
    for their posts to be unqueued and re-drafted.

    Returns the ids of the rows it cancelled, so the caller can tell the user
    about each once its transaction commits (``mcp_cancel.notify_cancelled``).
    """
    from sqlalchemy import update
    from app.services.publish.mcp_cancel import cancel_reason

    # An atomic conditional update cannot overwrite a concurrently claimed row.
    rows = db.execute(
        update(ScheduledPost).where(
            *grant_queued_schedules(user.id, [grant_id]),
        ).values(
            status="cancelled", next_retry_at=None,
            last_error=cancel_reason(db, grant_id, reason),
        ).returning(ScheduledPost.id, ScheduledPost.post_id)
    ).all()
    if rows:
        from app.services.post_status import reconcile_post_scheduled_status

        for post_id in dict.fromkeys(post_id for _, post_id in rows):
            reconcile_post_scheduled_status(db, post_id, commit=False)
        if commit:
            db.commit()
        else:
            db.flush()
    return [row_id for row_id, _ in rows]


def unschedule_post(db: Session, user: User, post: Post) -> Post:
    """Move a scheduled post back to draft (the web's rules).

    Drops the schedule rows that keep the post in the queue (pending/failed/
    cancelled/skipped) so it leaves cleanly. A 'publishing' row is left alone:
    it is mid-flight in the Celery publisher, and deleting it would race that
    task — the post stays 'scheduled' until the publisher reconciles it. An
    already-published row is also kept so a partially-published post does not
    lose its history; it archives the post instead.

    Does not commit: the caller's transaction owns the change (the route commits
    and re-hydrates; ``cancel_scheduled_post`` commits once for both steps).
    """
    keep = rows_to_keep_clause()
    # The dropped schedule time becomes the post's new timeline anchor: the user
    # last saw this post at its scheduled slot, so the draft card should stay
    # there — not jump back to a stale event_date set at creation.
    dropped_at = (
        db.query(func.min(ScheduledPost.scheduled_at))
        .filter(
            ScheduledPost.post_id == post.id,
            ScheduledPost.user_id == user.id,
            ~keep,
        )
        .scalar()
    )
    (
        db.query(ScheduledPost)
        .filter(
            ScheduledPost.post_id == post.id,
            ScheduledPost.user_id == user.id,
            ~keep,
        )
        .delete(synchronize_session=False)
    )
    # Derive the final status from what survived the delete: a mid-flight row
    # keeps the post 'scheduled' (the publisher reconciles it when done);
    # anything else that survived is delivery history (a published row, or a
    # failed row holding already-live thread parts) and archives the post;
    # otherwise it is clean and goes back to draft.
    remaining = {
        value
        for (value,) in db.query(ScheduledPost.status).filter(
            ScheduledPost.post_id == post.id
        )
    }
    if "publishing" in remaining:
        post.status = "scheduled"
    elif remaining:
        post.status = "archived"
    else:
        post.status = "draft"
        if dropped_at is not None:
            post.event_date = dropped_at
    post.updated_at = datetime.utcnow()
    return post


def _has_active_or_published(db: Session, post_id) -> bool:
    """Whether any delivery for this post is still live or already went out."""
    return (
        db.query(ScheduledPost.id)
        .filter(
            ScheduledPost.post_id == post_id,
            ScheduledPost.status.in_(
                ACTIVE_DELIVERY_STATUSES + ("failed", "published")
            ),
        )
        .first()
        is not None
    )


def _post_status(db: Session, post_id) -> Optional[str]:
    db.expire_all()
    return db.query(Post.status).filter(Post.id == post_id).scalar()


# --------------------------------------------------------------------------- #
# The account itself goes away
# --------------------------------------------------------------------------- #
#: ``publish_tasks.last_error`` for a direct delivery its account was
#: disconnected under. Shown to the user by the composer's poller and the
#: failures read, and to an agent by ``get_publish_status``.
DISCONNECTED_ERROR = "Account disconnected"


def fail_publish_tasks_for_disconnect(db: Session, user_id, connection_id) -> list:
    """Fail this account's queued or in-flight direct deliveries. No commit.

    Called by ``connectors.disconnect_connection`` inside its own transaction,
    BEFORE the connection row is deleted. ``publish_tasks.social_connection_id``
    is ``ON DELETE SET NULL`` (the row is the per-cycle meter), and a row whose
    account is NULL can never be claimed — ``publish_post_task``'s attempt claim
    matches on the connection — so it sat ``pending`` until the reaper failed it
    ten minutes later as "worker lost", and a batch waiting on it never settled.

    Under the delivery lock per row, re-read inside it, as the reaper does: a
    claim and this cannot interleave. A row whose every part is already live is
    left alone — it DID deliver, and the reaper finalises it as ``success``
    (``tasks/publisher/reaper._fully_published``); calling it failed would read
    as "not published" to the duplicate guard. A worker already mid-send that
    finishes records its own outcome over this one.

    Returns ``(batch_id, post_id, celery_task_id)`` per failed row for
    ``settle_disconnected_publish_tasks`` once the delete has committed.
    """
    from app.models.publish_task import PublishTask
    from app.services.publish.direct import ACTIVE_TASK_STATUSES
    from app.services.publish.locks import take_delivery_lock

    rows = (
        db.query(PublishTask)
        .filter(
            PublishTask.user_id == user_id,
            PublishTask.social_connection_id == connection_id,
            PublishTask.status.in_(ACTIVE_TASK_STATUSES),
        )
        .all()
    )
    now = datetime.now(timezone.utc)
    failed = []
    for row in rows:
        take_delivery_lock(db, row.user_id, row.post_id, row.social_connection_id)
        db.refresh(row)
        if row.status not in ACTIVE_TASK_STATUSES:
            continue
        snapshot = list(row.resolved_parts or [])
        if snapshot and int(row.published_part_count or 0) == len(snapshot):
            continue
        row.status = "failed"
        row.failure_code = failure_codes.CONNECTION_MISSING
        row.last_error = DISCONNECTED_ERROR
        row.completed_at = now
        failed.append((row.batch_id, row.post_id, row.celery_task_id))
    return failed


def settle_disconnected_publish_tasks(db: Session, user_id, failed: list) -> None:
    """After the delete commits: release the composer's slot, settle batches.

    A batch whose last live row was the one just failed would otherwise never
    reach ``_finalize_publish_batch`` — that runs when a worker records an
    outcome, and no worker will for this row — so a post delivered to the
    batch's other accounts stayed out of the archive. After the commit, so the
    account's own schedule rows (``ON DELETE CASCADE``) no longer hold the post
    in Scheduled. Best effort, like the rest of disconnect's bookkeeping.
    """
    import logging

    logger = logging.getLogger(__name__)
    if not failed:
        return
    try:
        from app.services.task_redis import clear_publish_task

        for _batch_id, _post_id, celery_task_id in failed:
            if celery_task_id:
                clear_publish_task(str(user_id), celery_task_id)
    except Exception:  # noqa: BLE001 — a cache, not a record
        logger.debug("disconnect: could not clear publish slots", exc_info=True)

    from app.services.publish.settlement import finalize_publish_batch

    for batch_id, post_id in {(b, p) for b, p, _ in failed if b is not None}:
        try:
            finalize_publish_batch(db, batch_id, post_id, user_id)
        except Exception:
            db.rollback()
            logger.error(
                "disconnect: failed to settle publish batch %s", batch_id,
                exc_info=True,
            )
