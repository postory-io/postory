"""Periodic refresh of social-connection profile metadata.

Avatar URLs from Meta (Threads, Instagram, Facebook Pages) and LinkedIn go stale
on a different schedule than OAuth tokens:
  - Meta CDN URLs carry a signed expiry (`oe=`) ~4.4 days after they are read,
    so a Meta avatar is due when its own link is about to die
  - LinkedIn `media.licdn.com` URLs are also signed and rotate

token_refresh.py keeps the access tokens alive; this module keeps the *profile*
data (avatar, display name, bio, follower count) fresh so the UI doesn't show
broken images or stale numbers.

Scope is deliberately narrow to avoid wasted (and, for X, *billable*) API calls:
  - **X is NOT swept.** X OAuth 1.0a tokens never expire and X profile-image
    URLs don't time-expire, so there's nothing to keep alive on a schedule.
    Every X `GET /2/users` is billed, so X profile/counts are refreshed only on
    connect, analyzer runs (~30d), and manual refresh — never here. A
    revoked X token is still caught on those paths (the connect run in
    x_data/never_posted.py → XTokenRevoked, and publish 401).
  - Only **Threads/Instagram/Facebook Pages/LinkedIn** are swept (their calls are
    free), at most once per `_PLATFORM_CADENCE_DAYS` (a Meta avatar: when its link
    is about to expire), and only for connections whose owner is active
    (`_active_connections`) — idle accounts don't burn calls.
"""

import logging
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import func, or_
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session, object_session

from app.config import settings
from app.database import SessionLocal
from app.models.post import Post
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services.access import connection_maintenance_eligible

logger = logging.getLogger(__name__)

THREADS_ME_URL = "https://graph.threads.net/v1.0/me"
LINKEDIN_USERINFO_URL = "https://api.linkedin.com/v2/userinfo"

# Per-connection refresh cadence, via `profile_refreshed_at`. LinkedIn: monthly.
# Meta networks: monthly only when the avatar link carries no expiry; a signed
# (`oe=`) avatar is re-read once its link dies within `AVATAR_EXPIRY_MARGIN` (it
# lives ~4.4 days, so the daily sweep re-reads it about every 4 days).
_PLATFORM_CADENCE_DAYS = {"threads": 30, "instagram": 30, "facebook": 30, "linkedin": 30}
AVATAR_EXPIRY_MARGIN = timedelta(hours=24)


def _mark_dead_threads_token(conn: SocialConnection, response: httpx.Response) -> None:
    """A token Meta refused for good (190/102) goes ``revoked``, as an Instagram or Page
    one does, so its owner is asked to reconnect; any other refusal changes nothing."""
    from app.services.connectors.meta_oauth import mark_token_dead, oauth_error_code
    from app.services.token_refresh_long_lived import THREADS_TERMINAL_OAUTH_CODES

    error_code = oauth_error_code(response)
    if error_code in THREADS_TERMINAL_OAUTH_CODES:
        mark_token_dead(object_session(conn), conn, error_code=error_code)


async def _refresh_threads(conn: SocialConnection) -> bool:
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.get(
                THREADS_ME_URL,
                params={
                    "fields": "id,username,name,threads_profile_picture_url,threads_biography,is_verified",
                    "access_token": conn.access_token,
                },
            )
        if r.status_code != 200:
            logger.warning(
                "Threads profile refresh failed for %s: status=%d body=%s",
                conn.id, r.status_code, r.text[:200],
            )
            _mark_dead_threads_token(conn, r)
            return False
        p = r.json()
        if p.get("threads_profile_picture_url"):
            conn.platform_avatar_url = p["threads_profile_picture_url"]
        if p.get("username"):
            conn.platform_username = p["username"]
        if p.get("name"):
            conn.platform_display_name = p["name"]
        if "threads_biography" in p:
            conn.bio = p.get("threads_biography")
        return True
    except Exception:
        logger.exception("Threads profile refresh error for %s", conn.id)
        return False


async def _refresh_linkedin(conn: SocialConnection) -> bool:
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.get(
                LINKEDIN_USERINFO_URL,
                headers={"Authorization": f"Bearer {conn.access_token}"},
            )
        if r.status_code != 200:
            logger.warning(
                "LinkedIn profile refresh failed for %s: status=%d body=%s",
                conn.id, r.status_code, r.text[:200],
            )
            if r.status_code == 401:  # the token itself is refused, as in linkedin_delete
                conn.token_status = "expired"
                object_session(conn).commit()
            return False
        p = r.json()
        if p.get("picture"):
            conn.platform_avatar_url = p["picture"]
        # LinkedIn's connect flow stores `name` into platform_username.
        if p.get("name"):
            conn.platform_username = p["name"]
        return True
    except Exception:
        logger.exception("LinkedIn profile refresh error for %s", conn.id)
        return False


