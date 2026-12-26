"""``publish_scheduled_post`` — the scheduled delivery path.

One ScheduledPost row → one platform. The entry guard runs under a row lock
(status, cancel, credits), the publish loop is resumable per part, and everything
after the post is live is bookkeeping that must never be reported as a publish
failure. Terminal failure handling lives in ``failures.py``; part resolution in
``parts.py``.
"""

import time
from datetime import datetime, timezone

from celery import shared_task

from app.database import SessionLocal
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.services.llm.litellm_clients import run_closing
from app.services.media import refresh_media_retention_after_publish
from app.services import publish_failure_codes as failure_codes
from app.services.cloud_accounts import on_cloud
from app.services.publish.delivery import publish_part
from app.services.post_status import reconcile_post_scheduled_status
from app.services.publish import notify
from app.services.publish.mcp_authorization import (
    DENIAL_PAUSED,
    denial_error,
    delivery_grant,
    grant_client_kind,
    mcp_delivery_denial,
    paused_skipped_error,
)

from app.services.post_plan import part_text as plan_part_text, plan_to_snapshot, reply_target

from . import chain, options, outcomes, reply_gate
from .constants import (
    PUBLISH_HARD_TIME_LIMIT,
    PUBLISH_SOFT_TIME_LIMIT,
    SCHEDULED_MAX_RETRIES,
    get_logger,
)
from .credits import charge_publish_credit, price_scheduled
from .failures import handle_scheduled_publish_failure
from .outcomes import notify_scheduled_failure
from .parts import resolve_scheduled_parts

logger = get_logger()


def skip_denied(db, sp, conn, denial: str) -> None:
    """End a delivery its AI app may not make any more as ``skipped``, its user told. Commits."""
    grant_id = delivery_grant(db, sp)
    client_kind = grant_client_kind(db, grant_id)
    paused = denial == DENIAL_PAUSED
    sp.status = "skipped"
    sp.last_error = paused_skipped_error(client_kind) if paused else denial_error(denial, client_kind)
    db.commit()
    logger.info("Skipped scheduled post %s: its AI-app grant is revoked or paused", sp.id)
    outcomes.capture_mcp_delivery_skipped(sp, denial)
    notify.notify_mcp_schedule_skipped(
        db,
        user_id=sp.user_id,
        post_id=sp.post_id,
        dedup_key=sp.id,
        grant_id=grant_id,
        handle=conn.platform_username,
        paused=paused,
        connection_id=sp.social_connection_id,
    )
    try:
        reconcile_post_scheduled_status(db, sp.post_id, lock=True)
    except Exception:
        logger.error("Reconcile failed after skipping scheduled post %s", sp.id, exc_info=True)


