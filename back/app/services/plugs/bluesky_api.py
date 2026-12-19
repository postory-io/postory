"""Auto-plug on Bluesky: a post's likes and its repost.

* likes — the public AppView ``app.bsky.feed.getPosts?uris=…`` → ``likeCount``
  and the post's ``cid`` (no auth; a post missing from the answer is gone);
* repost — ``com.atproto.repo.createRecord`` of an ``app.bsky.feed.repost``
  whose subject is the post's ``{uri, cid}``, through the account's PDS session
  (``bluesky.core._pds_req``: it refreshes once on a 401 and marks a dead grant).
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

import httpx
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.services.plugs import codes

logger = logging.getLogger(__name__)

_TIMEOUT = httpx.Timeout(20.0, connect=10.0)


async def read_likes(db: Session, connection: SocialConnection, uri: str) -> tuple[int, str | None]:
    """``(likeCount, cid)`` of the post at ``uri``, else ``codes.ReadFailed``."""
    from app.services.bluesky.feed import BSKY_PUBLIC_API

    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.get(
                f"{BSKY_PUBLIC_API}/xrpc/app.bsky.feed.getPosts", params={"uris": uri},
            )
    except httpx.HTTPError as exc:
        raise codes.ReadFailed(codes.READ_TRANSIENT, f"Bluesky unreachable: {type(exc).__name__}") from exc
    if resp.status_code != 200:
        raise codes.ReadFailed(codes.READ_TRANSIENT, f"Bluesky answered {resp.status_code}")
    try:
        posts = resp.json().get("posts")
    except (ValueError, AttributeError) as exc:
        raise codes.ReadFailed(codes.READ_TRANSIENT, "Bluesky answered no JSON") from exc
    post = next((p for p in posts or [] if isinstance(p, dict) and p.get("uri") == uri), None)
    if post is None:
        raise codes.ReadFailed(codes.READ_GONE, "Bluesky has no such post")
    likes = post.get("likeCount")
    if not isinstance(likes, int):
        raise codes.ReadFailed(codes.READ_TRANSIENT, "Bluesky answered no likeCount")
    return likes, post.get("cid")


async def repost(db: Session, connection: SocialConnection, uri: str, cid: str | None) -> str | None:
    """Repost the account's own post at ``uri``: the repost record's URI."""
    if not cid:
        raise codes.ActionFailed(codes.PLATFORM_ERROR, "the post's cid is unknown")
    if not connection.access_token or (connection.token_status and connection.token_status != "valid"):
        raise codes.ActionFailed(codes.AUTH, "Bluesky authorization expired")
    from app.services.bluesky.core import _pds_req, pds_refusal
    from app.services.token_refresh import BlueskyTokenRefreshTransient, ensure_bluesky_token_fresh

    try:
        ok = await ensure_bluesky_token_fresh(connection, db)
    except BlueskyTokenRefreshTransient as exc:
        raise codes.ActionFailed(codes.PLATFORM_ERROR, "could not refresh Bluesky authorization", retryable=True) from exc
    if not ok:
        raise codes.ActionFailed(codes.AUTH, "Bluesky authorization expired")
    record = {
        "$type": "app.bsky.feed.repost",
        "subject": {"uri": uri, "cid": cid},
        "createdAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    db.commit()  # no transaction stays open across the PDS call
    try:
        result = await _pds_req(
            connection, db, "POST", "/xrpc/com.atproto.repo.createRecord",
            body={"repo": connection.platform_user_id, "collection": "app.bsky.feed.repost", "record": record},
            finish_prepare=db.commit,
        )
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        raise codes.ActionFailed(codes.PLATFORM_ERROR, f"Bluesky unreachable: {type(exc).__name__}", retryable=True) from exc
    except httpx.HTTPError as exc:
        raise codes.ActionFailed(codes.UNCONFIRMED, f"Bluesky answer lost: {type(exc).__name__}") from exc
    except HTTPException as exc:
        if exc.status_code == 403:
            raise codes.ActionFailed(codes.AUTH, "Bluesky authorization expired") from exc
        upstream, name = pds_refusal(exc)
        if upstream is None and exc.status_code == 503:  # its refresh failed: nothing was sent
            raise codes.ActionFailed(codes.PLATFORM_ERROR, "could not refresh Bluesky authorization", retryable=True) from exc
        if upstream == 429:
            raise codes.ActionFailed(codes.RATE_LIMITED, "Bluesky answered 429", retryable=True) from exc
        if upstream and 400 <= upstream < 500:
            raise codes.ActionFailed(codes.REFUSED, f"Bluesky answered {upstream} {name or ''}".strip()) from exc
        raise codes.ActionFailed(codes.PLATFORM_ERROR, f"Bluesky answered {upstream or exc.status_code}") from exc
    db.commit()
    return (result or {}).get("uri") or None
