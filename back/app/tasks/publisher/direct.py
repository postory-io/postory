"""``publish_post_task`` — the direct ("Publish now") delivery path.

One PublishTask row → one platform, dispatched straight from the composer. It is
the twin of ``publish_scheduled_post``: same resumable per-part loop, same
isolation of post-publish bookkeeping, same terminal-failure policy (in
``failures.py``). What is different is the meter row and the Redis result the FE
poller reads, and that a batch's last row — not this task — settles the post.
"""

import time

from celery import shared_task
from fastapi import HTTPException

from app.database import SessionLocal
from app.models.post import Post
from app.services import publish_failure_codes as failure_codes
from app.services.llm.litellm_clients import run_closing
from app.services.publish.delivery import publish_part
from app.services.publish.settlement import archive_post_if_settled

from app.services.post_plan import reply_target

from . import chain, direct_settle, options, outcomes, reply_gate
from .constants import (
    PUBLISH_HARD_TIME_LIMIT,
    PUBLISH_SOFT_TIME_LIMIT,
    get_logger,
)
from .credits import refusal_code
from .direct_setup import claim_attempt, load_delivery_row
from .failures import handle_direct_publish_failure
from .parts import resolve_direct_parts
from .settlement import record_publish_task_outcome

logger = get_logger()


def _on_cloud(db, connection_id) -> bool:
    from app.models.social_connection import SocialConnection
    from app.services.cloud_accounts import on_cloud

    return on_cloud(db.query(SocialConnection.auth_version).filter(SocialConnection.id == connection_id).first())


