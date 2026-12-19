"""Auto-plug on Threads: a post's likes and its repost, with the user's token.

* likes — ``GET /{media-id}/insights?metric=likes`` (``threads_manage_insights``);
* repost — ``POST /{media-id}/repost`` (``threads_content_publish``),
  https://developers.facebook.com/docs/threads/posts/reposts — answers ``{"id"}``.

Outcomes are codes read from the HTTP status and Meta's error code and subcode
(as ``connectors/threads_delete``), never Meta's prose.
"""

from __future__ import annotations

import logging

import httpx
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.services.plugs import codes

logger = logging.getLogger(__name__)

_TIMEOUT = httpx.Timeout(20.0, connect=10.0)
#: The token is dead (190 invalid/expired, 102 invalid session): reconnect.
_TOKEN_CODES = frozenset({190, 102})
#: The token lacks the permission (10, 200-299): a reconnect asks for it again.
_PERMISSION_CODES = frozenset({10, *range(200, 300)})
#: Graph throttling: app, user, page and rate-limit codes.
_RATE_CODES = frozenset({4, 17, 32, 613})
#: Code 100 with this subcode: the object does not exist.
_GONE_SUBCODE = 33


def _graph_error(resp: httpx.Response) -> tuple[int | None, int | None]:
    try:
        error = resp.json().get("error") or {}
    except (ValueError, AttributeError):
        return None, None
    code, subcode = error.get("code"), error.get("error_subcode")
    return (code if isinstance(code, int) else None, subcode if isinstance(subcode, int) else None)


async def _token(db: Session, connection: SocialConnection, *, reading: bool) -> str:
    def dead() -> Exception:
        return codes.ReadFailed(codes.READ_AUTH, "Threads authorization expired") if reading \
            else codes.ActionFailed(codes.AUTH, "Threads authorization expired")

    if not connection.access_token or (connection.token_status and connection.token_status != "valid"):
        raise dead()
    from app.services.token_refresh import ensure_threads_token_fresh

    if not await ensure_threads_token_fresh(connection, db):
        raise dead()
    token = connection.access_token
    db.commit()  # the refresh may have written the row
    return token


def _mark_expired(db: Session, connection: SocialConnection) -> None:
    connection.token_status = "expired"
    db.commit()


async def read_likes(db: Session, connection: SocialConnection, media_id: str) -> tuple[int, None]:
    """``(likes, None)`` of the Threads post, else ``codes.ReadFailed``."""
    from app.services.connectors.errors import THREADS_API_BASE

    token = await _token(db, connection, reading=True)
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.get(
                f"{THREADS_API_BASE}/{media_id}/insights",
                params={"metric": "likes", "access_token": token},
            )
    except httpx.HTTPError as exc:
        raise codes.ReadFailed(codes.READ_TRANSIENT, f"Threads unreachable: {type(exc).__name__}") from exc
    if resp.status_code != 200:
        code, subcode = _graph_error(resp)
        if resp.status_code == 404 or (code == 100 and subcode == _GONE_SUBCODE):
            raise codes.ReadFailed(codes.READ_GONE, f"Threads answered {resp.status_code} code {code}")
        if code in _TOKEN_CODES or resp.status_code == 401:
            # A like read never marks the connection (``plugs/x_api``'s note): only an action does.
            raise codes.ReadFailed(codes.READ_AUTH, f"Threads answered {resp.status_code} code {code}")
        if code in _PERMISSION_CODES:
            raise codes.ReadFailed(codes.READ_AUTH, f"Threads permission missing (code {code})")
        raise codes.ReadFailed(codes.READ_TRANSIENT, f"Threads answered {resp.status_code} code {code}")
    try:
        rows = resp.json().get("data") or []
    except (ValueError, AttributeError) as exc:
        raise codes.ReadFailed(codes.READ_TRANSIENT, "Threads answered no JSON") from exc
    for row in rows:
        if not isinstance(row, dict) or row.get("name") != "likes":
            continue
        values = row.get("values") or []
        value = values[0].get("value") if values and isinstance(values[0], dict) else None
        if value is None:
            value = (row.get("total_value") or {}).get("value")
        if isinstance(value, int):
            return value, None
    raise codes.ReadFailed(codes.READ_TRANSIENT, "Threads answered no likes")


async def repost(db: Session, connection: SocialConnection, media_id: str) -> str | None:
    """Repost the account's own Threads post: the repost's id."""
    from app.services.connectors.errors import THREADS_API_BASE

    token = await _token(db, connection, reading=False)
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.post(f"{THREADS_API_BASE}/{media_id}/repost", params={"access_token": token})
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        raise codes.ActionFailed(codes.PLATFORM_ERROR, f"Threads unreachable: {type(exc).__name__}", retryable=True) from exc
    except httpx.HTTPError as exc:
        raise codes.ActionFailed(codes.UNCONFIRMED, f"Threads answer lost: {type(exc).__name__}") from exc
    if resp.status_code == 200:
        try:
            repost_id = resp.json().get("id")
        except (ValueError, AttributeError):
            repost_id = None
        if not repost_id:
            raise codes.ActionFailed(codes.UNCONFIRMED, "Threads answered no id")
        return str(repost_id)
    code, subcode = _graph_error(resp)
    if resp.status_code == 429 or code in _RATE_CODES:
        raise codes.ActionFailed(codes.RATE_LIMITED, f"Threads answered {resp.status_code} code {code}", retryable=True)
    if code in _TOKEN_CODES or resp.status_code == 401:
        _mark_expired(db, connection)
        raise codes.ActionFailed(codes.AUTH, f"Threads answered {resp.status_code} code {code}")
    if code in _PERMISSION_CODES:
        raise codes.ActionFailed(codes.AUTH, f"Threads permission missing (code {code})")
    if resp.status_code == 404 or (code == 100 and subcode == _GONE_SUBCODE):
        raise codes.ActionFailed(codes.POST_GONE, f"Threads answered {resp.status_code} code {code}")
    if 400 <= resp.status_code < 500:
        logger.warning("Threads repost refused (%s) for %s: %s", resp.status_code, media_id, resp.text[:300])
        raise codes.ActionFailed(codes.REFUSED, f"Threads answered {resp.status_code} code {code}")
    logger.error("Threads repost failed (%s) for %s: %s", resp.status_code, media_id, resp.text[:300])
    raise codes.ActionFailed(codes.PLATFORM_ERROR, f"Threads answered {resp.status_code} code {code}")
