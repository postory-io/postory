"""X profile refresh and stored Connector Insights detail."""

import logging
from uuid import UUID

import httpx
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.services.x_connector_auth import (
    X_API_BASE,
    XAccountSuspended,
    XTokenRevoked,
    _empty_x_insights,
    _x_problem_type,
)

logger = logging.getLogger(__name__)

# ─── Insights / Detail / Retry ──────────────────────────────────────


async def fetch_x_profile(
    access_token: str, user_id: str, *, raise_suspended: bool = False,
) -> dict | None:
    """Fetch full profile (username, avatar, bio, verified_type) from X API v2
    using the OAuth 2.0 bearer token.

    Raises ``XTokenRevoked`` on 401 (dead user token) so callers can mark the
    connection expired; returns ``None`` for 403 (app-level: caps, suspension,
    permissions — the token may be fine) and other transient failures.

    ``raise_suspended=True`` raises ``XAccountSuspended`` instead when the 403's
    problem ``type`` is X's ``problems/user-suspended`` (the connect run's
    failure words); every other 403 still returns ``None``.
    Opt-in, so the analysis's profile refresh is unchanged.
    """
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(
                f"{X_API_BASE}/users/{user_id}",
                params={"user.fields": "id,name,username,profile_image_url,description,verified_type,subscription_type,public_metrics,protected"},
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if resp.status_code == 401:
                raise XTokenRevoked("X profile fetch unauthorized (status=401)")
            if resp.status_code == 403:
                if raise_suspended and _x_problem_type(resp).endswith("user-suspended"):
                    logger.warning("X profile fetch: account is suspended (403 user-suspended)")
                    raise XAccountSuspended()
                logger.warning(
                    "X profile fetch forbidden (403) — likely app-level cap/permission, "
                    "not flagging token: %s", resp.text,
                )
                return None
            if resp.status_code != 200:
                logger.warning("X profile refresh failed (status=%s): %s", resp.status_code, resp.text)
                return None
            return resp.json().get("data") or None
    except (XTokenRevoked, XAccountSuspended):
        raise
    except Exception:
        logger.exception("Failed to refresh X profile")
        return None


async def get_x_detail(db: Session, user_id: UUID) -> dict:
    connection = (
        db.query(SocialConnection)
        .filter(SocialConnection.user_id == user_id, SocialConnection.platform == "x")
        .first()
    )
    if not connection:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No X connection found")

    profile_insights = _empty_x_insights()
    # Counts come from the DB (persisted on the last refresh); engagement is
    # aggregated from stored posts. No live call — the detail view must not
    # re-bill GET /2/users on every load.
    profile_insights["followers_count"] = connection.followers_count or 0
    profile_insights["following_count"] = connection.following_count or 0
    profile_insights["tweet_count"] = connection.tweet_count or 0
    if connection.last_posts:
        for p in connection.last_posts:
            if p.get("is_repost"):
                continue
            profile_insights["views"] += p.get("views", 0)
            profile_insights["likes"] += p.get("likes", 0)
            profile_insights["replies"] += p.get("replies", 0)
            profile_insights["reposts"] += p.get("reposts", 0)
            profile_insights["quotes"] += p.get("quotes", 0)
    return {"connection": connection, "profile_insights": profile_insights}
