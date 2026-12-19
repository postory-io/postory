import logging
import time
from datetime import datetime, timedelta, timezone

from celery import shared_task
from sqlalchemy import text
from sqlalchemy.orm import lazyload

from app.config import settings
from app.database import SessionLocal
from app.models.scheduled_post import ScheduledPost
from app.services.cloud_accounts import sent_by_cloud
from app.services.media import refresh_media_retention_after_publish
from app.services.plan_limits.scheduler_sql import _suspended_connection_exclusion
from app.services.task_redis import get_redis

logger = logging.getLogger(__name__)

# Posts stuck in "publishing" for longer than this are considered abandoned
STUCK_THRESHOLD = timedelta(minutes=10)

LOCK_KEY = "celery:lock:check_due_posts"
LOCK_TTL = 90  # seconds

# Track last "publisher disabled" warning to throttle to ~5 minutes.
_last_disabled_warning_at: float = 0.0

# Sentinel used when no subscriptions-launch grace is configured: a UTC-aware epoch
# so the `sp.created_at < :grandfather_before` exemption can never match.
_GRANDFATHER_DISABLED = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _grandfather_before_param() -> datetime:
    """Cutoff for the subscriptions-launch suspension grace, always UTC-aware.

    Returns the configured ``scheduled_posts_grandfather_before`` (coerced to UTC)
    or the disabled sentinel when unset. Used as a bound param so the claim query
    compares against the timezone-aware ``scheduled_posts.created_at`` column.
    """
    cutoff = settings.scheduled_posts_grandfather_before
    if cutoff is None:
        return _GRANDFATHER_DISABLED
    if cutoff.tzinfo is None:
        return cutoff.replace(tzinfo=timezone.utc)
    return cutoff.astimezone(timezone.utc)


@shared_task(name="app.tasks.scheduler.check_due_posts", ignore_result=True)
def check_due_posts() -> dict:
    """Check for scheduled posts that are due and dispatch publish tasks.
    Also recovers posts stuck in 'publishing' status (e.g. worker crashed).

    Wrapped in a Redis-based singleton lock so concurrent beat workers / overlapping
    runs don't double-claim due posts.
    """
    global _last_disabled_warning_at

    # Kill switch — log a warning at most once per ~5 minutes when disabled.
    if not settings.publisher_enabled:
        now_ts = time.time()
        if now_ts - _last_disabled_warning_at >= 300:
            logger.warning("publisher_enabled=False — skipping check_due_posts")
            _last_disabled_warning_at = now_ts
        return {"dispatched": 0, "skipped": "publisher_disabled"}

    # Acquire singleton lock; bail out if another run holds it.
    try:
        redis_client = get_redis()
    except Exception:
        logger.error("Failed to get redis client for check_due_posts lock", exc_info=True)
        return {"dispatched": 0, "error": True}

    lock = redis_client.lock(LOCK_KEY, timeout=LOCK_TTL, blocking_timeout=0)
    acquired = False
    try:
        acquired = lock.acquire(blocking=False)
    except Exception:
        logger.error("Error acquiring check_due_posts lock", exc_info=True)
        return {"dispatched": 0, "error": True}

    if not acquired:
        logger.info("check_due_posts lock held by another worker; skipping")
        return {"dispatched": 0, "skipped": "locked"}

    try:
        return _run_check_due_posts()
    finally:
        try:
            lock.release()
        except Exception:
            # Lock may have already expired; not fatal.
            logger.warning("Failed to release check_due_posts lock", exc_info=True)


