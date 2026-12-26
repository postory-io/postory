"""``continue_part_chains`` — the scanner that sends a waiting chain's next part.

Beat runs it every 30 s (``continue-part-chains``). It is the only thing that
leads a row with a part cursor (``chain.py`` holds the rules): for each row,
on both delivery tables, whose cursor is due and whose continuation lease is
absent or expired, it takes the delivery lock, re-reads the row and

* ends the chain if a cancel was recorded meanwhile (``chain.stop_chain``);
* fails it like any delivery after ``MAX_CONTINUATION_ATTEMPTS`` claims of the
  same part, the delivered prefix kept (``chain.fail_chain``);
* otherwise, in one commit, restarts the lease and bumps the generation, then
  dispatches the path's own publish task with that generation and part.

A dispatch lost after that commit (a broker hiccup, a worker that died before
or after picking it up) is claimed again once the lease expires, and resumes
from ``published_part_count`` on the same snapshot.

It also adopts a Publish-now row whose first run died after starting an async
transfer (``services/publish/async_delivery``) and before parking it: the cursor
is set due, so the claim above resumes it — the twin of the scheduler's stuck
recovery, which keeps such a scheduled row mid-delivery (the reaper would fail
it with the transfer live at the network).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from celery import shared_task
from sqlalchemy import exists, or_

from app.config import settings
from app.database import SessionLocal
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services.publish import added_comment
from app.services.task_heartbeat import record_heartbeat

from . import chain
from .constants import get_logger

logger = get_logger()

#: The registered Celery name; the email send-health band reads its
#: ``task_heartbeats`` row (this scan can send a publish-failure letter).
TASK_NAME = "app.tasks.publisher.continue_part_chains"

#: Rows claimed per table per tick; the rest wait 30 s for the next one.
BATCH = 200

FAILED_AFTER_ATTEMPTS = (
    "The thread stopped: its next part could not be sent after "
    f"{chain.MAX_CONTINUATION_ATTEMPTS} attempts."
)


def _due_ids(db, model, now: datetime) -> list:
    """Due cursors with no live lease, skipping paused plans and banned owners
    (held, like the scheduler holds their due rows, and resumed after)."""
    lease_cutoff = now - timedelta(seconds=chain.LEASE_SECONDS)
    return [
        row_id
        for (row_id,) in db.query(model.id)
        .filter(
            # A delivered row with a cursor: a comment added to a live post (``added_comment``).
            model.status.in_(("publishing", added_comment.delivered_status(model))),
            model.next_part_at.isnot(None),
            model.next_part_at <= now,
            or_(model.continuation_claimed_at.is_(None), model.continuation_claimed_at < lease_cutoff),
            ~exists().where(
                SocialConnection.id == model.social_connection_id,
                SocialConnection.is_plan_paused.is_(True),
            ),
            ~exists().where(User.id == model.user_id, User.status.in_(("banned", "suspended"))),
        )
        .order_by(model.next_part_at)
        .limit(BATCH)
        .all()
    ]


def _orphaned_transfer_ids(db, now: datetime) -> list:
    """Publish-now rows with a started async transfer, nothing sent, no cursor
    and no run alive (its attempt older than a lease: the hard limit killed it)."""
    from sqlalchemy.dialects.postgresql import array

    from app.services.networks.registry import PROVIDERS
    from app.services.publish.async_delivery import state_key

    keys = [state_key(platform) for platform, provider in PROVIDERS.items() if provider.async_delivery]
    if not keys:
        return []
    return [
        row_id
        for (row_id,) in db.query(PublishTask.id)
        .filter(
            PublishTask.status == "publishing",
            PublishTask.next_part_at.is_(None),
            PublishTask.published_part_count == 0,
            PublishTask.attempt_started_at < now - timedelta(seconds=chain.LEASE_SECONDS),
            PublishTask.confirmed_settings.has_any(array(keys)),
        )
        .limit(BATCH)
        .all()
    ]


def adopt_orphaned_transfer(db, row_id) -> bool:
    """Set an orphaned transfer's cursor due, under the delivery lock (the
    reaper re-reads ``next_part_at`` under the same lock and leaves it)."""
    from app.services.publish.async_delivery import transfer_started

    row = db.get(PublishTask, row_id)
    row = chain.lock_row(db, row) if row is not None else None
    now = datetime.now(timezone.utc)
    started = chain._aware(getattr(row, "attempt_started_at", None))
    if (
        row is None or row.status != "publishing" or row.next_part_at is not None
        or (row.published_part_count or 0) != 0 or not transfer_started(row)
        or started is None or started >= now - timedelta(seconds=chain.LEASE_SECONDS)
    ):
        db.commit()
        return False
    logger.warning("Publish task %s: its run died mid-transfer; resuming it", row.id)
    row.next_part_at = now
    row.continuation_claimed_at = None
    row.continuation_attempts = 0
    row.updated_at = now
    db.commit()
    return True


def _dispatch(row, generation: int, part_index: int) -> None:
    if isinstance(row, ScheduledPost):
        from .scheduled import publish_scheduled_post

        publish_scheduled_post.apply_async(
            args=[str(row.id)], kwargs={"generation": generation, "part_index": part_index}
        )
        return
    from .direct import publish_post_task

    snapshot = list(row.resolved_parts or [])
    publish_post_task.apply_async(kwargs={
        "user_id": str(row.user_id),
        "post_id": str(row.post_id),
        "platform": row.platform,
        "connection_id": str(row.social_connection_id),
        # Part 1's copy, as the dispatch sent it; the snapshot is what goes out.
        "text": snapshot[0]["text"] if snapshot else "",
        "publish_task_id": str(row.id),
        "generation": generation,
        "part_index": part_index,
    })


def claim_one(db, model, row_id) -> str | None:
    """Claim one waiting row and dispatch it. Returns what was done, or None."""
    row = db.get(model, row_id)
    if row is None:
        return None
    row = chain.lock_row(db, row)
    now = datetime.now(timezone.utc)
    if (
        row is None
        or not chain.is_waiting(row)
        or chain._aware(row.next_part_at) > now
        or chain.lease_live(row, now)
    ):
        db.commit()
        return None
    if row.cancel_requested_at is not None and (row.published_part_count or 0) > 0:
        chain.stop_chain(db, row, cancelled=True)
        return "stopped"
    claims = chain.claims(row)  # a generation a worker took is negative
    if claims >= chain.MAX_CONTINUATION_ATTEMPTS:
        logger.warning("Chain %s %s failed after %d claims", model.__tablename__, row.id, claims)
        chain.fail_chain(db, row, error=FAILED_AFTER_ATTEMPTS)
        return "failed"
    row.status = "publishing"  # an added comment's row read delivered till its turn
    row.continuation_attempts = claims + 1
    row.continuation_claimed_at = now
    row.updated_at = now
    if model is PublishTask:
        row.attempt_started_at = now
    generation, part_index = row.continuation_attempts, int(row.published_part_count or 0)
    db.commit()
    try:
        _dispatch(row, generation, part_index)
    except Exception:
        # The lease is committed: once it expires the row is claimed again.
        logger.error("Could not dispatch continuation of %s %s", model.__tablename__, row_id, exc_info=True)
        return None
    return "dispatched"


@shared_task(name=TASK_NAME, ignore_result=True)
def continue_part_chains() -> dict:
    """One scan of both delivery tables. See the module docstring.

    Every pass writes the ``TASK_NAME`` heartbeat — a disabled publisher too
    (ok: the beat fired, there is nothing to send). A scan that raises records
    ok=False with the error and still raises.
    """
    if not settings.publisher_enabled:
        record_heartbeat(TASK_NAME, ok=True)
        return {"dispatched": 0, "skipped": "publisher_disabled"}
    heartbeat_error: str | None = None
    try:
        counts = {"dispatched": 0, "stopped": 0, "failed": 0}
        db = SessionLocal()
        try:
            for row_id in _orphaned_transfer_ids(db, datetime.now(timezone.utc)):
                try:
                    adopt_orphaned_transfer(db, row_id)
                except Exception:
                    db.rollback()
                    logger.error("Could not adopt the orphaned transfer of publish task %s", row_id, exc_info=True)
            now = datetime.now(timezone.utc)  # after adoption: an adopted cursor is due this tick
            for model in (ScheduledPost, PublishTask):
                for row_id in _due_ids(db, model, now):
                    try:
                        done = claim_one(db, model, row_id)
                    except Exception:
                        db.rollback()
                        logger.error("Continuation of %s %s failed", model.__tablename__, row_id, exc_info=True)
                        continue
                    if done:
                        counts[done] += 1
            return counts
        finally:
            db.close()
    except Exception as exc:
        heartbeat_error = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        record_heartbeat(TASK_NAME, ok=heartbeat_error is None, error=heartbeat_error)


__all__ = ["TASK_NAME", "adopt_orphaned_transfer", "claim_one", "continue_part_chains"]