# acks_late=False (at-most-once): platform publish APIs (X, Threads, Bluesky)
# have no idempotency keys, so broker-redelivery on worker death is a real
# double-post risk. We accept the trade-off that a SIGKILLed worker drops the
# in-flight task — the scheduler's stuck-post recovery will pick the row back
# up after STUCK_THRESHOLD and re-dispatch (and now checks platform_post_id
# first so a previous-attempt success is honored instead of re-posted).
@shared_task(
    bind=True,
    name="app.tasks.publisher.publish_scheduled_post",
    max_retries=SCHEDULED_MAX_RETRIES,
    acks_late=False,
    reject_on_worker_lost=False,
    soft_time_limit=PUBLISH_SOFT_TIME_LIMIT,
    time_limit=PUBLISH_HARD_TIME_LIMIT,
)
def publish_scheduled_post(
    self, scheduled_post_id: str, generation: int | None = None, part_index: int | None = None,
) -> dict:
    """Publish a scheduled post to its target platform.

    ``generation`` / ``part_index``: set only by the continuation scanner for a
    row waiting between parts (``chain.py``)."""
    started_at = time.monotonic()
    db = SessionLocal()
    try:
        # The delivery lock, then the row lock, for the duration of the entry
        # guard so we observe a consistent view of status (and
        # cancel_requested_at, the part cursor) and never race with a
        # concurrent claim, cancel or continuation (``chain.lock_row``).
        sp = db.query(ScheduledPost).filter(ScheduledPost.id == scheduled_post_id).first()
        sp = chain.lock_row(db, sp) if sp else None
        if not sp:
            logger.error("ScheduledPost %s not found", scheduled_post_id)
            db.commit()
            return {"status": "error", "detail": "not found"}
        # Skip if cancelled (user cancelled during retry window) or not in publishing state
        if sp.status == "cancelled":
            logger.info("ScheduledPost %s was cancelled, skipping retry", scheduled_post_id)
            sp.next_retry_at = None
            db.commit()
            return {"status": "cancelled"}
        # Honour a cancel recorded while the row was waiting (retry window, or a
        # stuck row the scheduler re-dispatched). PATCH /scheduled-posts/{id}
        # can only stamp cancel_requested_at on a 'publishing' row and answers
        # 202 "may still go live"; up to 5 minutes can pass with no platform call
        # in flight, and the Celery retry used to publish the post anyway. With
        # nothing live yet the cancel is real, so apply it before any platform
        # call. A partially published thread cannot be un-published, so it keeps
        # the old best-effort behaviour (finish the chain, log the conflict).
        # A committed async transfer (``async_delivery``) may already be at the
        # network: it is carried to its end, never cancelled here; one not
        # committed yet (YouTube's, before its upload session) is abandoned. A started
        # one is past the credit gate below either way.
        from app.services.publish.async_delivery import transfer_committed, transfer_started

        transfer_accepted = transfer_started(sp)
        if (
            not transfer_committed(sp) and sp.cancel_requested_at is not None
            and (sp.published_part_count or 0) == 0
            and sp.status in ("publishing", "pending")
        ):
            logger.info(
                "ScheduledPost %s honouring cancel request from %s (nothing published)",
                scheduled_post_id,
                sp.cancel_requested_at,
            )
            sp.status = "cancelled"
            sp.next_retry_at = None
            sp.next_part_at = sp.continuation_claimed_at = None  # an abandoned transfer's wait
            db.commit()
            try:
                # A cancelled row keeps the post 'scheduled' by design; this only
                # archives it when a sibling row already published.
                reconcile_post_scheduled_status(db, sp.post_id, lock=True)
            except Exception:
                logger.error(
                    "Reconcile failed after honouring cancel for scheduled post %s",
                    scheduled_post_id,
                    exc_info=True,
                )
            return {"status": "cancelled"}
        if sp.status != "publishing":
            logger.warning("ScheduledPost %s has status %s, skipping", scheduled_post_id, sp.status)
            # Release the SELECT FOR UPDATE lock before the archive check
            # (which acquires its own row-lock on the parent Post).
            db.commit()
            # Recovery path: if the row is already 'published', the previous
            # task run may have died between the published-commit and the
            # auto-archive step. Re-run the archive check so the parent post
            # doesn't get stuck in an outdated non-archived state forever.
            if sp.status == "published":
                reconcile_post_scheduled_status(db, sp.post_id, lock=True)
            return {"status": "skipped", "detail": f"status is {sp.status}"}
        # A row waiting between parts is the continuation scanner's.
        verdict = chain.entry_verdict(db, sp, generation=generation, part_index=part_index)
        if verdict is not None:
            db.commit()
            return verdict
        run_generation = chain.run_generation(generation, sp)

        conn = db.query(SocialConnection).filter(SocialConnection.id == sp.social_connection_id).first()
        if not conn:
            sp.status = "failed"
            sp.failure_code = failure_codes.CONNECTION_MISSING
            sp.last_error = "Social connection not found"
            outcomes.commit_scheduled_outcome(db, sp, success=False)
            notify_scheduled_failure(
                db,
                sp,
                None,
                error=sp.last_error,
                duration_ms=int((time.monotonic() - started_at) * 1000),
            )
            return {"status": "error", "detail": "connection not found"}

        # An AI app's queued delivery is only delivered while that AI app still
        # has permission. Checked HERE, at delivery time, and not just
        # when the grant is revoked: revocation cancels the rows it can see, and
        # this covers everything it could not — a grant killed by a
        # token_version bump (logout-everywhere, password reset, ban), the
        # user's own "pause AI access" switch, and any row a cancellation
        # pass missed. Account access outranks money, so it is checked before
        # the credit balance below.
        # Not once the network has the post (its review or processing is being waited for): it
        # is out, and `skipped` would say it is not.
        denial = None if transfer_committed(sp) else mcp_delivery_denial(db, sp)
        # A key is no AI app: the row's sentence names it.
        grant_id = delivery_grant(db, sp) if denial else None
        client_kind = grant_client_kind(db, grant_id) if denial else None
        if denial and (sp.published_part_count or 0) > 0:
            # Parts are live: never `skipped` — the chain ends with them.
            # The code ``chain.next_part_stop`` gives the same stop: a partial delivery, said as one.
            chain.stop_chain(
                db, sp, cancelled=False, error=denial_error(denial, client_kind),
                failure_code=failure_codes.AI_APP_NOT_AUTHORIZED,
            )
            return {"status": "stopped", "detail": "ai app access revoked"}
        if denial:
            skip_denied(db, sp, conn, denial)
            return {"status": "skipped", "detail": "ai app access revoked"}

        if on_cloud(conn):
            # Publish now, on an account Postory Cloud holds: its time is now, and the link hands it over
            # (``services/cloud_link``). The scheduler never claims such a row.
            sp.status, sp.scheduled_at = "pending", datetime.now(timezone.utc)
            db.commit()
            from app.services.cloud_link.sync import kick

            kick(db, sp.user_id)
            return {"status": "handed_over"}

        # The floor between two replies on one account, enforced where the send
        # is — `reply_gate.py` says why the timestamp a batch stamped is not it.
        deferred = reply_gate.gate_scheduled(db, sp, conn)
        if deferred is not None:
            return deferred

        # Per-account settings for the scheduled connection, and the reply
        # target part 1 carries — `options.py` holds the branch both publisher
        # loops share. Falls back to the post's top-level values if no
        # per-connection entry exists (posts created before per-account
        # settings).
        from app.services.publish.mcp_authorization import require_mcp_delivery

        delivery_options = options.scheduled_options(sp, platform=conn.platform)
        sp_topic_tag = delivery_options.topic_tag
        sp_community_id = delivery_options.community_id
        sp_share_with_followers = delivery_options.share_with_followers
        sp_is_ghost = delivery_options.is_ghost

        # Release the row lock before the (potentially slow) network call.
        db.commit()

        from app.services.networks.registry import PROVIDERS, limited_use, supports
        from app.services.publish import async_delivery

        if conn.platform not in PROVIDERS:
            sp.status = "failed"
            sp.failure_code = failure_codes.UNSUPPORTED_PLATFORM
            sp.last_error = f"Unsupported platform: {conn.platform}"
            outcomes.commit_scheduled_outcome(db, sp, success=False)
            notify_scheduled_failure(
                db,
                sp,
                conn,
                error=sp.last_error,
                duration_ms=int((time.monotonic() - started_at) * 1000),
            )
            return {"status": "error", "detail": f"unsupported platform: {conn.platform}"}

        # Thread reply chain: publish each part in order, replying to the
        # previous part. Single posts are a chain of length 1. The loop is
        # resumable — published_part_count + platform_post_ids are committed
        # per part, so a retry continues from the first unpublished part and
        # never re-posts a committed one.
        parts, resumed_tail_from_current, start = resolve_scheduled_parts(
            db, sp, is_ghost=sp_is_ghost, scheduled_post_id=scheduled_post_id
        )
        result = None
        try:
            from app.services.post_delivery_validation import validate_effective_parts

            validate_effective_parts(
                sp.post,
                conn,
                [plan_part_text(part) for part in parts],
                # The specialized Threads preflight below raises the connector
                # error that also updates reply_permission and user-facing copy.
                require_publish_permissions=False,
            )
            if not price_scheduled(db, sp, conn, parts=parts, reply_to=delivery_options.reply_to,
                                   transfer_accepted=transfer_accepted, started_at=started_at):
                return {"status": "error", "detail": "insufficient credits"}

            # Persist the plan actually being delivered: the posted prefix plus
            # the current tail. That keeps the posted parts on record AND keeps
            # the scheduler's stuck-post recovery honest — it reads
            # len(resolved_parts) as the chain length to decide whether a stalled
            # row is already fully published.
            new_snapshot = plan_to_snapshot(parts)
            if sp.resolved_parts != new_snapshot:
                sp.resolved_parts = new_snapshot
                db.commit()
            if resumed_tail_from_current:
                logger.info(
                    "Scheduled post %s resuming at part %d from the current version",
                    scheduled_post_id, start + 1,
                )
            ids = list(sp.platform_post_ids or [])

            # Pre-flight: a Threads connection known to lack reply permission
            # can't publish a multi-part thread (parts 2+ post as replies, which
            # need threads_manage_replies). Fail fast BEFORE publishing part 1 so
            # we never orphan a half-published thread. Single-part posts and
            # unknown/NULL-flag connections fall through and publish normally.
            if (
                conn.platform == "threads"
                and len(parts) > 1
                and conn.reply_permission is False
            ):
                from app.services.connectors import ThreadsReplyPermissionError
                raise ThreadsReplyPermissionError()

            for i in range(start, len(parts)):
                stopped = chain.next_part_stop(db, sp, i)
                if stopped is not None:
                    return stopped
                require_mcp_delivery(db, sp)
                part_text, part_media_ids = parts[i]
                # A resumed chain continues from its OWN parts and never
                # re-targets; only part 1 answers the post's reply target, and
                # the first comment answers part 1 (`post_plan.reply_target`).
                reply_to = reply_target(parts[i], ids, delivery_options.reply_to)
                is_first = i == 0
                result = run_closing(publish_part(
                    db,
                    platform=conn.platform, user_id=sp.user_id, connection_id=sp.social_connection_id,
                    text=(
                        options.x_send_text(part_text, i, reply_to, delivery_options)
                        if conn.platform == "x" else part_text
                    ),
                    post_id=sp.post_id, media_ids=part_media_ids,
                    reply_to=reply_to, is_first=is_first,
                    topic_tag=sp_topic_tag, community_id=sp_community_id,
                    share_with_followers=sp_share_with_followers,
                    is_ghost=sp_is_ghost,
                    network_settings=(getattr(parts[i], "network_settings", None) or {}) if is_first else None,
                    delivery_row=async_delivery.row_settings(conn.platform, scheduled_delivery_id=sp.id),
                    alt_texts=getattr(parts[i], "alt_texts", None),
                    before_send=lambda: require_mcp_delivery(db, sp),
                    finish_prepare=db.commit,
                ))

                # Not yet at the network: parked on the cursor, nothing recorded.
                if async_delivery.is_async(conn.platform) and async_delivery.is_pending(result):
                    return async_delivery.wait_for_status(
                        db, sp, generation=run_generation, retry_in=async_delivery.retry_seconds(result),
                    )

                # Idempotency boundary: persist this part's id (part 1 also on
                # the legacy columns) and the wait cursor BEFORE the next part.
                # If the worker crashes mid-chain, the retry resumes from here.
                part_id = str(
                    result.get("thread_id") or result.get("tweet_id") or result.get("post_id") or ""
                )
                following = parts[i + 1] if i + 1 < len(parts) else None
                if not chain.record_part(
                    db, sp, index=i, part_id=part_id, part_url=result.get("permalink") or None,
                    generation=run_generation, next_part=following,
                ):
                    return {"status": "stale"}
                run_generation = 0
                ids.append(part_id)
                if getattr(following, "delay_seconds", None):
                    return {"status": "waiting", "next_part_at": sp.next_part_at.isoformat()}

            # All parts published. If the user requested cancel mid-publish, log
            # a warning — we cannot un-publish from the platform, so we still
            # mark as published but surface the conflict.
            if sp.cancel_requested_at is not None:
                logger.warning(
                    "ScheduledPost %s was published despite cancel request at %s — "
                    "mid-publish cancel is best-effort and cannot be guaranteed",
                    scheduled_post_id,
                    sp.cancel_requested_at,
                )

            # A completed async checkpoint survives either commit. Settle before
            # retiring the row so a crash cannot leave a completed transfer unpaid.
            if async_delivery.is_async(conn.platform):
                charge_publish_credit(db, sp.user_id, scheduled_post_id=sp.id)
            sp.status = "published"
            sp.published_at = datetime.now(timezone.utc)
            sp.next_retry_at = None
            # A retry that went out (a lost answer retried) keeps no failure of the try before.
            sp.last_error = None
            sp.failure_code = None
            refresh_media_retention_after_publish(db, sp.post_id, sp.published_at)
            outcomes.commit_scheduled_outcome(db, sp, success=True)
            logger.info("Successfully published scheduled post %s", scheduled_post_id)

            # The delivery happened, so this is where it gets paid for. Keyed to
            # the row, so a Celery retry or a stuck-post re-dispatch that lands
            # here twice charges once. Never raises — a live post must not be
            # reported as failed because a ledger write went wrong.
            if not async_delivery.is_async(conn.platform):
                charge_publish_credit(db, sp.user_id, scheduled_post_id=sp.id)

            # The AI-app notification, the twin of the direct path's.
            # Keyed to the row so a retry or a stuck-post re-dispatch that
            # reaches here twice notifies once; never raises, same contract as
            # the credit charge above.
            if sp.mcp_grant_id is not None:
                notify.notify_mcp_publish(
                    db,
                    user_id=sp.user_id,
                    post_id=sp.post_id,
                    dedup_key=sp.id,
                    grant_id=sp.mcp_grant_id,
                    handle=conn.platform_username,
                    permalink=sp.platform_post_url,
                    connection_id=sp.social_connection_id,
                    resolved_parts=sp.resolved_parts,
                )

            # The archive write-back: an X post Postory published is
            # the user's own post, so it lands in `x_imported_*` now rather than
            # whenever the next import reaches it. Insert-only, X-only, and it
            # never raises — same contract as the credit charge above, and for
            # the same reason: the post is already live.
            if supports(conn.platform, "archive"):
                try:
                    from app.services.x_data import writeback

                    writeback.record_published_post(
                        db,
                        conn,
                        post_id=sp.post_id,
                        parts=parts,
                        tweet_ids=list(sp.platform_post_ids or []),
                        permalink=sp.platform_post_url,
                        published_at=sp.published_at,
                    )
                except Exception:
                    logger.error(
                        "Archive write-back failed for scheduled post %s "
                        "(post is already live; not a publish failure)",
                        scheduled_post_id,
                        exc_info=True,
                    )

            # The post is live and its 'published' status is committed above. Every bookkeeping
            # step past this point (reconcile, analytics) must be isolated from this handler's
            # `except`: if any of them raised it would be reported as a publish failure and the
            # Celery retry would double-post an already-live post. Swallow and log instead.
            try:
                reconcile_post_scheduled_status(db, sp.post_id, lock=True)

                outcomes.capture_post_published(
                    user_id=sp.user_id,
                    post_id=sp.post_id,
                    platform=conn.platform,
                    source="scheduled",
                    duration_ms=int((time.monotonic() - started_at) * 1000),
                    success=True,
                    retry_count=sp.retry_count,
                    permalink=sp.platform_post_url,
                    scheduled_post_id=sp.id,
                    char_count=sum(len(text) for text, _ in parts),
                    delivery=sp,
                    media_count=outcomes.parts_media_count(parts),
                )
            except Exception:
                logger.error(
                    "Post-publish bookkeeping failed for scheduled post %s "
                    "(post is already live; not retrying)",
                    scheduled_post_id,
                    exc_info=True,
                )

            return {"status": "published", **({} if limited_use(conn.platform) else {"result": result})}

        except Exception as e:
            if chain.row_gone(db, ScheduledPost, scheduled_post_id, cause=e):
                return {"status": "stale"}  # a Disconnect deleted it: nothing to record or retry
            outcome = handle_scheduled_publish_failure(
                self, db, sp, conn, e, scheduled_post_id=scheduled_post_id, started_at=started_at,
                continuation=generation is not None,
            )
            chain.clear_cursor_if_terminal(db, sp)
            return outcome
    finally:
        db.close()