@shared_task(
    bind=True,
    name="app.tasks.publisher.publish_post_task",
    max_retries=2,
    acks_late=False,
    reject_on_worker_lost=False,
    soft_time_limit=PUBLISH_SOFT_TIME_LIMIT,
    time_limit=PUBLISH_HARD_TIME_LIMIT,
)
def publish_post_task(self, user_id: str, post_id: str, platform: str,
                      connection_id: str, text: str, topic_tag: str | None = None,
                      community_id: str | None = None,
                      share_with_followers: bool = True,
                      is_ghost: bool = False,
                      parts: list[str] | None = None,
                      publish_task_id: str | None = None,
                      generation: int | None = None,
                      part_index: int | None = None) -> dict:
    """Publish a post to social media in the background.

    For multipart posts, ``parts`` carries the full ordered copy (part 1 first);
    each later part replies to the previous one. Every successful part is
    checkpointed so transient retries resume without duplicating earlier parts.

    ``publish_task_id`` references the ``PublishTask`` row created by the route;
    we flip it to success/failed on a terminal outcome so the per-cycle
    direct-publish meter is accurate ('failed' releases the slot).

    ``generation`` / ``part_index``: set only by the continuation scanner for a
    row waiting between parts (``chain.py``); such a task sends only while the
    row is still at that generation and part.
    """
    from app.services.task_redis import clear_publish_task, set_publish_result

    task_id = self.request.id
    started_at = time.monotonic()
    db = SessionLocal()

    def _set_publish_task_status(
        new_status: str,
        error: str | None = None,
        *,
        permalink: str | None = None,
        platform_post_id: str | None = None,
        failure_code: str | None = None,
    ) -> None:
        """This delivery's meter row, bound to the shared recorder in
        ``settlement.py`` (which also charges the credit and finalizes a batch)."""
        record_publish_task_outcome(
            db,
            publish_task_id,
            new_status,
            error,
            permalink=permalink,
            platform_post_id=platform_post_id,
            failure_code=failure_code,
        )

    try:
        # THE ATTEMPT CLAIM, before anything else and before any platform call:
        # a row the reaper already finalised (or a user cancelled) must not be
        # published on. See `direct_setup.claim_attempt`. A dispatch with no
        # meter row (`publish_task_id` is None — the legacy/session path) has
        # nothing to claim and nothing to be reaped, so it runs as it always did.
        verdict = claim_attempt(
            db,
            publish_task_id,
            user_id=user_id,
            post_id=post_id,
            connection_id=connection_id,
            generation=generation,
            part_index=part_index,
        ) if publish_task_id else None
        if verdict is not None:
            logger.info(
                "Publish task %s not sent by this execution (post %s): %s",
                publish_task_id, post_id, verdict.get("status"),
            )
            return verdict

        # Owner-bound post; MCP uses frozen options, web uses current settings.
        db_post = (
            db.query(Post)
            .filter(Post.id == post_id, Post.user_id == user_id)
            .first()
        )
        publish_task_row, task_batch_id, task_batch_size = load_delivery_row(
            db, publish_task_id
        )
        # A cancel that abandons an uncommitted async transfer ends it here.
        if (abandoned := direct_settle.abandon_if_cancelled(db, publish_task_row, task_id)) is not None:
            return abandoned
        # A saved post's delivery whose post is gone: nothing more is sent.
        # Dispatch and every delete share the post's row lock and a delete
        # refuses while this row is pending, so this is the
        # last line, not the guard. A session draft never had a post row, and a
        # row with no provenance predates the writers that stamp it.
        if (db_post is None and publish_task_row is not None
                and publish_task_row.created_via not in (None, "session")):
            return _post_gone(db, publish_task_row, task_id=task_id, user_id=user_id,
                              platform=platform, record=_set_publish_task_status)
        from app.services.publish.mcp_authorization import require_mcp_delivery

        try:
            require_mcp_delivery(db, publish_task_row)
        except HTTPException as exc:
            # This check must stay ABOVE the per-part try: options/text/parts
            # are resolved FROM the row it authorises. So its 403 escaped into
            # the outer safety net, which stored "403: AI app access
            # revoked/paused", tagged `publish_task_crash` and re-raised into
            # Celery. It is an ordinary refused delivery — the one handler
            # records the bare detail, keeps is_auth_error false, no retry.
            # Parts already live (a continuation, a retry) end the chain with
            # them, settled and charged, as the scheduled path does.
            live = int(getattr(publish_task_row, "published_part_count", 0) or 0)
            stopped = chain.next_part_stop(db, publish_task_row, live) if live else None
            if stopped is not None:
                return stopped
            return handle_direct_publish_failure(
                self,
                db,
                exc,
                task_id=task_id,
                user_id=user_id,
                post_id=post_id,
                platform=platform,
                connection_id=connection_id,
                publish_task_id=publish_task_id,
                has_checkpoint_row=publish_task_row is not None,
                text=text,
                published_count=0,
                part_count=0,
                media_count=outcomes.parts_media_count(getattr(publish_task_row, "resolved_parts", None)),
                started_at=started_at,
                batch_id=task_batch_id,
                batch_size=task_batch_size,
            )
        if publish_task_row is not None and _on_cloud(db, connection_id):
            # An account Postory Cloud holds: the link hands the row over and brings its outcome back.
            from app.services.cloud_link.sync import kick

            kick(db, user_id)
            return {"status": "handed_over"}
        # The floor between two replies on one account, enforced where the send
        # is — `reply_gate.py` says why the timestamp a batch stamped is not it.
        # Below the authority check on purpose: a revoked grant must refuse, not
        # wait. Above options/parts: nothing is resolved for a send that waits.
        deferred = reply_gate.gate_direct(self, db, db_post, publish_task_row)
        if deferred is not None:
            return deferred

        # Options and copy for part 1 — MCP uses the frozen settings, the web the
        # post's current ones; `options.py` holds the branch both loops share.
        delivery_options, text = options.direct_options(
            db_post,
            publish_task_row,
            connection_id=connection_id,
            platform=platform,
            text=text,
            topic_tag=topic_tag,
            community_id=community_id,
            share_with_followers=share_with_followers,
            is_ghost=is_ghost,
        )
        topic_tag = delivery_options.topic_tag
        community_id = delivery_options.community_id
        share_with_followers = delivery_options.share_with_followers
        is_ghost = delivery_options.is_ghost

        resolved_parts = resolve_direct_parts(
            db,
            db_post=db_post,
            publish_task_row=publish_task_row,
            connection_id=connection_id,
            text=text,
            parts=parts,
            is_ghost=is_ghost,
        )

        from app.services.networks.registry import PROVIDERS
        from app.services.publish import async_delivery

        if platform not in PROVIDERS:
            set_publish_result(task_id, {
                "status": "failed",
                "error": f"Unsupported platform: {platform}",
                "failure_code": failure_codes.UNSUPPORTED_PLATFORM,
                "platform": platform,
            })
            clear_publish_task(user_id, task_id)
            _set_publish_task_status(
                "failed", f"Unsupported platform: {platform}",
                failure_code=failure_codes.UNSUPPORTED_PLATFORM,
            )
            return {"status": "failed"}

        # published_count is tracked outside the try so the except handler can
        # decide whether a retry is safe (only when nothing has published yet or
        # the chain is checkpointed on a PublishTask row).
        published_count = (
            publish_task_row.published_part_count if publish_task_row else 0
        )
        published_ids = (
            list(publish_task_row.platform_post_ids or [])
            if publish_task_row
            else []
        )
        permalink = publish_task_row.platform_post_url if publish_task_row else None
        platform_post_id = publish_task_row.platform_post_id if publish_task_row else ""

        try:
            from app.models.user import User
            from app.models.social_connection import SocialConnection
            from app.services.plan_limits import LimitExceeded
            from app.services.post_delivery_validation import validate_effective_parts
            from app.services.post_plan import part_text as plan_part_text
            from app.services.publish_credits import freeze_delivery_price, is_reserved, require_publish_credits

            owner = db.get(User, user_id)
            if owner is not None:
                connection = db.get(SocialConnection, connection_id)
                if connection is not None and not published_count:
                    validate_effective_parts(db_post, connection, [plan_part_text(part) for part in resolved_parts],
                                             require_publish_permissions=False)
                try:
                    cost = freeze_delivery_price(db, owner, publish_task_row, platform=platform,
                        parts=resolved_parts, reply_to=delivery_options.reply_to)
                    if not published_count and not is_reserved(db, publish_task_row):
                        require_publish_credits(db, owner, prices=[cost])
                except LimitExceeded as exc:
                    raise failure_codes.with_failure_code(HTTPException(409, detail=exc.upgrade_message),
                                                          refusal_code(db, owner.id)) from exc
            # A resumed chain continues from its OWN last part and never
            # re-targets; only a chain with nothing out yet answers the post's
            # reply target (`options.reply_target_for`).
            run_generation = chain.run_generation(generation, publish_task_row)
            for i in range(published_count, len(resolved_parts)):
                if publish_task_row is not None:
                    stopped = chain.next_part_stop(db, publish_task_row, i)
                    if stopped is not None:
                        return stopped
                require_mcp_delivery(db, publish_task_row)
                part_text, part_media_ids = resolved_parts[i]
                reply_to = reply_target(resolved_parts[i], published_ids, delivery_options.reply_to)
                is_first = i == 0
                result = run_closing(publish_part(
                    db,
                    platform=platform, user_id=user_id, connection_id=connection_id,
                    text=(
                        options.x_send_text(part_text, i, reply_to, delivery_options)
                        if platform == "x" else part_text
                    ),
                    post_id=post_id, media_ids=part_media_ids,
                    reply_to=reply_to, is_first=is_first,
                    topic_tag=topic_tag, community_id=community_id,
                    share_with_followers=share_with_followers,
                    is_ghost=is_ghost,
                    network_settings=(getattr(resolved_parts[i], "network_settings", None) or {}) if is_first else None,
                    delivery_row=async_delivery.row_settings(
                        platform, publish_task_id=getattr(publish_task_row, "id", None),
                    ),
                    alt_texts=getattr(resolved_parts[i], "alt_texts", None),
                    before_send=lambda: require_mcp_delivery(db, publish_task_row),
                    finish_prepare=db.commit,
                ))
                # Not yet at the network: parked on the cursor, never a recorded part.
                if async_delivery.is_async(platform) and async_delivery.is_pending(result):
                    return direct_settle.wait_for_transfer(
                        db, task_id, user_id, publish_task_row, generation=run_generation, result=result,
                    )

                part_id = str(result.get("thread_id") or result.get("tweet_id") or result.get("post_id") or "")
                if is_first:
                    permalink = result.get("permalink") or None
                    platform_post_id = part_id
                published_ids.append(part_id)
                published_count = i + 1
                if publish_task_row:
                    # Checkpoint + cursor in one commit (``chain.record_part``).
                    following = resolved_parts[i + 1] if i + 1 < len(resolved_parts) else None
                    if not chain.record_part(
                        db, publish_task_row, index=i, part_id=part_id,
                        part_url=result.get("permalink") or None,
                        generation=run_generation, next_part=following,
                    ):
                        return {"status": "stale"}
                    run_generation = 0
                    if getattr(following, "delay_seconds", None):
                        return direct_settle.wait_for_next_part(task_id, user_id, platform, publish_task_row)

            # Every part is published — the post is now live on-platform. From here
            # on, any failure is post-publish bookkeeping (Redis result cache, auto-
            # archive, analytics), NOT a publish failure. Isolate it so
            # the outer `except` only ever fires for a real platform-write failure
            # (including a partial-thread failure mid-loop). Reporting bookkeeping as a
            # failure would drive a manual re-publish and double-post the content.
            #
            # The ORDER below is the point. The DURABLE success write
            # goes first: this block used to run the two Redis calls before it,
            # so a Redis hiccup left a fully posted delivery on a 'pending' row
            # for `reaper.reap_stale_publish_tasks` to mark 'failed' — and a
            # 'failed' row with live `platform_post_ids` reads as "not
            # published" to both the duplicate guard and
            # `_load_delivered_connection_ids`. `platform_post_ids` and
            # `published_part_count` are already committed by the loop above, so
            # the row goes terminal with its ids beside it.
            logger.info("Successfully published post %s to %s", post_id, platform)
            _set_publish_task_status(
                "success",
                permalink=permalink,
                platform_post_id=platform_post_id,
            )

            # The archive write-back (insert-only, never raises).
            direct_settle.write_back(
                db, user_id=user_id, connection_id=connection_id, post_id=post_id, platform=platform,
                parts=resolved_parts, published_ids=published_ids, permalink=permalink,
            )

            try:
                if not task_batch_id:
                    # Single direct publish keeps its historical immediate archive —
                    # unless a schedule row still needs attention (same rule as a
                    # batch): "Post now, keep deliveries" must leave the post in
                    # Scheduled, or those rows live on under an archived post.
                    settled = archive_post_if_settled(db, post_id, user_id)
                    if settled:
                        logger.info("Auto-archived post %s after direct publish", post_id)

                outcomes.capture_post_published(
                    user_id=user_id,
                    post_id=post_id,
                    platform=platform,
                    source="manual", delivery=publish_task_row,  # one line: file at the 500 cap
                    duration_ms=int((time.monotonic() - started_at) * 1000),
                    success=True,
                    retry_count=self.request.retries,
                    permalink=permalink,
                    char_count=sum(len(text) for text, _ in resolved_parts),
                    batch_id=task_batch_id,
                    target_count=task_batch_size,
                    media_count=outcomes.parts_media_count(resolved_parts),
                )
            except Exception:
                # Post is already live — a bookkeeping failure must NOT be reported as
                # a publish failure (that would trigger a manual re-publish → duplicate
                # post). Log to product analytics and report success. The durable 'success' row is
                # committed above and the Redis result is written below, so neither the
                # reaper nor the FE poller is affected by an auto-archive/analytics
                # failure landing here.
                logger.error(
                    "Post-publish bookkeeping failed for post %s on %s "
                    "(post is already live; not a publish failure)",
                    post_id,
                    platform,
                    exc_info=True,
                    extra={
                        "user_id": user_id,
                        "post_id": post_id,
                        "platform": platform,
                        "connection_id": connection_id,
                    },
                )

            # Redis LAST, and best effort: it is a cache for the FE poller, not a
            # record. The durable row above is what the reaper, the duplicate
            # guard and the delivered-connection read all go by. A limited-use
            # network's link and id stay on that row alone (Disconnect clears it).
            cached = direct_settle.cacheable(platform, permalink=permalink, platform_post_id=platform_post_id)
            try:
                set_publish_result(task_id, {"status": "completed", **cached, "platform": platform})
                clear_publish_task(user_id, task_id)
            except Exception:
                logger.error(
                    "Redis publish bookkeeping failed for post %s on %s "
                    "(post is already live and recorded)",
                    post_id,
                    platform,
                    exc_info=True,
                )

            return {"status": "completed", **({"permalink": cached["permalink"]} if cached else {})}

        except Exception as e:
            return handle_direct_publish_failure(
                self,
                db,
                e,
                task_id=task_id,
                user_id=user_id,
                post_id=post_id,
                platform=platform,
                connection_id=connection_id,
                publish_task_id=publish_task_id,
                has_checkpoint_row=publish_task_row is not None,
                text=text,
                published_count=published_count,
                part_count=len(resolved_parts),
                media_count=outcomes.parts_media_count(resolved_parts),
                started_at=started_at,
                batch_id=task_batch_id,
                batch_size=task_batch_size,
                continuation=generation is not None,
            )

    except Exception as e:
        # Safety net: any exception escaping the publish block above — a crash
        # during setup/part-resolution before the inner try, a SoftTimeLimitExceeded,
        # or an error raised while handling another error — must still mark the
        # PublishTask 'failed' so a direct-publish row never strands 'pending' and
        # permanently burns a slot. A Celery Retry is the normal retry
        # signal and must propagate untouched.
        from celery.exceptions import Retry

        if isinstance(e, Retry):
            raise
        logger.error(
            "publish_post_task crashed outside the publish block: %s", e,
            exc_info=True,
            extra={
                "user_id": user_id,
                "post_id": post_id,
                "platform": platform,
                "failure_kind": "publish_task_crash",
            },
        )
        try:
            set_publish_result(task_id, {
                "status": "failed",
                "error": str(e),
                "failure_code": failure_codes.INTERNAL_ERROR,
                "platform": platform,
                "is_auth_error": False,
            })
            clear_publish_task(user_id, task_id)
        except Exception:
            pass
        _set_publish_task_status(
            "failed", str(e), failure_code=failure_codes.INTERNAL_ERROR,
        )
        raise

    finally:
        db.close()


def _post_gone(db, row, *, task_id, user_id, platform, record) -> dict:
    """End a delivery whose post was deleted: failed, nothing sent — or, with
    parts already live, the chain stopped with what went out, as a cancel."""
    from app.services.task_redis import clear_publish_task, set_publish_result

    error = "The post was deleted before it was sent."
    if int(row.published_part_count or 0) > 0:
        locked = chain.lock_row(db, row)
        if locked is None or locked.status != "publishing":
            db.commit()
            return {"status": "skipped"}
        chain.stop_chain(db, locked, cancelled=True)
        return {"status": "cancelled"}
    set_publish_result(task_id, {
        "status": "failed",
        "error": error,
        "failure_code": failure_codes.INTERNAL_ERROR,
        "platform": platform,
    })
    clear_publish_task(user_id, task_id)
    record("failed", error, failure_code=failure_codes.INTERNAL_ERROR)
    logger.warning("Publish task %s: post %s is gone, nothing sent", row.id, row.post_id)
    return {"status": "failed", "detail": "post not found"}
