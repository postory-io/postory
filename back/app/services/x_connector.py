"""Stable public façade for the X connector service.

Implementation is split by responsibility; imports remain here so existing
callers and test monkeypatch seams continue to work.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from uuid import UUID

import httpx
from fastapi import BackgroundTasks, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services import connection_processing_issue as pi
from app.services.access import has_write_access
from app.services.analytics import capture as analytics_capture
from app.services.connection_processing_issue import Issue, clear_issue, set_internal, set_issue
from app.services.connection_analysis_reaper import (
    analysis_inflight_cutoff,
    mark_analysis_interrupted,
    stale_processing_cutoff,
)
from app.services.connectors import (
    await_with_heartbeat,
    connection_vanished,
)
from app.services.token_refresh_x_siblings import probe_x_sibling_grants
from app.services.social_account_ownership import (
    claim_social_account,
    enforce_new_social_account_limit,
    translate_social_account_integrity_error,
)
from app.services.x_connector_auth import (
    AUTH_VERSION_OAUTH2,
    CHUNK_SIZE,
    X_API_BASE,
    X_MEDIA_UPLOAD_URL,
    X_OAUTH2_AUTHORIZE_URL,
    X_OAUTH2_SCOPES,
    X_OAUTH2_TOKEN_URL,
    X_PKCE_TTL_SECONDS,
    X_REAUTH_CODE,
    XTokenRevoked,
    _X_PKCE_REDIS_PREFIX,
    _apply_x_profile_metrics,
    _empty_x_insights,
    _fetch_x_profile_me,
    _is_oauth2,
    _pkce_pair,
    _upgrade_avatar_url,
    _x_basic_auth_header,
    exchange_x_token,
    get_x_auth_url,
    require_x_oauth2,
    x_requires_reauth,
)
from app.services.x_connector_auth import _x_problem_type, refresh_user_avatar_from_x
from app.services.x_connector_detail import fetch_x_profile, get_x_detail
from app.services.x_connector_ingest import run_connect_ingestion_task
from app.services.x_connector_media import (
    _media_processing_info,
    _media_upload_id,
    _upload_image_to_x,
    _upload_media_to_x,
    _upload_video_to_x,
)
from app.services.x_connector_posts import (
    POSTS_FETCH_LIMIT,
    POSTS_MAX_AGE_DAYS,
    POSTS_MAX_AGE_DAYS_EXTENDED,
    POSTS_MIN_DESIRED,
    USER_UNAVAILABLE,
    XPostCorpus,
    fetch_x_posts as _fetch_x_posts,
    never_posted_empty_fetch,
)
from app.services.x_connector_profile import (
    _fetch_x_user_by_username_official,
    _upgrade_profile_image,
    fetch_x_user_by_username,
    fetch_x_user_by_username_status,
)
from app.services.x_connector_publish import publish_to_x
from app.services.x_connector_replies import (
    REPLIES_FETCH_LIMIT,
    REPLIES_MAX_PAGES,
    XReplyCorpus,
    fetch_x_replies,
)
from app.services import publish_failure_codes as failure_codes
from app.services.publish_failure_codes import with_failure_code

logger = logging.getLogger(__name__)

_REPLIES_STALE_WARNING = Issue(
    pi.X_REPLIES_STALE,
    "Could not refresh your X replies right now. Showing your last synced ones.",
)


async def fetch_x_posts(
    user_id: str,
    max_posts: int = POSTS_FETCH_LIMIT,
    include_retweets: bool = False,
    max_age_days: int = POSTS_MAX_AGE_DAYS,
    min_posts: int = POSTS_MIN_DESIRED,
    max_age_days_extended: int = POSTS_MAX_AGE_DAYS_EXTENDED,
    *,
    connection=None,
) -> XPostCorpus:
    """The account's post corpus (``x_connector_posts``), a test seam here."""
    return await _fetch_x_posts(
        user_id,
        max_posts=max_posts,
        include_retweets=include_retweets,
        max_age_days=max_age_days,
        min_posts=min_posts,
        max_age_days_extended=max_age_days_extended,
        connection=connection,
    )


