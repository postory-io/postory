"""Bluesky connect persistence + background profile analysis + retry + detail."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models.social_connection import SocialConnection
from app.services.bluesky.connect_flow import exchange_bluesky_token
from app.services.bluesky.core import _dump_auth_meta
from app.services.bluesky.feed import (
    fetch_bluesky_profile,
    fetch_bluesky_posts_snapshot,
    fetch_bluesky_profile_snapshot,
    fetch_bluesky_replies_snapshot,
)
from app.services import connection_processing_issue as pi
from app.services.analytics import capture as analytics_capture
from app.services.connection_processing_issue import Issue, clear_issue, set_internal, set_issue
from app.services.connection_analysis_reaper import (
    analysis_inflight_cutoff,
    mark_analysis_interrupted,
)
from app.services.connectors import (
    await_with_heartbeat,
    connection_vanished,
    enrich_bio_best_effort,
)
from app.services.x_data.metric_days import record_followers
from app.services.social_account_ownership import (
    claim_social_account,
    enforce_new_social_account_limit,
    translate_social_account_integrity_error,
)

logger = logging.getLogger(__name__)


async def run_connect_refresh_task(connection_id) -> None:
    """The free connect refresh, after the analysis (``x_data.connect``): free
    only while the account has never had a successful refresh, on connect,
    reconnect and retry alike. A function-local import: ``x_data`` imports the
    connectors package."""
    from app.services.x_data.connect import run_connect_refresh_task as task

    await task(connection_id)


AUTH_VERSION = "atproto_oauth"


async def connect_bluesky(
    db: Session,
    user_id: UUID,
    code: str,
    state: str,
    iss: str | None,
    background_tasks: BackgroundTasks,
) -> SocialConnection:
    data = await exchange_bluesky_token(code, state, iss, user_id)
    did = data["did"]
    handle = data["handle"]

    profile = await fetch_bluesky_profile(did or handle)
    display = profile.get("displayName") or handle
    avatar = profile.get("avatar")
    bio = profile.get("description") or ""
    followers = profile.get("followersCount")
    following = profile.get("followsCount")
    posts_count = profile.get("postsCount")

    auth_meta = {
        "pds_url": data["pds_url"],
        "authserver_iss": data["authserver_iss"],
        "dpop_private_jwk": data["dpop_private_jwk"],
        "dpop_authserver_nonce": data["dpop_authserver_nonce"],
        "dpop_pds_nonce": data.get("dpop_pds_nonce") or "",
        "client_id": data.get("client_id"),
    }
    refreshed_at = datetime.now(timezone.utc)
    expires_at = refreshed_at + timedelta(seconds=data["expires_in"])

    existing, ownership_exempt = claim_social_account(
        db,
        user_id=user_id,
        platform="bluesky",
        platform_user_id=did,
    )
    if existing:
        existing.access_token = data["access_token"]
        existing.refresh_token = data["refresh_token"]
        existing.token_expires_at = expires_at
        existing.token_refreshed_at = refreshed_at
        existing.token_status = "valid"
        existing.auth_version = AUTH_VERSION
        existing.platform = "bluesky"
        existing.platform_username = handle
        existing.platform_display_name = display
        existing.platform_avatar_url = avatar
        existing.bio = bio
        existing.ownership_exempt = ownership_exempt
        existing.platform_auth_meta = _dump_auth_meta(auth_meta)
        existing.profile_refreshed_at = datetime.now(timezone.utc)
        record_followers(existing, followers, existing.profile_refreshed_at,
                         following=following, posts=posts_count)
        existing.processing_status = "processing"
        clear_issue(existing)
        existing.processing_stage = "fetching_posts"
        existing.posts_fetched_count = 0
        db.commit()
        db.refresh(existing)
        existing.is_reconnect = True
        background_tasks.add_task(
            run_bluesky_background_analysis,
            user_id,
            existing.id,
            capture_analytics=True,
        )
        background_tasks.add_task(run_connect_refresh_task, existing.id)
        return existing

    # Net-new account cap; releases the ownership lock before raising (see db_locks.py).
    enforce_new_social_account_limit(
        db, user_id=user_id, platform="bluesky", platform_user_id=did
    )

    connection = SocialConnection(
        user_id=user_id,
        platform="bluesky",
        platform_user_id=did,
        ownership_exempt=ownership_exempt,
        platform_username=handle,
        platform_display_name=display,
        platform_avatar_url=avatar,
        bio=bio,
        access_token=data["access_token"],
        refresh_token=data["refresh_token"],
        token_expires_at=expires_at,
        token_refreshed_at=refreshed_at,
        token_status="valid",
        auth_version=AUTH_VERSION,
        platform_auth_meta=_dump_auth_meta(auth_meta),
        profile_refreshed_at=datetime.now(timezone.utc),
        processing_status="processing",
        processing_stage="fetching_posts",
        posts_fetched_count=0,
    )
    # Its day row is written by the same flush that inserts the connection.
    record_followers(connection, followers, connection.profile_refreshed_at,
                     following=following, posts=posts_count)
    db.add(connection)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        translate_social_account_integrity_error(exc, platform="bluesky")
    db.refresh(connection)
    connection.is_reconnect = False
    background_tasks.add_task(
        run_bluesky_background_analysis,
        user_id,
        connection.id,
        capture_analytics=True,
    )
    background_tasks.add_task(run_connect_refresh_task, connection.id)
    return connection


async def run_bluesky_background_analysis(
    user_id: UUID,
    connection_id: UUID,
    *,
    skip_enrichment: bool = False,
    persist: bool = True,
    capture_analytics: bool = False,
) -> dict | None:
    # capture_analytics=True emits the connection_analysis_* analytics events.
    # Only the connect/retry paths set it — other callers reuse this runner and
    # must not count as a new connection.
    db = SessionLocal()
    try:
        connection = (
            db.query(SocialConnection).filter(SocialConnection.id == connection_id).first()
        )
        if not connection:
            return
        if capture_analytics:
            analytics_capture(
                distinct_id=user_id,
                event="connection_analysis_started",
                properties={"platform": "bluesky", "connection_id": str(connection_id)},
            )

        def _capture_terminal(event: str, **props) -> None:
            # Every return path must emit exactly one terminal event, or the
            # funnel shows a started-but-never-finished run that did finish.
            if capture_analytics:
                analytics_capture(
                    distinct_id=user_id,
                    event=event,
                    properties={
                        "platform": "bluesky",
                        "connection_id": str(connection_id),
                        **props,
                    },
                )

        actor = connection.platform_user_id or connection.platform_username
        profile_snapshot = await fetch_bluesky_profile_snapshot(actor)
        profile = profile_snapshot.profile
        if persist and profile_snapshot.status == "complete":
            connection.platform_username = profile.get("handle") or connection.platform_username
            connection.platform_display_name = profile.get("displayName") or connection.platform_display_name
            connection.platform_avatar_url = profile.get("avatar") or connection.platform_avatar_url
            if profile.get("description") is not None:
                connection.bio = profile.get("description")
            connection.profile_refreshed_at = datetime.now(timezone.utc)
            record_followers(connection, profile.get("followersCount"), connection.profile_refreshed_at,
                             following=profile.get("followsCount"), posts=profile.get("postsCount"))

        if persist:
            connection.processing_stage = "fetching_posts"
            # Connector setup/retry exposes stage progress. Shield sets
            # skip_enrichment and has its own progress row, so it can coalesce.
            if not skip_enrichment:
                connection.posts_fetched_count = 0
                db.commit()

        posts_snapshot = await await_with_heartbeat(
            db, connection, fetch_bluesky_posts_snapshot(actor, max_posts=100)
        )
        all_posts = posts_snapshot.items
        if persist and posts_snapshot.status == "complete":
            connection.posts_fetched_count = len(all_posts)
        metadata = {
            "profile": profile,
            "profile_status": profile_snapshot.status,
            "profile_retryable": profile_snapshot.retryable,
            "posts": all_posts,
            "posts_status": posts_snapshot.status,
            "posts_fetch_capped": posts_snapshot.fetch_capped,
            "posts_http_status": posts_snapshot.http_status,
        }

        if posts_snapshot.status == "failed":
            if persist:
                connection.processing_status = "error"
                connection.processing_stage = None
                set_issue(connection, Issue(
                    pi.BLUESKY_POSTS_FETCH_FAILED, "Could not fetch fresh posts from Bluesky."
                ))
                db.commit()
            _capture_terminal(
                "connection_analysis_failed", error="bluesky_posts_fetch_failed"
            )
            return metadata

        if persist:
            connection.processing_stage = "fetching_replies"
            if not skip_enrichment:
                db.commit()
        replies_snapshot = await await_with_heartbeat(
            db, connection, fetch_bluesky_replies_snapshot(actor, max_replies=200)
        )
        replies = replies_snapshot.items
        replies_complete = replies_snapshot.status == "complete" and (
            replies_snapshot.reached_end
            or replies_snapshot.reached_window_start
            or not replies_snapshot.fetch_capped
        )
        metadata.update(
            {
                "replies": replies,
                "replies_status": replies_snapshot.status,
                "replies_fetch_capped": replies_snapshot.fetch_capped,
                "replies_reached_window_start": replies_snapshot.reached_window_start,
                "replies_reached_end": replies_snapshot.reached_end,
                "replies_data_complete": replies_complete,
                "replies_total_fetched": len(replies),
                "replies_retryable": replies_snapshot.retryable,
            }
        )
        if persist:
            if replies_snapshot.status == "complete":
                # A source cap is a complete newest-N Connector Insights cache,
                # even when it is only a lower bound for the seven-day scorer.
                connection.last_replies = replies
                connection.replies_fetched_count = len(replies)
                connection.reply_permission = True
            else:
                # Preserve the prior complete cache but mark it stale for Shield.
                connection.replies_fetched_count = None
            if not skip_enrichment:
                db.commit()
        if replies_snapshot.status == "complete":
            logger.info(
                "Bluesky replies fetched for connection %s: %d",
                connection_id,
                len(replies),
            )
        else:
            logger.warning(
                "Incomplete Bluesky replies for connection %s (%s)",
                connection_id,
                replies_snapshot.status,
            )

        if posts_snapshot.status == "complete" and not all_posts:
            if persist:
                connection.last_posts = []
                clear_issue(connection)
                connection.processing_status = "completed"
                connection.processing_stage = None
                db.commit()
            _capture_terminal("connection_analysis_completed", posts=0)
            return metadata

        original = [p for p in all_posts if not p.get("is_repost") and not p.get("is_reply")]
        if persist and posts_snapshot.status == "complete":
            connection.last_posts = all_posts

        if persist and not skip_enrichment and posts_snapshot.status == "complete":
            connection.processing_stage = "analyzing_style"
            db.commit()
            await enrich_bio_best_effort(connection, original[:50], db=db)

            # The voice profile came with the bio above; no embeddings any more.
            connection.processing_stage = "building_voice"
            db.commit()
            # No per-post training count: the connect toast says the style is ready.
            connection.new_posts_trained = None

        if persist:
            connection.processing_status = "completed"
            set_issue(connection, Issue(
                pi.BLUESKY_POSTS_PARTIAL,
                "Bluesky returned a fresh but partial post snapshot; your prior "
                "complete Connector Insights cache was kept.",
            ) if posts_snapshot.status == "partial" else Issue(
                pi.BLUESKY_PROFILE_STALE, "Bluesky profile counts could not be refreshed."
            ) if profile_snapshot.status == "failed" else None)
            connection.processing_stage = None
            db.commit()
        logger.info("Bluesky analysis completed for %s", connection_id)
        _capture_terminal("connection_analysis_completed", posts=len(all_posts))
        return metadata
    except asyncio.CancelledError:
        # Graceful shutdown cancels in-process background tasks with a
        # BaseException the handler below never sees — without this, the row
        # stays "processing" forever. SIGKILL still skips this; the beat
        # reaper covers that path.
        mark_analysis_interrupted(db, connection_id)
        raise
    except Exception as e:
        db.rollback()
        vanished = connection_vanished(db, connection_id)
        if vanished:
            logger.info(
                "Bluesky analysis aborted: connection %s was removed mid-run",
                connection_id,
            )
        else:
            logger.exception("Bluesky analysis failed for %s", connection_id)
            if capture_analytics:
                analytics_capture(
                    distinct_id=user_id,
                    event="connection_analysis_failed",
                    properties={
                        "platform": "bluesky", "connection_id": str(connection_id),
                        "error": str(e)[:300],
                    },
                )
        if not persist:
            return {
                "profile": {},
                "profile_status": "failed",
                "posts": [],
                "posts_status": "failed",
                "replies": [],
                "replies_status": "failed",
                "replies_data_complete": False,
            }
        if vanished:
            return None
        try:
            conn = db.query(SocialConnection).filter(SocialConnection.id == connection_id).first()
            if conn:
                conn.processing_status = "error"
                set_internal(conn, e)
                db.commit()
        except Exception:
            logger.exception("Failed to save Bluesky error status")
    finally:
        db.close()


async def retry_bluesky_analysis(
    db: Session, user_id: UUID, connection_id: UUID, background_tasks: BackgroundTasks
) -> SocialConnection:
    connection = (
        db.query(SocialConnection)
        .filter(
            SocialConnection.id == connection_id,
            SocialConnection.user_id == user_id,
            SocialConnection.platform == "bluesky",
        )
        .first()
    )
    if not connection:
        raise HTTPException(status_code=404, detail="Bluesky connection not found")
    # A run that is still heartbeating is alive — spawning a second concurrent
    # run would double the provider fetches and race the row writes. A stalled
    # run stops heartbeating, so a genuine retry passes this within minutes.
    if connection.processing_status == "processing" and (
        connection.updated_at or connection.created_at
    ) >= analysis_inflight_cutoff():
        return connection
    connection.processing_status = "processing"
    clear_issue(connection)
    connection.processing_stage = "fetching_posts"
    connection.posts_fetched_count = 0
    db.commit()
    db.refresh(connection)
    background_tasks.add_task(
        run_bluesky_background_analysis, user_id, connection.id, capture_analytics=True
    )
    background_tasks.add_task(run_connect_refresh_task, connection.id)
    return connection


async def get_bluesky_detail(db: Session, user_id: UUID) -> dict:
    connection = (
        db.query(SocialConnection)
        .filter(
            SocialConnection.user_id == user_id,
            SocialConnection.platform == "bluesky",
        )
        .order_by(SocialConnection.created_at.desc())
        .first()
    )
    if not connection:
        raise HTTPException(status_code=404, detail="No Bluesky connection found")
    insights = {
        "followers_count": connection.followers_count or 0,
        "following_count": connection.following_count or 0,
        "posts_count": connection.tweet_count or 0,
        "likes": 0,
        "replies": 0,
        "reposts": 0,
        "quotes": 0,
        "views": 0,
    }
    if connection.last_posts:
        for p in connection.last_posts:
            if p.get("is_repost") or not _post_within_30d(p):
                continue
            insights["likes"] += int(p.get("likes") or 0)
            insights["replies"] += int(p.get("replies") or 0)
            insights["reposts"] += int(p.get("reposts") or 0)
            insights["quotes"] += int(p.get("quotes") or 0)
    return {"connection": connection, "profile_insights": insights}


def _post_within_30d(p: dict) -> bool:
    ts = p.get("timestamp") or p.get("posted_at")
    if not ts:
        return False
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return False
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt >= datetime.now(timezone.utc) - timedelta(days=30)
