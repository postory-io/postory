"""``reap_stale_publish_tasks`` — the backstop that frees a burnt publish slot."""

from datetime import datetime, timedelta, timezone

from celery import shared_task

from app.database import SessionLocal
from app.services import publish_failure_codes as failure_codes

from .constants import get_logger
from .settlement import record_publish_task_outcome

logger = get_logger()

# Stuck PublishTask rows must not permanently consume a direct-publish slot.
#
# Must stay ABOVE one retry backoff plus one hard time limit — the longest gap
# between two ``attempt_started_at`` stamps of a live delivery. The invariant is
# pinned by tests/unit/tasks/test_publisher_constants.py; move either number and
# that test says so rather than a reaped in-flight publish saying it in production.
STUCK_PUBLISH_TASK_SECONDS = 600  # 10 min — well past the publish time limit.


@shared_task(name="app.tasks.publisher.reap_stale_publish_tasks")
def reap_stale_publish_tasks(max_age_seconds: int = STUCK_PUBLISH_TASK_SECONDS) -> dict:
    """Fail PublishTask rows whose CURRENT ATTEMPT stalled past ``max_age_seconds``.

    A direct-publish row is created 'pending' and counts against the per-cycle cap;
    only 'failed' releases the slot. If a worker dies (SIGKILL/OOM/deploy restart)
    mid-publish, or the task is never picked up, the row would strand 'pending'
    forever and permanently burn a slot. This backstop — mirroring the
    analyzer ``reap_stale_runs`` — flips long-stuck rows to 'failed' so the slot
    frees. The publish task is at-most-once, quick, and hard-time-limited, so a row
    whose attempt is older than ``max_age_seconds`` is certainly no longer publishing.

    **``attempt_started_at``, not ``created_at``**. A batch
    retry re-arms the existing row and deliberately keeps its ``created_at`` (it
    is the meter's timestamp), and Celery's own 60 s + 300 s backoffs can carry
    the third execution of one delivery 660 s past the first — so by
    ``created_at`` this task reaped rows that were mid-thread, and a 'failed' row
    with live ``platform_post_ids`` reads as "not published" to the duplicate
    guard and to ``_load_delivered_connection_ids``, inviting the double-post it
    exists to prevent. Every writer of a pending row stamps the attempt column
    and ``publish_post_task`` re-stamps it at the start of every execution.

    **Under the same advisory lock the writers take**, per row, so a re-arm and a
    reap cannot interleave — and the status is re-read inside the lock, because
    the row may have gone terminal between the query and the finalisation.

    **A row that actually delivered is finalised as 'success', not 'failed'**.
    A worker that died between the last part's commit and the
    bookkeeping leaves a row whose ``published_part_count`` equals its whole
    ``resolved_parts`` snapshot: the post IS live, and calling that 'failed'
    made a row with live ``platform_post_ids`` read as "not published" — the same
    double-post invitation. Those rows go through the shared recorder instead, so
    they get the same terminal bookkeeping a live delivery always gets (credit,
    media retention, batch finalisation, the AI-app notification), and the
    archive write-back the dead worker never ran is re-run from the row's own
    snapshot.
    """
    from app.models.publish_task import PublishTask
    from app.services.cloud_accounts import sent_by_cloud
    from app.services.publish.locks import lock_post_delivery

    cutoff = datetime.now(timezone.utc) - timedelta(seconds=max_age_seconds)
    db = SessionLocal()
    try:
        stale = (
            db.query(PublishTask)
            .filter(
                PublishTask.status.in_(("pending", "publishing")),
                PublishTask.attempt_started_at < cutoff,
                # A row waiting between parts is led by the continuation
                # scanner alone (``chain.py``); its age says nothing.
                PublishTask.next_part_at.is_(None),
                ~sent_by_cloud(PublishTask.social_connection_id),
            )
            .all()
        )
        reaped = 0
        finalised = 0
        for pt in stale:
            # Post row → delivery lock (``locks.lock_post_delivery``): a success
            # finalisation writes the post's media rows.
            lock_post_delivery(
                db, pt.user_id, pt.post_id, pt.social_connection_id, require_post=False
            )
            db.refresh(pt)
            if pt.status not in ("pending", "publishing") or pt.next_part_at is not None:
                # Claimed, re-armed or finished while we were queueing up. The
                # lock is what makes this re-read meaningful.
                db.commit()
                continue
            if _fully_published(pt):
                logger.warning(
                    "Reaped publish task %s as SUCCESS: all %d part(s) are live",
                    pt.id, pt.published_part_count,
                )
                # Commits (releasing the lock), charges the credit (keyed to the
                # row, so once), refreshes media retention, notifies an AI-app
                # publish and finalises the batch.
                record_publish_task_outcome(db, pt.id, "success")
                _write_back_archive(db, pt)
                finalised += 1
                continue
            pt.status = "failed"
            pt.failure_code = failure_codes.REAPED
            pt.last_error = "Reaped: stuck in non-terminal state (worker lost or never started)."
            pt.completed_at = datetime.now(timezone.utc)
            # The user's webhooks hear of it in the same commit.
            from app.services.webhooks import events as webhook_events

            webhook_events.post_outcome_for_task(db, pt)
            from app.services import x_post_quota

            x_post_quota.failed(db, *x_post_quota.source_of(pt), x_post_quota.accepted_parts(pt))
            db.commit()
            reaped += 1
        if reaped:
            logger.warning("Reaped %d stale publish task(s)", reaped)
        # ``finalised`` joined the return shape with attempt-aware reaping: a
        # delivered row is not "reaped" (its slot was legitimately spent) but it
        # IS work this beat did, and a beat that only ever reported zeros while
        # finalising live deliveries was indistinguishable from one doing
        # nothing.
        return {"reaped": reaped, "finalised": finalised}
    finally:
        db.close()


def _fully_published(pt) -> bool:
    """Every part of this delivery is live on-platform, per the row itself.

    Both halves are required: the snapshot says how long the chain is and
    ``published_part_count`` how far the loop got. A row with no snapshot
    (dispatched before the column existed, or never resolved) is not judged
    delivered — the reaper's job then is the one it always had.
    """
    snapshot = list(getattr(pt, "resolved_parts", None) or [])
    count = int(getattr(pt, "published_part_count", 0) or 0)
    return bool(snapshot) and count == len(snapshot)


def _write_back_archive(db, pt) -> None:
    """Re-run the archive write-back this row's dead worker never reached."""
    if pt.platform != "x":
        return
    try:
        from app.services.x_data import writeback

        writeback.record_from_task(db, pt)
    except Exception:
        logger.error(
            "Archive write-back failed for reaped publish task %s "
            "(the post is live; not a publish failure)",
            pt.id, exc_info=True,
        )
