"""Delete one part of an Instagram delivery.

Part 1 is the media: ``DELETE /{ig-media-id}`` exists on graph.facebook.com
only, with ``instagram_manage_contents`` (Meta's IG Media reference, read
2026-11-21: non-ad posts, stories, reels and whole carousels). An account
connected by Instagram Login cannot delete media (``capability_state`` says
``unsupported`` before this is reached). A later part is a comment:
``DELETE /{ig-comment-id}`` on either host with the comments permission.

Answers ``deletion.DELETED`` or ``ALREADY_GONE``, else raises
``deletion.DeleteFailed`` with a code from the HTTP status and Meta's error
code, never Meta's prose.
"""

from __future__ import annotations

import logging

import httpx
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.services.connectors.instagram_graph import (
    PERMISSION_CODES,
    RATE_CODES,
    auth_variant,
    graph_base,
    graph_error,
)
from app.services.networks import deletion

logger = logging.getLogger(__name__)

#: Code 100 with this subcode: "object does not exist" — already deleted.
_GONE_SUBCODE = 33


async def delete_from_instagram(db: Session, connection: SocialConnection, platform_id: str, *, is_first: bool) -> str:
    from app.services.connectors.meta_oauth import (
        INSTAGRAM_LOGIN,
        META_TERMINAL_OAUTH_CODES,
        mark_token_dead,
    )

    if not str(platform_id).replace("_", "").isdigit():
        raise deletion.DeleteFailed(deletion.PLATFORM_ERROR, "not an Instagram id")
    if is_first and auth_variant(connection) == INSTAGRAM_LOGIN:
        raise deletion.DeleteFailed(deletion.FORBIDDEN, "Instagram Login cannot delete media")
    if not connection.access_token or (connection.token_status and connection.token_status != "valid"):
        raise deletion.DeleteFailed(deletion.AUTH, "Instagram authorization expired")

    from app.services.token_refresh_instagram import ensure_instagram_token_fresh

    if not await ensure_instagram_token_fresh(connection, db):
        raise deletion.DeleteFailed(deletion.AUTH, "Instagram authorization expired")
    base, token = graph_base(connection), connection.access_token
    db.commit()  # never hold a transaction across the call

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.delete(f"{base}/{platform_id}", params={"access_token": token})
    except httpx.HTTPError as exc:
        raise deletion.DeleteFailed(deletion.PLATFORM_ERROR, f"Instagram unreachable: {type(exc).__name__}") from exc

    if resp.status_code == 200:
        try:
            success = resp.json().get("success")
        except (ValueError, AttributeError):
            success = None
        if success is True:
            return deletion.DELETED
        raise deletion.DeleteFailed(deletion.NOT_DELETED, "Instagram answered success: false")

    code, subcode, _transient = graph_error(resp)
    if resp.status_code == 404 or (code == 100 and subcode == _GONE_SUBCODE):
        return deletion.ALREADY_GONE
    if code in META_TERMINAL_OAUTH_CODES or resp.status_code == 401:
        mark_token_dead(db, connection, error_code=code)
        raise deletion.DeleteFailed(deletion.AUTH, f"Instagram answered {resp.status_code} code {code}")
    if code in PERMISSION_CODES:
        raise deletion.DeleteFailed(deletion.AUTH, f"Instagram permission missing (code {code})")
    if code in RATE_CODES or resp.status_code == 429:
        raise deletion.DeleteFailed(deletion.RATE_LIMITED, f"Instagram answered {resp.status_code} code {code}")
    if 400 <= resp.status_code < 500:
        raise deletion.DeleteFailed(deletion.FORBIDDEN, f"Instagram answered {resp.status_code} code {code}/{subcode}")
    raise deletion.DeleteFailed(deletion.PLATFORM_ERROR, f"Instagram answered {resp.status_code} code {code}")
