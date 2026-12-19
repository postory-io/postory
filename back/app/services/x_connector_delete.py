"""Delete one post from X: ``DELETE /2/tweets/:id`` with the user's OAuth 2.0 token.

https://docs.x.com/x-api/posts/delete-post — the ``tweet.write`` scope every
OAuth 2.0 connection already holds. Answers ``deletion.DELETED`` or
``ALREADY_GONE`` (X answers 404 for a post that no longer exists), else raises
``deletion.DeleteFailed`` with a code read from the HTTP status, never X's prose.
"""

from __future__ import annotations

import logging

import httpx
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.services.networks import deletion
from app.services.x_connector_auth import X_API_BASE, x_requires_reauth

logger = logging.getLogger(__name__)


async def delete_from_x(db: Session, connection: SocialConnection, tweet_id: str) -> str:
    if x_requires_reauth(connection) or not connection.access_token:
        raise deletion.DeleteFailed(deletion.AUTH, "X connection must reconnect")
    if connection.token_status and connection.token_status != "valid":
        raise deletion.DeleteFailed(deletion.AUTH, "X authorization expired")

    from app.services.token_refresh import XTokenRefreshTransient, ensure_x_token_fresh

    try:
        token_ok = await ensure_x_token_fresh(connection, db)
    except XTokenRefreshTransient as exc:
        raise deletion.DeleteFailed(deletion.PLATFORM_ERROR, "could not refresh X authorization") from exc
    if not token_ok:
        raise deletion.DeleteFailed(deletion.AUTH, "X authorization expired")
    access_token = connection.access_token
    # The refresh may have written the row: never hold a transaction across the call.
    db.commit()

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.delete(
                f"{X_API_BASE}/tweets/{tweet_id}",
                headers={"Authorization": f"Bearer {access_token}"},
            )
    except httpx.HTTPError as exc:
        raise deletion.DeleteFailed(deletion.PLATFORM_ERROR, f"X unreachable: {type(exc).__name__}") from exc

    if resp.status_code == 404:
        return deletion.ALREADY_GONE
    if resp.status_code == 401:
        connection.token_status = "expired"
        db.commit()
        raise deletion.DeleteFailed(deletion.AUTH, "X answered 401")
    if resp.status_code == 429:
        raise deletion.DeleteFailed(deletion.RATE_LIMITED, "X answered 429")
    if resp.status_code == 403:
        logger.warning("X delete forbidden (403) for tweet %s: %s", tweet_id, resp.text[:300])
        raise deletion.DeleteFailed(deletion.FORBIDDEN, "X answered 403")
    if resp.status_code != 200:
        logger.error("X delete failed (%s) for tweet %s: %s", resp.status_code, tweet_id, resp.text[:300])
        raise deletion.DeleteFailed(deletion.PLATFORM_ERROR, f"X answered {resp.status_code}")
    try:
        deleted = (resp.json().get("data") or {}).get("deleted")
    except ValueError:
        deleted = None
    if deleted is True:
        return deletion.DELETED
    raise deletion.DeleteFailed(deletion.NOT_DELETED, "X answered deleted: false")
