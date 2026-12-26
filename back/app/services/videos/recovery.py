"""Read-side recovery of durable video jobs, without ever submitting a second paid job.

A worker restart can lose a countdown already received by Celery. Readers nudge its
poll at most once per 30 seconds, shared across processes in Redis. Overdue running
jobs are checked here even if the worker or queue is down (where the row's model makes it: the bridge for a
subscription model, ``pipeline.job_status``): a provider failure or a
still-pending/unreadable job ends without a charge (one whose clip already landed in the
library is settled instead: ``pipeline.settle_landed``); a completed job keeps its result
and gets another finalization poll. Fresh finalization claims are left alone.
"""

from __future__ import annotations

import logging
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, update

from app.models.video_generation import VIDEO_OPEN_STATUSES, VideoGeneration
from app.services.videos import generate, jobs
from app.services.videos.models import expected_seconds, known_model

logger = logging.getLogger(__name__)
RECOVER_EVERY_S = 30
#: A row no worker has claimed, from its creation.
PRE_SUBMIT_DEADLINE = timedelta(minutes=5)
#: A claimed row with no job yet, from its claim: past the submit task's hard limit (``tasks.videos``, 630 s: a clip
#: may be written anew first), so a read never closes one whose worker is still at it.
SUBMIT_DEADLINE = timedelta(seconds=690)
#: A subscription video's poll budget past its bridge deadline (the model's ``timeout_s``): the bridge ends a clip
#: there itself (failed), so a poll reads its end inside this margin.
SUBSCRIPTION_POLL_MARGIN = timedelta(seconds=60)


@contextmanager
def poll_lease(generation_id):
    """No concurrent polls, with a heartbeat renewed by healthy polls.

    A poll lease outlives the task's 270-second hard limit; its duplicate ends without
    scheduling a successor. Redis failures fall back to the durable DB fences.
    """
    from app.services.task_redis import get_redis

    key, token = f"video:poll:{generation_id}", str(uuid.uuid4())
    redis = None
    try:
        redis = get_redis()
        claimed = bool(redis.set(key, token, nx=True, ex=300))
    except Exception:
        logger.error("AI video: poll lease unavailable for %s", generation_id, exc_info=True)
        claimed = True  # the DB claim, result reservations and ledger still fence finalization
    try:
        if claimed and redis is not None:
            try:
                redis.set(f"video:recover:{generation_id}", "1", ex=RECOVER_EVERY_S)
            except Exception:
                logger.error("AI video: poll heartbeat unavailable for %s", generation_id, exc_info=True)
        yield claimed
    finally:
        if claimed and redis is not None:
            try:
                redis.eval("if redis.call('GET',KEYS[1]) == ARGV[1] then return redis.call('DEL',KEYS[1]) end",
                           1, key, token)
            except Exception:
                logger.error("AI video: poll lease not released for %s", generation_id, exc_info=True)


def poll_deadline(row: VideoGeneration) -> timedelta:
    """Four times the model/settings' fixed timing fit, with 5-minute/20-minute bounds; a slow model's
    own ``timeout_s`` (HappyWan: a long clip runs past 20 minutes and is billed all the same); a subscription model's
    bridge deadline plus :data:`SUBSCRIPTION_POLL_MARGIN`.

    The fit reads only the stored settings, never a rolling average or wall-clock age.
    Slow Seedance models retain room beyond their observed 190-second runs.
    """
    from app.services.videos.pipeline import POLL_DEADLINE

    # Reservation precedes download/storage and durably proves provider completion,
    # including a released finalization whose next status GET is unreadable.
    if row.stored_asset_id is not None:
        return POLL_DEADLINE
    model = known_model(row.model)
    if model is not None and model.subscription:
        return timedelta(seconds=model.timeout_s) + SUBSCRIPTION_POLL_MARGIN
    if model is not None and model.timeout_s:
        return timedelta(seconds=model.timeout_s)
    return timedelta(seconds=min(1200, max(300, 4 * expected_seconds(row.model, row.duration_s, row.resolution))))


