"""The network side of a run: read the likes, send the reply, send the repost.

Each call raises the ``codes`` exceptions only, so the state machine
(``check.py``) never reads a provider's prose:

* the reply goes through the provider's own reply path — ``publish_part`` with
  ``reply_to`` = part 1, as the first comment does (on Bluesky the provider
  resolves the root and parent refs);
* the repost through the provider's ``repost`` (``networks/*``);
* the likes through this package's per-network reads.

The caller commits before each call: no transaction stays open across one.
"""

from __future__ import annotations

import logging

import httpx
from fastapi import HTTPException

from app.services.plugs import codes

logger = logging.getLogger(__name__)

_AUTH_FAILURES = frozenset({"auth", "x_reauth_required", "reply_permission"})


async def read_likes(db, connection, platform: str, root_post_id: str) -> tuple[int, str | None]:
    """``(likes, cid or None)`` of part 1, else ``codes.ReadFailed``."""
    if platform == "x":
        from app.services.plugs.x_api import read_likes as read
    elif platform == "bluesky":
        from app.services.plugs.bluesky_api import read_likes as read
    elif platform == "threads":
        from app.services.plugs.threads_api import read_likes as read
    else:
        raise codes.ReadFailed(codes.READ_GONE, f"no like read on {platform}")
    return await read(db, connection, root_post_id)


def classify(exc: BaseException) -> codes.ActionFailed:
    """A reply's exception (``publish_part``'s connectors) as an action outcome.

    Retried only when nothing was created: an explicit 429, a connection never
    made, or a token refresh that could not be reached (503 before the send).
    """
    if isinstance(exc, codes.ActionFailed):
        return exc
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)):
        return codes.ActionFailed(codes.PLATFORM_ERROR, type(exc).__name__, retryable=True)
    if isinstance(exc, httpx.HTTPError):
        return codes.ActionFailed(codes.UNCONFIRMED, type(exc).__name__)
    if isinstance(exc, HTTPException):
        detail = str(exc.detail)[:500]
        if exc.status_code == 429:
            return codes.ActionFailed(codes.RATE_LIMITED, detail, retryable=True)
        if getattr(exc, "failure_code", None) in _AUTH_FAILURES or exc.status_code in (401, 403):
            return codes.ActionFailed(codes.AUTH, detail)
        if exc.status_code == 503:
            return codes.ActionFailed(codes.PLATFORM_ERROR, detail, retryable=True)
        if 400 <= exc.status_code < 500:
            return codes.ActionFailed(codes.REFUSED, detail)
        return codes.ActionFailed(codes.PLATFORM_ERROR, detail)
    logger.error("Auto-plug action failed unexpectedly", exc_info=exc)
    return codes.ActionFailed(codes.PLATFORM_ERROR, type(exc).__name__)


async def send_reply(db, *, platform: str, user_id, connection_id, root_post_id: str, text: str) -> tuple[str, str | None]:
    """``(the reply's id, its permalink)``, else ``codes.ActionFailed``."""
    from app.services.publish.delivery import publish_part

    try:
        result = await publish_part(
            db, platform=platform, user_id=user_id, connection_id=connection_id, text=text,
            post_id=None, media_ids=[], reply_to=root_post_id, is_first=False,
            finish_prepare=db.commit,
        )
    except Exception as exc:  # noqa: BLE001 — every outcome is classified
        raise classify(exc) from exc
    reply_id = str(result.get("thread_id") or result.get("tweet_id") or result.get("post_id") or result.get("id") or "")
    if not reply_id:
        raise codes.ActionFailed(codes.UNCONFIRMED, "the network answered no id")
    return reply_id, result.get("permalink") or None


async def send_repost(db, connection, *, platform: str, root_post_id: str, cid: str | None) -> str | None:
    """The repost's id (None when the network gives none), else ``codes.ActionFailed``."""
    from app.services.networks.registry import get_provider

    try:
        return await get_provider(platform).repost(db, connection, root_post_id, cid=cid)
    except Exception as exc:  # noqa: BLE001 — every outcome is classified
        raise classify(exc) from exc