# ─── Connect / Analysis ────────────────────────────────────────────


async def connect_x(
    db: Session, user_id: UUID, code: str, state: str,
    background_tasks: BackgroundTasks,
) -> SocialConnection:
    """Complete the X OAuth 2.0 (PKCE) flow and schedule background analysis."""
    data = await exchange_x_token(code, state, user_id)
    return upsert_x_connection(db, user_id, data, background_tasks)


def upsert_x_connection(
    db: Session,
    user_id: UUID,
    data: dict,
    background_tasks: BackgroundTasks,
) -> SocialConnection:
    """Persist an exchanged X token set as a connection and kick off ingestion.

    ``data`` is the ``exchange_x_token`` payload (access_token / refresh_token /
    expires_in / scope / profile). Split out of :func:`connect_x` so "Continue with X"
    (services/x_login.py), which runs its own token exchange against a different
    redirect URI, can produce the same connection. New/unhealthy connections run
    the connect ingestion; a healthy reconnect refreshes
    credentials and profile metadata only — no fetches,
    and ``processing_status`` is left exactly where it was, so the account card
    never flips back to "Learning your voice" for a plain sign-in.

    A reconnecting legacy (OAuth 1.0a) account matches its existing row by
    (user_id, platform_user_id) and is upgraded in place to ``auth_version="oauth2"``
    with real bearer + refresh tokens — this is the migration path for old accounts.
    """
    profile = data["profile"]
    refreshed_at = datetime.now(timezone.utc)
    expires_at = refreshed_at + timedelta(seconds=data["expires_in"])

    logger.info(
        "connect_x: user_id=%s, profile verified_type=%r",
        user_id, profile.get("verified_type"),
    )

    existing, ownership_exempt = claim_social_account(
        db,
        user_id=user_id,
        platform="x",
        platform_user_id=profile.get("id"),
    )
    if existing:
        # "processing" only counts as healthy while the run is actually alive
        # (fresh heartbeat). Analyses run as in-process BackgroundTasks, so a
        # redeploy can orphan the row on "processing" forever — a login must
        # then kick a fresh run, not skip it as already-in-flight.
        analysis_alive = existing.processing_status == "processing" and (
            existing.updated_at or existing.created_at
        ) >= stale_processing_cutoff()
        was_healthy_oauth2 = (
            existing.auth_version == AUTH_VERSION_OAUTH2
            and existing.token_status == "valid"
            and (existing.processing_status == "completed" or analysis_alive)
        )
        # A healthy OAuth 2.0 row reconnecting is tokens + profile and nothing
        # else. Every other shape — errored, never completed, an OAuth 1.0a
        # upgrade — takes the full connect path.
        # In view mode (a sign-in with X is the one way here) the tokens alone: they keep
        # the channel alive for the plan, and its first, paid read waits for it.
        should_ingest = not was_healthy_oauth2 and has_write_access(db.get(User, user_id))
        existing.access_token = data["access_token"]
        existing.refresh_token = data["refresh_token"]
        existing.token_expires_at = expires_at
        existing.token_refreshed_at = refreshed_at
        existing.token_status = "valid"
        existing.auth_version = AUTH_VERSION_OAUTH2
        # Replaced, never merged: the new grant is all X allows now.
        existing.granted_scopes = data.get("scope")
        existing.platform_user_id = profile.get("id")
        existing.platform_username = profile.get("username")
        existing.platform_display_name = profile.get("name")
        existing.platform_avatar_url = _upgrade_avatar_url(profile.get("profile_image_url"))
        existing.verified_type = profile.get("verified_type")
        existing.subscription_type = profile.get("subscription_type")
        existing.bio = profile.get("description")
        existing.ownership_exempt = ownership_exempt
        refresh_user_avatar_from_x(db.get(User, user_id), profile.get("id"), profile.get("profile_image_url"))
        if should_ingest:
            existing.processing_status = "processing"
            clear_issue(existing)
            existing.processing_stage = "fetching_posts"
            existing.posts_fetched_count = 0
        # exchange_x_token already fetched the profile incl. public_metrics —
        # persist counts here (and stamp profile_refreshed_at) so a healthy
        # reconnect is still a real profile refresh even though it fetches
        # nothing else.
        _apply_x_profile_metrics(existing, profile)
        db.commit()
        db.refresh(existing)
        existing.is_reconnect = True  # transient; consumed by route handler for analytics
        # A healthy reconnect refreshes credentials/profile only. Re-running the
        # paid timeline fetches on every login is both wasteful and race-prone. Unhealthy/legacy rows still take the full path.
        existing.connection_event_needed = should_ingest
        if should_ingest:
            background_tasks.add_task(
                run_connect_ingestion_task, user_id, existing.id,
            )
        # This grant revoked any other row's grant of the same X account.
        background_tasks.add_task(probe_x_sibling_grants, existing.id, existing.platform_user_id)
        return existing

    # Net-new account: enforce the plan-based social-account cap. Reconnect-safe
    # (the existing-row branch above already returned), and the check itself
    # double-guards by (user_id, platform_user_id). Raises LimitExceeded (429),
    # releasing the ownership lock first (see db_locks.py).
    enforce_new_social_account_limit(
        db, user_id=user_id, platform="x", platform_user_id=profile.get("id")
    )

    connection = SocialConnection(
        user_id=user_id, platform="x",
        platform_user_id=profile.get("id"),
        ownership_exempt=ownership_exempt,
        platform_username=profile.get("username"),
        platform_display_name=profile.get("name"),
        platform_avatar_url=_upgrade_avatar_url(profile.get("profile_image_url")),
        verified_type=profile.get("verified_type"),
        subscription_type=profile.get("subscription_type"),
        bio=profile.get("description"), last_posts=None,
        access_token=data["access_token"],
        refresh_token=data["refresh_token"],
        token_expires_at=expires_at,
        token_refreshed_at=refreshed_at,
        token_status="valid",
        auth_version=AUTH_VERSION_OAUTH2,
        granted_scopes=data.get("scope"),
        processing_status="processing", processing_error=None,
        processing_stage="fetching_posts", posts_fetched_count=0,
    )
    # exchange_x_token already fetched the profile incl. public_metrics —
    # persist counts here so the background task can skip a second /2/users.
    _apply_x_profile_metrics(connection, profile)
    db.add(connection)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        translate_social_account_integrity_error(exc, platform="x")
    db.refresh(connection)
    connection.is_reconnect = False  # transient; consumed by route handler for analytics
    connection.connection_event_needed = True
    background_tasks.add_task(run_connect_ingestion_task, user_id, connection.id)
    background_tasks.add_task(probe_x_sibling_grants, connection.id, connection.platform_user_id)
    return connection