def _run_check_due_posts() -> dict:
    """Inner body — assumes singleton lock is held by caller."""
    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)

        # 1. Recover stuck posts — in "publishing" with no pending retry and
        #    updated_at older than threshold (worker likely crashed).
        #
        # Two recovery paths based on platform_post_id:
        #   - platform_post_id IS NOT NULL: the previous attempt actually hit
        #     the social platform successfully but the worker died before
        #     flipping status to "published". Re-dispatching would double-post.
        #     Flip directly to "published" instead.
        #   - platform_post_id IS NULL: API call either never happened or
        #     failed. Safe to re-dispatch.
        stuck_cutoff = now - STUCK_THRESHOLD
        stuck_posts = db.query(ScheduledPost).filter(
            ScheduledPost.status == "publishing",
            ScheduledPost.updated_at < stuck_cutoff,
            # A row with a retry is stuck only once that retry is overdue by the
            # threshold too: a 15- or 30-minute retry starts with updated_at
            # already past the cutoff, and its attempt writes nothing at entry.
            (ScheduledPost.next_retry_at.is_(None)) | (ScheduledPost.next_retry_at < stuck_cutoff),
            # A chain waiting between parts is the continuation scanner's
            # (tasks/publisher/chain.py): its age is the wait, not a crash.
            ScheduledPost.next_part_at.is_(None),
            ~sent_by_cloud(ScheduledPost.social_connection_id),
        ).with_for_update(of=ScheduledPost, skip_locked=True).all()

        transfer_ids: list[str] = []
        recovered = 0
        cancelled_on_recovery = 0
        completed_from_recovery: list[str] = []
        unpaid_deliveries: list[tuple] = []
        cancelled_post_ids: list[str] = []
        from app.services.post_variants import effective_post_parts
        from app.services.webhooks import events as webhook_events

        from app.services.publish.async_delivery import transfer_started

        for sp in stuck_posts:
            if transfer_started(sp):
                # Keep the row mid-delivery. A pending transition would let another
                # cancellation delete its checkpoint before the status read.
                sp.updated_at = now
                transfer_ids.append(str(sp.id))
                recovered += 1
                continue
            # Chain length the publisher actually delivers: the frozen delivery
            # snapshot when one exists, else this account's effective version.
            # A per-account multipart version (parts_override) can be longer
            # than the canonical post, and counting segments would finalize a
            # truncated thread as "published".
            if sp.resolved_parts:
                total_parts = len(sp.resolved_parts)
            elif sp.post is not None:
                total_parts = len(
                    effective_post_parts(sp.post, sp.social_connection or sp.social_connection_id)
                )
            else:
                total_parts = 1
            fully_published = (
                sp.platform_post_id is not None
                and (sp.published_part_count or 0) >= total_parts
            )
            if fully_published:
                # Every part landed at the platform — finalize without
                # re-publishing. Archive check runs after commit (acquires its
                # own row-lock on the parent post).
                logger.warning(
                    "Stuck post %s fully published (%d/%d parts) — finalizing instead of retry",
                    sp.id, sp.published_part_count or 0, total_parts,
                )
                sp.status = "published"
                sp.next_retry_at = None
                if sp.published_at is None:
                    sp.published_at = now
                refresh_media_retention_after_publish(db, sp.post_id, sp.published_at)
                # The outcome the dead worker never reported, in this commit.
                webhook_events.post_outcome_for_scheduled(db, sp, success=True)
                from app.services.plugs.runs import start_for_delivery

                start_for_delivery(db, sp)
                completed_from_recovery.append(str(sp.post_id))
                unpaid_deliveries.append((sp.user_id, sp.id))
            elif (
                sp.cancel_requested_at is not None
                and (sp.published_part_count or 0) == 0
            ):
                # The user cancelled while the row sat in the retry window (the
                # route can only record the request on a 'publishing' row). The
                # worker died before honouring it, and re-dispatching would
                # publish a post they explicitly cancelled. Nothing is live, so
                # the cancel takes effect now.
                logger.info(
                    "Stuck post %s was cancelled before anything published — "
                    "cancelling instead of re-dispatching",
                    sp.id,
                )
                sp.status = "cancelled"
                sp.next_retry_at = None
                sp.last_error = "Cancelled before publishing."
                cancelled_on_recovery += 1
                # Same reconcile the publisher's cancel guard runs: a post whose
                # last active row just went away must not stay 'scheduled' (it
                # would be counted by the Scheduled badge and missing from
                # Archive until something else tripped the self-heal).
                cancelled_post_ids.append(str(sp.post_id))
            else:
                # Never published, or a thread that stalled mid-chain. Re-dispatch:
                # the publisher resumes from published_part_count (replying to the
                # last committed part id), so committed parts are not re-posted.
                logger.warning(
                    "Recovering stuck scheduled post %s (updated_at=%s, %d/%d parts published)",
                    sp.id, sp.updated_at, sp.published_part_count or 0, total_parts,
                )
                sp.status = "pending"
                sp.next_retry_at = None
                recovered += 1

        if recovered or completed_from_recovery or cancelled_on_recovery:
            db.commit()
            if recovered:
                logger.info("Recovered %d stuck posts (re-dispatch)", recovered)
            if cancelled_on_recovery:
                logger.info(
                    "Cancelled %d stuck posts on an honoured cancel request",
                    cancelled_on_recovery,
                )
            for post_id in cancelled_post_ids:
                try:
                    from app.services.post_status import (
                        reconcile_post_scheduled_status,
                    )
                    reconcile_post_scheduled_status(db, post_id, lock=True)
                except Exception:
                    logger.error(
                        "Reconcile failed after cancelling stuck post of post %s",
                        post_id, exc_info=True,
                    )
            if completed_from_recovery:
                logger.info(
                    "Finalized %d stuck posts that already published (no re-dispatch)",
                    len(completed_from_recovery),
                )
                # The dead worker never charged for what it sent; keyed to the row, so once.
                from app.tasks.publisher.credits import charge_publish_credit

                for user_id, delivery_id in unpaid_deliveries:
                    charge_publish_credit(db, user_id, scheduled_post_id=delivery_id)
                # Run parent-post archive checks now that the session's pending
                # writes are committed. Each call opens its own row-lock.
                for post_id in completed_from_recovery:
                    try:
                        from app.services.post_status import (
                            reconcile_post_scheduled_status,
                        )
                        reconcile_post_scheduled_status(db, post_id, lock=True)
                    except Exception:
                        logger.error(
                            "Archive check failed after stuck-post recovery for post %s",
                            post_id, exc_info=True,
                        )

        # 1b. Fail due rows whose target connection is already known dead, with
        #     ONE alert per account instead of N fire-and-fail cycles. Runs before
        #     the claim, so a dead connection's rows are never dispatched.
        from app.services.dead_connection_deliveries import fail_due_deliveries_on_dead_connections
        from app.services.paused_channel_deliveries import fail_posts_held_too_long

        dead_connection_failed = fail_due_deliveries_on_dead_connections(db, now)
        fail_posts_held_too_long(db, now)  # 1c. a day on a paused channel, not for ever

        # 2. Atomically claim due posts: flip status pending->publishing in a
        #    single SQL statement and return the claimed ids. This is racefree
        #    even if multiple beat workers fire at the same moment.
        #
        #    Skip posts whose connection has a paused plan: pausing must stop
        #    auto-publishing, not just silence the calendar UI. They stay 'pending'
        #    and get claimed on a later tick once the plan is resumed. The
        #    NOT EXISTS keeps the row lock on scheduled_posts only and is
        #    NULL-safe (a post with no connection is never matched as paused).
        result = db.execute(
            text(
                f"""
                UPDATE scheduled_posts
                SET status = 'publishing', updated_at = now(), attempted_at = now()
                WHERE id IN (
                    SELECT id FROM scheduled_posts sp
                    WHERE sp.status = 'pending'
                      AND sp.mode = 'auto'
                      AND sp.scheduled_at <= now()
                      AND NOT EXISTS (
                          SELECT 1 FROM social_connections sc
                          WHERE sc.id = sp.social_connection_id
                            -- or one Postory Cloud sends for (services/cloud_link)
                            AND (sc.is_plan_paused = true OR sc.auth_version = 'cloud')
                      )
                      -- Skip posts whose owning user is banned/suspended: a ban must
                      -- stop the background auto-publisher too, not just billing and
                      -- interactive access (a banned user otherwise keeps posting to
                      -- their socials on schedule). Stays 'pending' and auto-resumes
                      -- when the account returns to 'active'. NULL-safe — a post with
                      -- no connection is never matched.
                      AND NOT EXISTS (
                          SELECT 1 FROM social_connections sc_b
                          JOIN users u_b ON u_b.id = sc_b.user_id
                          WHERE sc_b.id = sp.social_connection_id
                            AND u_b.status IN ('banned', 'suspended')
                      )
                      {_suspended_connection_exclusion()}
                    FOR UPDATE SKIP LOCKED
                )
                RETURNING id
                """
            ),
            {
                "enforcement_enabled": bool(settings.plan_enforcement_enabled),
                "grandfather_before": _grandfather_before_param(),
            },
        )
        claimed_ids = [str(row[0]) for row in result.fetchall()]
        db.commit()

        if not claimed_ids and not transfer_ids:
            return {
                "dispatched": 0,
                "recovered": recovered,
                "cancelled_on_recovery": cancelled_on_recovery,
                "dead_connection_failed": dead_connection_failed,
            }

        # Defense-in-depth against double-publish: creation now de-dups by
        # (post, connection), but any pre-existing duplicate rows would both get
        # claimed here and fire twice. Collapse to one row per (post, connection):
        # dispatch the first, cancel the rest so they don't loop on later ticks.
        claimed_rows = (
            db.query(ScheduledPost)
            # De-dup reads columns only (post_id, social_connection_id, id); the
            # publish task loads what it needs in its own session. Suppress the
            # model's eager loaders so a tick doesn't drag in every post's media
            # and segments just to compare two ids.
            .options(
                lazyload(ScheduledPost.post),
                lazyload(ScheduledPost.social_connection),
            )
            .filter(ScheduledPost.id.in_(claimed_ids))
            .all()
        )
        seen_keys: set = set()
        dispatch_ids: list[str] = []
        duplicate_ids: list = []
        for sp in claimed_rows:
            key = (sp.post_id, sp.social_connection_id)
            if key in seen_keys:
                duplicate_ids.append(sp.id)
            else:
                seen_keys.add(key)
                dispatch_ids.append(str(sp.id))

        if duplicate_ids:
            duplicate_post_ids = set()
            for sp in claimed_rows:
                if sp.id in duplicate_ids:
                    sp.status = "cancelled"
                    sp.last_error = "Duplicate schedule (same post + account); skipped to avoid double-publish."
                    duplicate_post_ids.add(sp.post_id)
            db.commit()
            logger.warning(
                "Cancelled %d duplicate scheduled rows to avoid double-publish",
                len(duplicate_ids),
            )
            # Reconcile the parent post after the duplicate-cancel: a sibling
            # row may have already published (-> archive). Cancelled rows
            # otherwise keep the post 'scheduled' by design.
            from app.services.post_status import reconcile_post_scheduled_status
            for post_id in duplicate_post_ids:
                try:
                    reconcile_post_scheduled_status(db, post_id, lock=True)
                except Exception:
                    logger.error(
                        "Reconcile failed after duplicate-cancel for post %s",
                        post_id,
                        exc_info=True,
                    )

        # Dispatch Celery tasks for the claimed posts.
        from app.tasks.publisher import publish_scheduled_post

        dispatch_ids.extend(transfer_ids)
        for sp_id in dispatch_ids:
            publish_scheduled_post.delay(sp_id)
            logger.info("Dispatched publish task for scheduled post %s", sp_id)

        logger.info("Dispatched %d publish tasks", len(dispatch_ids))
        return {
            "dispatched": len(dispatch_ids),
            "recovered": recovered,
            "cancelled_on_recovery": cancelled_on_recovery,
            "dead_connection_failed": dead_connection_failed,
        }
    except Exception:
        logger.error("Error checking due posts", exc_info=True)
        db.rollback()
        return {"dispatched": 0, "error": True}
    finally:
        db.close()
