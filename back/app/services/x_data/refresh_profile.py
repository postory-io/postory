"""The profile half of a refresh: name, avatar, bio and the follower COUNT.

A refresh brings the account's profile with its follower count — a number,
never a list — and writes the day row through
``metric_days.record_followers``, the one setter of audience counts.

* **X** — the profile rides free on the posts walk's first page (the page's
  author object, ``profile.apply_timeline_profile``); nothing to fetch here.
* **Threads** — ``GET /me`` (name, avatar, bio) and ``threads_insights``
  (``followers_count``): two free Graph calls.
* **Bluesky** — the public ``getProfile`` (name, avatar, bio, counts).
* **Instagram / Facebook Page** — one Graph call each (``profile_meta``).

:func:`read_profile` answers ``fresh`` (read and written), ``missing`` (X: the
walk's pages carried no own-author object — an account that only reposts),
``failed`` or ``token_expired``. A refresh charges only when this is not
``failed``/``token_expired`` and the posts landed (``execute._execute``).
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from .metric_days import record_followers

logger = logging.getLogger(__name__)

FRESH = "fresh"
MISSING = "missing"
FAILED = "failed"
TOKEN_EXPIRED = "token_expired"


async def read_profile(db: Session, connection, posts_outcome) -> str:
    """Read and store the account's profile and follower count. Never raises."""
    platform = connection.platform
    if platform == "x":
        return FRESH if (posts_outcome.details or {}).get("profile") else MISSING
    # No transaction across the provider call (backend.md): plain locals, then
    # end the read before awaiting.
    token, user_id, handle = (
        connection.access_token, connection.platform_user_id, connection.platform_username,
    )
    db.commit()
    try:
        if platform == "threads":
            return await _threads(db, connection, token, user_id)
        if platform == "bluesky":
            return await _bluesky(db, connection, user_id or handle)
        if platform == "tiktok":
            import httpx
            from app.services.connectors import tiktok

            scopes = (connection.granted_scopes or "").split()
            db.commit()
            async with httpx.AsyncClient(timeout=15) as client:
                body = await tiktok.profile(client, token, scopes)
            tiktok.apply_profile(connection, body)
            db.commit()
            return FRESH
        if platform == "pinterest":
            import httpx
            from app.services.connectors import pinterest

            async with httpx.AsyncClient(timeout=15) as client:
                body = await pinterest.profile(client, token)
            pinterest.apply_profile(connection, body)
            db.commit()
            return FRESH
        if platform == "instagram":
            from . import profile_meta

            return await profile_meta.read_instagram(db, connection, token, user_id)
        if platform == "facebook":
            from . import profile_meta

            return await profile_meta.read_facebook(db, connection, token, user_id)
    except Exception:
        db.rollback()
        logger.error(
            "x_data: profile read failed for %s connection %s", platform, connection.id,
            exc_info=True, extra={"failure_kind": "x_data_profile", "platform": platform},
        )
        return FAILED
    return FAILED


async def _threads(db: Session, connection, token, user_id) -> str:
    from app.services.connectors.errors import ThreadsTokenExpired
    from app.services.connectors.threads_fetch import fetch_threads_followers_count
    from app.services.profile_refresh import _refresh_threads

    # /me answers name, avatar and bio; a failure there leaves them as stored.
    await _refresh_threads(connection)
    try:
        followers = await fetch_threads_followers_count(token, user_id)
    except ThreadsTokenExpired:
        connection.token_status = "expired"
        db.commit()
        return TOKEN_EXPIRED
    if followers is None:
        db.commit()
        return FAILED
    now = datetime.now(timezone.utc)
    record_followers(connection, followers, now)
    connection.profile_refreshed_at = now
    db.commit()
    return FRESH


async def _bluesky(db: Session, connection, actor) -> str:
    from app.services.bluesky.feed import fetch_bluesky_profile_snapshot

    snapshot = await fetch_bluesky_profile_snapshot(actor)
    if snapshot.status != "complete":
        return FAILED
    profile = snapshot.profile or {}
    connection.platform_username = profile.get("handle") or connection.platform_username
    connection.platform_display_name = profile.get("displayName") or connection.platform_display_name
    connection.platform_avatar_url = profile.get("avatar") or connection.platform_avatar_url
    if profile.get("description") is not None:
        connection.bio = profile.get("description")
    now = datetime.now(timezone.utc)
    connection.profile_refreshed_at = now
    record_followers(
        connection, profile.get("followersCount"), now,
        following=profile.get("followsCount"), posts=profile.get("postsCount"),
    )
    db.commit()
    return FRESH