async def run_x_background_analysis(
    user_id: UUID,
    connection_id: UUID,
    *,
    skip_replies: bool = False,
    skip_profile_fetch: bool = False,
    skip_enrichment: bool = False,
    capture_analytics: bool = False,
) -> dict:
    """Background task: fetch tweets, run LLM analysis, save results.

    ``capture_analytics=True`` emits the ``connection_analysis_*`` funnel
    events. Only the connect/retry paths set it — Profile Audit
    and other refetches reuse this runner and must not inflate the onboarding
    funnel.

    ``skip_replies=True`` skips the reply-timeline pagination — for a caller
    that doesn't need the per-reply list. Connect and manual-refresh paths
    still fetch replies so the Connector Insights view stays up to date.

    ``skip_profile_fetch=True`` skips the ``GET /2/users`` profile refresh —
    used by ``connect_x``, which already fetched the profile (incl.
    public_metrics) during the token exchange and persisted it. Avoids a second,
    redundant billable call to the same endpoint right after connecting.

    ``skip_enrichment=True`` is accepted for signature compatibility with the
    Threads/Bluesky runners and with this module's own callers (Profile
    Audit, refetch-all). It is inert on X: the bio
    rewrite and the voice embeddings moved out of this runner entirely — the
    voice is rebuilt from the X archive by ``x_data.voice.refresh_voice_if_due``
    after an ingestion, never by a scan refresh.
    """
    db = SessionLocal()
    started_at = datetime.now(timezone.utc)
    try:
        connection = (
            db.query(SocialConnection).filter(SocialConnection.id == connection_id).first()
        )
        if not connection or not connection.access_token:
            logger.error("X background analysis: connection %s not found", connection_id)
            return {"posts_status": "failed", "reason": "connection_missing"}
        if capture_analytics:
            analytics_capture(
                distinct_id=user_id,
                event="connection_analysis_started",
                properties={"platform": "x", "connection_id": str(connection_id)},
            )

        # Refresh profile (username, avatar, bio, verified_type, counts). A
        # revoked token marks the connection expired; the post read below then
        # reports what it could do rather than failing the whole analysis.
        # connect_x passes skip_profile_fetch=True since it already fetched the
        # profile (incl. public_metrics) during the token exchange — skipping
        # avoids a second, redundant GET /2/users on the same connection.
        # Only OAuth 2.0 connections can hit the bearer profile endpoint. Legacy
        # OAuth 1.0a rows are gated out of the HTTP entry points; if one still
        # reaches here, skip the profile refresh.
        profile_status = "fresh" if skip_profile_fetch else "failed"
        profile_protected = None
        if connection.platform_user_id and not skip_profile_fetch and _is_oauth2(connection):
            from app.services.token_refresh import ensure_x_token_fresh, XTokenRefreshTransient
            try:
                if await ensure_x_token_fresh(connection, db):
                    fresh_profile = await fetch_x_profile(
                        connection.access_token,
                        connection.platform_user_id,
                    )
                else:
                    # Connection already marked dead by ensure_x_token_fresh —
                    # don't burn a billable GET /2/users on a token we know is
                    # dead.
                    fresh_profile = None
            except XTokenRevoked:
                logger.info(
                    "X token revoked for connection %s during analysis — marking expired",
                    connection_id,
                )
                connection.token_status = "expired"
                db.commit()
                fresh_profile = None
            except XTokenRefreshTransient:
                # X was unreachable for a refresh — the connection is fine, just
                # skip the profile refresh this pass.
                logger.info(
                    "X token refresh transiently unavailable for %s — skipping profile refresh",
                    connection_id,
                )
                fresh_profile = None
            if fresh_profile:
                profile_status = "fresh"
                profile_protected = fresh_profile.get("protected") if "protected" in fresh_profile else None
                connection.platform_username = fresh_profile.get("username") or connection.platform_username
                connection.platform_display_name = fresh_profile.get("name") or connection.platform_display_name
                connection.platform_avatar_url = _upgrade_avatar_url(fresh_profile.get("profile_image_url")) or connection.platform_avatar_url
                connection.verified_type = fresh_profile.get("verified_type") or connection.verified_type
                connection.subscription_type = fresh_profile.get("subscription_type") or connection.subscription_type
                refresh_user_avatar_from_x(db.get(User, connection.user_id), connection.platform_user_id, fresh_profile.get("profile_image_url"))
                if fresh_profile.get("description") is not None:
                    connection.bio = fresh_profile.get("description")
                # Persist follower/following/tweet counts + stamp refresh time so
                # the detail page reads them from the DB (no live call there).
                _apply_x_profile_metrics(connection, fresh_profile)

        # Stage 1: Fetching posts
        connection.posts_fetched_count = 0
        connection.processing_stage = "fetching_posts"
        db.commit()

        # Include retweets so the analyzer can surface originality/repost ratio.
        # Voice-embedding + bio-niches steps below filter them back out. The
        # heartbeat keeps updated_at moving through a multi-minute pagination
        # so liveness checks don't mistake this run for an orphan.
        all_posts = await await_with_heartbeat(
            db,
            connection,
            fetch_x_posts(connection.platform_user_id, include_retweets=True, connection=connection),
        )
        posts_status = getattr(all_posts, "status", "complete")
        posts_stop_reason = getattr(all_posts, "stop_reason", None)

        connection.posts_fetched_count = len(all_posts)
        db.commit()

        # Empty fetches carry freshness metadata. Failed/partial responses keep
        # the last successful corpus; an authoritative fresh empty response
        # clears it. Plain lists remain compatible and count as complete.
        if not all_posts:
            had_prior = bool(connection.last_posts)
            if never_posted_empty_fetch(
                posts_status, profile_status=profile_status,
                tweet_count=connection.tweet_count, has_stored_posts=had_prior,
            ):
                # Not a failure: the account has no posts.
                posts_status, posts_stop_reason = "fresh_empty", None
            if posts_status in {"failed", "partial"} and posts_stop_reason == USER_UNAVAILABLE:
                # X is hiding the account (suspended, restricted or protected): it
                # usually lasts, though a page-0 one just after a connect can pass.
                # No retry/reconnect button: the next sync re-asks X.
                # Wording matches AUDIT's ACCOUNT_UNAVAILABLE (analyzer_errors).
                text = (
                    "X isn't showing this account's posts publicly (it may be "
                    "suspended, restricted or protected)."
                )
                set_issue(connection, Issue(
                    pi.X_USER_UNAVAILABLE_STALE, text + " Showing your last successful sync."
                ) if had_prior else Issue(pi.X_USER_UNAVAILABLE, text))
                if not had_prior:
                    connection.last_posts = []
            elif posts_status in {"failed", "partial"}:
                set_issue(connection, Issue(
                    pi.X_POSTS_FETCH_FAILED_STALE,
                    "Could not fetch fresh posts from X right now. Showing your "
                    "last successful sync — try again in a few minutes, or "
                    "reconnect if the issue persists.",
                ) if had_prior else Issue(
                    pi.X_POSTS_FETCH_FAILED_EMPTY,
                    "Could not fetch your posts from X right now. Try "
                    "again in a few minutes, or reconnect if the issue persists.",
                ))
                if not had_prior:
                    connection.last_posts = []
            else:
                connection.last_posts = []
                clear_issue(connection)
            connection.processing_status = "completed"
            db.commit()
            logger.info(
                "X fetch returned 0 posts for connection %s (had_prior=%s, kept_count=%d)",
                connection_id, had_prior, len(connection.last_posts or []),
            )
            if capture_analytics:
                # A failed/partial empty fetch is a fetch failure, not a
                # completed analysis — even though the row reports "completed"
                # so the user can proceed on their prior corpus.
                fetch_failed = posts_status in ("failed", "partial")
                analytics_capture(
                    distinct_id=user_id,
                    event=(
                        "connection_analysis_failed"
                        if fetch_failed
                        else "connection_analysis_completed"
                    ),
                    properties={
                        "platform": "x", "connection_id": str(connection_id),
                        "posts": 0, "posts_status": posts_status,
                        "duration_s": (datetime.now(timezone.utc) - started_at).total_seconds(),
                        **({"error": "empty_posts_fetch_failed"} if fetch_failed else {}),
                    },
                )
            return {
                "posts_status": posts_status,
                "posts_stop_reason": posts_stop_reason,
                "posts": [],
                "profile_status": profile_status,
                "profile_protected": profile_protected,
            }

        # Stage 2: Fetch the user's latest replies. The Connector Insights view
        # on the FE renders the per-reply list, so this fetch stays alive for
        # connect / manual-refresh paths; a caller that needs no replies passes
        # skip_replies=True to avoid the pagination.
        reply_warning: Issue | None = None
        # "Showing your last synced ones" is only true if there ARE last synced
        # ones. On a first connect there is no cache to fall back to, so a failed
        # read has nothing to warn about — and some of its causes are operator
        # problems the account holder cannot act on. Keep the card clean there;
        # the ERROR log is what pages us.
        had_cached_replies = bool(connection.last_replies)
        if skip_replies:
            logger.info(
                "Skipping the replies fetch for X connection %s (analyzer run)",
                connection_id,
            )
        else:
            connection.processing_stage = "fetching_replies"
            connection.replies_fetched_count = 0
            db.commit()
            try:
                replies = await await_with_heartbeat(
                    db, connection, fetch_x_replies(connection.platform_user_id, connection=connection)
                )
                if getattr(replies, "status", "complete") in {"failed", "partial"}:
                    # A provider blip is not "this account has no replies": keep
                    # the cached corpus and mark the count unknown, the way
                    # Threads and Bluesky already do.
                    connection.replies_fetched_count = None
                    reply_warning = _REPLIES_STALE_WARNING if had_cached_replies else None
                    logger.warning(
                        "X reply fetch %s for connection %s — keeping cached replies",
                        getattr(replies, "status", "?"), connection_id,
                        extra={"connection_id": str(connection_id), "platform": "x", "failure_kind": "x_replies_refresh"},
                    )
                else:
                    connection.replies_fetched_count = len(replies)
                    connection.last_replies = replies
                    logger.info(
                        "Fetched %d replies for X connection %s",
                        len(replies), connection_id,
                    )
                db.commit()
            except Exception:
                # ERROR: the run still reports "completed"; the count goes
                # unknown so nothing reads the kept cache as freshly counted.
                connection.replies_fetched_count = None
                reply_warning = _REPLIES_STALE_WARNING if had_cached_replies else None
                logger.error(
                    "Failed to fetch replies for X connection %s", connection_id,
                    exc_info=True,
                    extra={"connection_id": str(connection_id), "platform": "x", "failure_kind": "x_replies_refresh"},
                )

        # A partial corpus is fresh enough for this scan, but must never replace
        # the durable last fully successful corpus used by later refreshes.
        # `page_cap` is the exception: it is not a failed walk but our own 50-page
        # bound on an account that reposts faster than we can page it, so the rows
        # ARE complete up to their cut-off and are newer than anything stored.
        # Refusing them would freeze such an account's corpus permanently.
        if posts_status != "partial" or posts_stop_reason == "page_cap":
            connection.last_posts = all_posts

        # Done
        # Not shown for `page_cap`: that is our paging bound, not X returning
        # less, and "try again in a few minutes" would never come true for an
        # account that hits it on every single sync. UserUnavailable partway is
        # X hiding the account: a retry answers the same, so no try-again.
        partial_warning = None
        if posts_status == "partial" and posts_stop_reason == USER_UNAVAILABLE:
            partial_warning = Issue(
                pi.X_POSTS_PARTIAL_USER_UNAVAILABLE,
                "X stopped showing this account's posts partway (it may be "
                "suspended, restricted or protected). Connector Insights updates "
                "only after a complete sync.",
            )
        elif posts_status == "partial" and posts_stop_reason != "page_cap":
            partial_warning = Issue(
                pi.X_POSTS_PARTIAL,
                "X returned only part of your posts. Connector Insights updates "
                "only after a complete sync; try again in a few minutes.",
            )
        connection.processing_status = "completed"
        set_issue(connection, partial_warning, reply_warning)
        connection.processing_stage = None
        db.commit()

        logger.info("X background analysis completed for connection %s", connection_id)
        if capture_analytics:
            analytics_capture(
                distinct_id=user_id,
                event="connection_analysis_completed",
                properties={
                    "platform": "x",
                    "connection_id": str(connection_id),
                    "posts": len(all_posts),
                    "posts_status": posts_status,
                    "duration_s": (datetime.now(timezone.utc) - started_at).total_seconds(),
                },
            )
        return {
            "posts_status": posts_status,
            "posts_stop_reason": posts_stop_reason,
            "posts": list(all_posts),
            "profile_status": profile_status,
            "profile_protected": profile_protected,
        }
    except asyncio.CancelledError:
        # Graceful shutdown cancels in-process background tasks with a
        # BaseException the handler below never sees — without this, the row
        # stays "processing" forever. SIGKILL still skips this; the beat
        # reaper covers that path.
        mark_analysis_interrupted(db, connection_id)
        raise
    except Exception as e:
        db.rollback()
        if connection_vanished(db, connection_id):
            logger.info(
                "X background analysis aborted: connection %s was removed mid-run",
                connection_id,
            )
            return {"posts_status": "failed", "reason": "connection_removed"}
        logger.exception("X background analysis failed for connection %s", connection_id)
        if capture_analytics:
            analytics_capture(
                distinct_id=user_id,
                event="connection_analysis_failed",
                properties={
                    "platform": "x", "connection_id": str(connection_id),
                    "error": str(e)[:300],
                },
            )
        try:
            conn = db.query(SocialConnection).filter(SocialConnection.id == connection_id).first()
            if conn:
                conn.processing_status = "error"
                set_internal(conn, e)
                db.commit()
        except Exception:
            logger.exception("Failed to save error status for X connection %s", connection_id)
        return {"posts_status": "failed", "reason": "unexpected_error"}
    finally:
        db.close()

