"""Stable public façade for the X connector service.

Implementation is split by responsibility; imports remain here so existing
callers and test monkeypatch seams continue to work.
"""

import logging
from datetime import datetime, timedelta, timezone
from uuid import UUID

import httpx
from fastapi import BackgroundTasks, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services.access import has_write_access
from app.services.connection_processing_issue import clear_issue
from app.services.connection_analysis_reaper import (
    analysis_inflight_cutoff,
    stale_processing_cutoff,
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
from app.services.x_connector_profile import (
    _fetch_x_user_by_username_official,
    _upgrade_profile_image,
    fetch_x_user_by_username,
    fetch_x_user_by_username_status,
)
from app.services.x_connector_publish import publish_to_x
from app.services import publish_failure_codes as failure_codes
from app.services.publish_failure_codes import with_failure_code

logger = logging.getLogger(__name__)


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