async def _refresh_meta(conn: SocialConnection) -> bool:
    """Instagram or a Facebook Page: the one profile read a channel refresh uses
    (one free Graph call; it stores the row, and marks a dead token)."""
    from app.services.x_data.refresh_profile import FRESH, read_profile

    return await read_profile(object_session(conn), conn, None) == FRESH


_REFRESHERS = {
    "threads": _refresh_threads,
    "instagram": _refresh_meta,
    "facebook": _refresh_meta,
    "linkedin": _refresh_linkedin,
}


def _within_cadence(conn: SocialConnection, now: datetime) -> bool:
    """True when ``conn`` was refreshed recently enough to skip this sweep.

    An avatar with a signed (Meta) expiry is due when that link dies within
    `AVATAR_EXPIRY_MARGIN` (or has died): it lives only ~4.4 days. Otherwise a
    connection with no recorded ``profile_refreshed_at`` (never refreshed, or
    pre-dating this column) is always due. Platforms without a configured
    cadence are never skipped on this basis.
    """
    from app.services.x_data.threads_media import expires_at

    avatar_expiry = expires_at(conn.platform_avatar_url)
    if avatar_expiry is not None:
        return avatar_expiry > now + AVATAR_EXPIRY_MARGIN
    cadence = _PLATFORM_CADENCE_DAYS.get(conn.platform)
    if not cadence or conn.profile_refreshed_at is None:
        return False
    return conn.profile_refreshed_at > now - timedelta(days=cadence)


def _active_connections(db: Session, now: datetime) -> list[tuple[SocialConnection, User]]:
    """Live connections of the swept networks whose owner may be looking at them.

    A sign-in lasts ``access_token_expire_days``, so that is how far back a login
    still means a person in the app. ``last_login_at`` moves only on a sign-in,
    never on use: it is empty on older Google sign-ups (their sign-up counts), and
    someone who works through an AI app or the API never signs in at all (a post
    made counts).
    """
    cutoff = now - timedelta(days=settings.access_token_expire_days)
    made_a_post = db.query(Post.id).filter(Post.user_id == User.id, Post.created_at >= cutoff).exists()
    return (
        db.query(SocialConnection, User)
        .join(User, User.id == SocialConnection.user_id)
        .filter(
            SocialConnection.platform.in_(tuple(_REFRESHERS.keys())),
            SocialConnection.access_token.isnot(None),
            or_(
                SocialConnection.token_status.is_(None),
                SocialConnection.token_status == "valid",
            ),
            or_(func.coalesce(User.last_login_at, User.created_at) >= cutoff, made_a_post),
        )
        .all()
    )


async def refresh_all_profiles() -> bool:
    """One sweep: refresh Meta/LinkedIn profile metadata for connections of
    active users, at most once per platform cadence.

    Per-connection commits so a single platform failure doesn't roll back the
    rest. Skips dead connections (refresh_failed/expired) — those need user
    reconnect anyway. X is intentionally excluded (see module docstring).

    Returns False when the sweep never got off the ground (transient DB error),
    so the caller can release its debounce claim and retry instead of treating
    the window as spent.
    """
    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        conns = _active_connections(db, now)
        refreshed = 0
        skipped_cadence = 0
        for conn, user in conns:
            fn = _REFRESHERS.get(conn.platform)
            if not fn:
                continue
            # Per-connection cadence: skip if we refreshed it recently enough.
            if _within_cadence(conn, now):
                skipped_cadence += 1
                continue
            db.refresh(user)
            if not connection_maintenance_eligible(user):
                continue
            try:
                ok = await fn(conn)
            except Exception:
                logger.exception("Unhandled profile-refresh error for %s", conn.id)
                db.rollback()
                continue
            if ok:
                refreshed += 1
                conn.profile_refreshed_at = datetime.now(timezone.utc)
                try:
                    db.commit()
                except Exception:
                    logger.exception("Commit failed after profile refresh for %s", conn.id)
                    db.rollback()
        logger.info(
            "Profile refresh sweep: %d/%d connections refreshed (%d skipped by cadence)",
            refreshed, len(conns), skipped_cadence,
        )
        return True
    except (ProgrammingError, OperationalError) as e:
        # This sweep fires the instant `back` boots. During a deploy the new
        # image can boot a beat before its Alembic migration runs (`up -d` before
        # `alembic upgrade`), so the ORM SELECT
        # above hits a column the schema doesn't have yet (UndefinedColumn) —
        # or a momentary DB blip. Neither is actionable: warn instead of
        # logger.exception so this deploy-window transient stays out of error
        # tracking, and report False so the caller frees the sweep claim.
        # Mirrors the same guard in token_refresh.refresh_expiring_tokens.
        logger.warning(
            "refresh_all_profiles skipped this pass — transient DB error, "
            "likely a mid-deploy schema mismatch that self-heals: %s", e,
        )
        db.rollback()
        return False
    finally:
        db.close()