async def retry_x_analysis(
    db: Session, user_id: UUID, connection_id: UUID,
    background_tasks: BackgroundTasks,
) -> SocialConnection:
    connection = (
        db.query(SocialConnection)
        .filter(
            SocialConnection.id == connection_id,
            SocialConnection.user_id == user_id,
            SocialConnection.platform == "x",
        )
        .first()
    )
    if not connection:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No X connection found")
    # Legacy OAuth 1.0a connections must reconnect via OAuth 2.0 first.
    require_x_oauth2(connection)
    if not connection.access_token:
        raise with_failure_code(HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No access token available. Please reconnect X.",
            ), failure_codes.AUTH)
    # The welcome wizard's "Try again", and nothing else: this is a recovery
    # path, not a refresh button. Only a run that errored, one that stalled
    # (stopped heartbeating), or one that "succeeded" with an EMPTY archive may
    # be retried — a completed connection that actually holds posts, or one
    # whose run is still alive, gets a 409. Re-running a live one would double
    # the paid fetches and race the row writes; re-running a completed one is
    # what Import in the Data drawer is for, at its own price.
    #
    # The empty archive is why that last clause exists: a brand-new account can
    # land two "complete" pages and zero items (a protected one answers as
    # unavailable, an error ), and the connect run is the
    # ONLY free fetch — without this the one recovery button is a 409 and the
    # paid Import tab the only way to any posts. Zero rows also means nothing to
    # duplicate, so a retry here is idempotent by construction.
    is_stale_run = connection.processing_status == "processing" and (
        connection.updated_at or connection.created_at
    ) < analysis_inflight_cutoff()
    # Function-local: `x_data.read` imports service modules this one is on the
    # import path of. The helper lives there because it is a question about the
    # archive and because this module is over the 500-line cap.
    from app.services.x_data.read import archive_is_empty

    if connection.processing_status == "completed" and archive_is_empty(db, connection.id):
        is_stale_run = True
    if connection.processing_status != "error" and not is_stale_run:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Nothing to retry for this X connection.",
        )
    connection.processing_status = "processing"
    clear_issue(connection)
    connection.processing_stage = "fetching_posts"
    connection.posts_fetched_count = 0
    db.commit()
    db.refresh(connection)
    background_tasks.add_task(run_connect_ingestion_task, user_id, connection.id)
    return connection
