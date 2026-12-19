"""Auto-plug on X: a post's likes and its repost, with the user's OAuth 2.0 token.

* likes — ``GET /2/tweets/:id?tweet.fields=public_metrics`` →
  ``public_metrics.like_count`` (https://docs.x.com/x-api/posts/post-lookup-by-post-id);
* repost — ``POST /2/users/:id/retweets`` ``{"tweet_id"}`` (``tweet.write``,
  which every OAuth 2.0 connection holds).

The token and its refresh are publishing's (``ensure_x_token_fresh``, as
``x_connector_delete`` does); no transaction stays open across a call.
Outcomes are codes read from the HTTP status and X's problem type, never X's prose.

A like read never changes the connection: it runs every few minutes in the
background, and X's answer about one tweet (its 401 included) is no proof the
account's grant is dead — marking it would fail the user's scheduled posts.
Only the repost, an action right after a fresh token, marks a 401.
"""

from __future__ import annotations

import logging

import httpx
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.services.plugs import codes

logger = logging.getLogger(__name__)

_TIMEOUT = httpx.Timeout(20.0, connect=10.0)
#: X's problem types for a tweet that is gone or no longer the account's to read
#: (``type`` is ``https://api.x.com/2/problems/…``, formerly api.twitter.com).
_GONE_PROBLEMS = ("/2/problems/resource-not-found", "/2/problems/not-authorized-for-resource")


def _gone(body) -> bool:
    """X's ``errors`` say the tweet is not found or not authorized for this account."""
    errors = body.get("errors") if isinstance(body, dict) else None
    return any(
        isinstance(e, dict) and isinstance(e.get("type"), str) and e["type"].endswith(_GONE_PROBLEMS)
        for e in errors or []
    )


def _json(resp: httpx.Response):
    try:
        return resp.json()
    except ValueError:
        return None


async def _token(db: Session, connection: SocialConnection, *, reading: bool) -> str:
    """A fresh access token, else a ``ReadFailed`` (reading) or ``ActionFailed``."""
    from app.services.token_refresh import XTokenRefreshTransient, ensure_x_token_fresh
    from app.services.x_connector_auth import x_requires_reauth

    def dead() -> Exception:
        return codes.ReadFailed(codes.READ_AUTH, "X authorization expired") if reading \
            else codes.ActionFailed(codes.AUTH, "X authorization expired")

    if x_requires_reauth(connection) or not connection.access_token:
        raise dead()
    if connection.token_status and connection.token_status != "valid":
        raise dead()
    try:
        ok = await ensure_x_token_fresh(connection, db)
    except XTokenRefreshTransient as exc:
        if reading:
            raise codes.ReadFailed(codes.READ_TRANSIENT, "could not refresh X authorization") from exc
        raise codes.ActionFailed(codes.PLATFORM_ERROR, "could not refresh X authorization", retryable=True) from exc
    if not ok:
        raise dead()
    token = connection.access_token
    db.commit()  # the refresh may have written the row
    return token


def _mark_expired(db: Session, connection: SocialConnection) -> None:
    connection.token_status = "expired"
    db.commit()


async def read_likes(db: Session, connection: SocialConnection, tweet_id: str) -> tuple[int, None]:
    """``(like_count, None)`` of the tweet, else ``codes.ReadFailed``."""
    token = await _token(db, connection, reading=True)
    from app.services.x_connector_auth import X_API_BASE

    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.get(
                f"{X_API_BASE}/tweets/{tweet_id}",
                params={"tweet.fields": "public_metrics"},
                headers={"Authorization": f"Bearer {token}"},
            )
    except httpx.HTTPError as exc:
        raise codes.ReadFailed(codes.READ_TRANSIENT, f"X unreachable: {type(exc).__name__}") from exc
    body = _json(resp)
    if resp.status_code == 404 or _gone(body):
        raise codes.ReadFailed(codes.READ_GONE, f"X answered {resp.status_code}: the tweet is gone")
    if resp.status_code == 401:  # never marks the connection (the module's note)
        raise codes.ReadFailed(codes.READ_AUTH, "X answered 401")
    if resp.status_code != 200:
        raise codes.ReadFailed(codes.READ_TRANSIENT, f"X answered {resp.status_code}")
    if body is None:
        raise codes.ReadFailed(codes.READ_TRANSIENT, "X answered no JSON")
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict):
        raise codes.ReadFailed(codes.READ_TRANSIENT, "X answered no data")
    likes = (data.get("public_metrics") or {}).get("like_count")
    if not isinstance(likes, int):
        raise codes.ReadFailed(codes.READ_TRANSIENT, "X answered no like_count")
    return likes, None


async def repost(db: Session, connection: SocialConnection, tweet_id: str) -> str | None:
    """Retweet ``tweet_id`` as the account; X gives no id for it (None)."""
    token = await _token(db, connection, reading=False)
    from app.services.x_connector_auth import X_API_BASE

    user_id = connection.platform_user_id
    if not user_id:
        raise codes.ActionFailed(codes.AUTH, "X connection has no user id")
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.post(
                f"{X_API_BASE}/users/{user_id}/retweets",
                json={"tweet_id": str(tweet_id)},
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            )
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        raise codes.ActionFailed(codes.PLATFORM_ERROR, f"X unreachable: {type(exc).__name__}", retryable=True) from exc
    except httpx.HTTPError as exc:
        raise codes.ActionFailed(codes.UNCONFIRMED, f"X answer lost: {type(exc).__name__}") from exc
    if resp.status_code == 429:
        raise codes.ActionFailed(codes.RATE_LIMITED, "X answered 429", retryable=True)
    if resp.status_code == 401:
        _mark_expired(db, connection)
        raise codes.ActionFailed(codes.AUTH, "X answered 401")
    if 400 <= resp.status_code < 500:
        logger.warning("X repost refused (%s) for tweet %s: %s", resp.status_code, tweet_id, resp.text[:300])
        raise codes.ActionFailed(codes.REFUSED, f"X answered {resp.status_code}")
    if resp.status_code != 200:
        logger.error("X repost failed (%s) for tweet %s: %s", resp.status_code, tweet_id, resp.text[:300])
        raise codes.ActionFailed(codes.PLATFORM_ERROR, f"X answered {resp.status_code}")
    try:
        data = resp.json().get("data") or {}
    except (ValueError, AttributeError):
        data = {}
    if data.get("retweeted") is False:
        raise codes.ActionFailed(codes.REFUSED, "X answered retweeted: false")
    if data.get("retweeted") is not True:
        raise codes.ActionFailed(codes.UNCONFIRMED, "X answered no retweeted")
    rest_id = data.get("rest_id")
    return str(rest_id) if rest_id else None
