"""Public X profile lookup by username, through the official X API."""

import logging

import httpx

from app.config import settings
from app.services.x_connector_auth import X_API_BASE
from app.services.x_connector_author import upgrade_avatar_variant

logger = logging.getLogger(__name__)

_USER_FIELDS = (
    "id,name,username,profile_image_url,description,public_metrics,verified_type,protected,created_at"
)


def _upgrade_profile_image(url: str | None) -> str | None:
    """Swap the `_normal` variant for the full-size `_400x400` avatar (None stays None)."""
    if not url:
        return None
    return upgrade_avatar_variant(url)


async def _token_for(connection_id) -> str | None:
    """A connected account's own token to ask X with, or None (the app bearer then)."""
    if connection_id is None:
        return None
    from app.database import SessionLocal
    from app.models.social_connection import SocialConnection
    from app.services import x_connector_read as read

    db = SessionLocal()
    try:
        connection = db.get(SocialConnection, connection_id)
        if connection is None or connection.platform != "x":
            return None
        try:
            return await read.read_token(connection)
        except read.XReadStop:
            return None
    finally:
        db.close()


async def _fetch_x_user_by_username_official(
    handle: str, *, token: str | None = None
) -> tuple[dict | None, bool]:
    """Resolve a handle against ``GET /2/users/by/username/{handle}``, with an
    account's own token when one is given, else the app bearer.

    Returns ``(profile, authoritative)``: a 200 without data or a 404 is a
    definitive "no such account"; no credential, a network error or any other
    status is a transport failure (``False``).
    """
    token = token or settings.x_bearer_key
    if not token:
        logger.warning("No X token or bearer for the username lookup, skipping it")
        return None, False

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(
                f"{X_API_BASE}/users/by/username/{handle}",
                params={"user.fields": _USER_FIELDS},
                headers={"Authorization": f"Bearer {token}"},
            )
    except httpx.HTTPError as e:
        logger.warning("X user lookup request failed for %s: %s", handle, type(e).__name__)
        return None, False

    if resp.status_code == 404:
        return None, True
    if resp.status_code != 200:
        logger.warning(
            "X user lookup failed (status=%d) for %s: %s",
            resp.status_code, handle, resp.text[:300],
        )
        return None, False

    try:
        data = resp.json().get("data")
    except (ValueError, AttributeError):
        return None, False
    if not isinstance(data, dict) or not data.get("id"):
        return None, True

    metrics = data.get("public_metrics") or {}
    return {
        "rest_id": str(data["id"]),
        "username": data.get("username") or handle,
        "name": data.get("name") or data.get("username") or handle,
        "bio": data.get("description") or "",
        "avatar_url": _upgrade_profile_image(data.get("profile_image_url")),
        "verified_type": data.get("verified_type"),
        "protected": bool(data.get("protected")),
        "followers_count": metrics.get("followers_count"),
        "following_count": metrics.get("following_count"),
        "tweet_count": metrics.get("tweet_count"),
        "created_at": data.get("created_at"),
    }, True


async def fetch_x_user_by_username_status(
    username: str, *, connection_id=None
) -> tuple[dict | None, bool]:
    """Resolve a public X handle to ``(profile, authoritative)``.

    Asked with the token of the account the lookup is for (``connection_id``)
    when there is one, else the app bearer (``X_BEARER_KEY``). ``authoritative``
    is False only when X could not be asked: the handle may well exist. Callers
    that surface "account not found" check it first.
    """
    handle = (username or "").lstrip("@").strip()
    if not handle:
        return None, True
    return await _fetch_x_user_by_username_official(handle, token=await _token_for(connection_id))


async def fetch_x_user_by_username(username: str) -> dict | None:
    """`fetch_x_user_by_username_status` without the authoritative flag —
    ``None`` covers both "no such account" and "couldn't ask"."""
    profile, _ = await fetch_x_user_by_username_status(username)
    return profile