def timeout_running(db, generation_id, values, *, code="timeout", status="running", unsubmitted=False) -> bool:
    """Close only the observed stage; a worker that claimed finalization wins the race. A row
    whose result already landed in the library is settled instead (``pipeline.settle_landed``,
    under the same conditions). True when it was closed as failed."""
    from app.services.videos import pipeline

    db.rollback()
    where = [VideoGeneration.id == generation_id, VideoGeneration.status == status]
    now = pipeline._now()
    if status == "finalizing":
        # A fresh worker may finish across the absolute line; an expired claim
        # cannot keep renewing that line after repeated worker deaths.
        where += [
            func.coalesce(VideoGeneration.submitted_at, VideoGeneration.created_at) <= now - pipeline.VIDEO_STALE_AFTER,
            or_(VideoGeneration.finalize_claimed_at.is_(None),
                VideoGeneration.finalize_claimed_at <= now - pipeline.TAKEOVER_AFTER),
        ]
    if code == "timeout" and not unsubmitted:
        # A finalizer can claim, reserve and release while the provider GET runs.
        # Re-read its durable completion fact in SQL, not the earlier ORM snapshot.
        where.append(or_(
            VideoGeneration.stored_asset_id.is_(None),
            func.coalesce(VideoGeneration.submitted_at, VideoGeneration.created_at) <= now - pipeline.POLL_DEADLINE,
        ))
    if unsubmitted:
        where.append(VideoGeneration.provider_job_id.is_(None))
    changed = db.execute(update(VideoGeneration).where(*where, ~pipeline.landed_clause())
                         .values(status="failed", error_code=code, finished_at=now)).rowcount
    db.commit()
    if changed:
        pipeline.capture_failed(values, code)
        pipeline.forget_job(db, generation_id)  # a subscription's bridge job: cancelled, its slot freed
        return True
    pipeline.settle_landed(db, generation_id, *where)
    return False


def enqueue_poll(generation_id, countdown: int) -> bool:
    """A broker failure leaves the durable job for the next read, never closes it."""
    try:
        jobs.enqueue_poll(generation_id, countdown)
    except Exception:
        logger.error("AI video: poll not queued for %s", generation_id, exc_info=True)
        return False
    try:
        from app.services.task_redis import get_redis

        get_redis().set(f"video:recover:{generation_id}", "1", ex=countdown + RECOVER_EVERY_S)
    except Exception:
        logger.error("AI video: queued poll heartbeat unavailable for %s", generation_id, exc_info=True)
    return True


def revive(db, row: VideoGeneration) -> bool:
    from app.services.task_redis import get_redis
    from app.services.videos import pipeline

    if row.status not in VIDEO_OPEN_STATUSES:
        return False
    now = datetime.now(timezone.utc)
    generation_id, stage, job_id = row.id, row.status, row.part_job_ids or row.provider_job_id
    submitted = row.submitted_at or row.created_at
    values = pipeline._values(row)
    if not job_id:
        due = (row.created_at + PRE_SUBMIT_DEADLINE if stage == "queued"
               else (row.started_at or row.created_at) + SUBMIT_DEADLINE)
        if due <= now:
            timeout_running(db, generation_id, values, status=stage, unsubmitted=True)
            db.refresh(row)
        return False  # an ambiguous submit is never repeated
    if stage == "finalizing":
        if row.finalize_claimed_at and row.finalize_claimed_at + pipeline.TAKEOVER_AFTER > now:
            return False
        if submitted + pipeline.VIDEO_STALE_AFTER <= now:
            timeout_running(db, generation_id, values, status="finalizing")
            db.refresh(row)
            return False
    elif submitted + timedelta(seconds=RECOVER_EVERY_S) > now:
        return False
    overdue = stage == "running" and submitted + poll_deadline(row) <= now
    db.rollback()  # hoisted plain values: no transaction across Redis, provider or queue
    key = f"video:recover:{generation_id}"
    redis = None
    try:
        redis = get_redis()
        if not redis.set(key, "1", nx=True, ex=RECOVER_EVERY_S):
            return False
    except Exception:
        logger.error("AI video: recovery throttle unavailable for %s", generation_id, exc_info=True)
        if not overdue:
            return False
    if overdue:
        try:
            job = pipeline.job_status(db, values["model"], values["user_id"], job_id)
        except generate.VideoFailure:
            job = None
        if job is None or job.status != generate.COMPLETED:
            timeout_running(db, generation_id, values, code=(job.failure if job else None) or "timeout")
            db.refresh(row)
            return False
    if not enqueue_poll(generation_id, 0):
        if redis is not None:
            try:
                redis.delete(key)
            except Exception:
                logger.error("AI video: recovery throttle not released for %s", generation_id, exc_info=True)
        return False
    return True
