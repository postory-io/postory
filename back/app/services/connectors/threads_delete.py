"""Delete one post from Threads: ``DELETE /{threads-media-id}`` with the user's token.

https://developers.facebook.com/docs/threads/posts/delete-posts — needs the
``threads_delete`` scope (asked of admins and app reviewers only until Meta's review grants it,
``threads_oauth.threads_scopes``); 100 deletes a day per account. Success is
``{"success": true, "deleted_id": "…"}``. Answers ``deletion.DELETED`` or
``ALREADY_GONE``, else raises ``deletion.DeleteFailed`` with a code read from
the HTTP status and Meta's error code, never Meta's prose.
"""

from __future__ import annotations

import logging

import httpx
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.services.connectors.errors import THREADS_API_BASE
from app.services.networks import deletion

logger = logging.getLogger(__name__)

#: The token is dead (190 invalid/expired, 102 invalid session): reconnect.
_TOKEN_CODES = frozenset({190, 102})
#: The token lacks the permission (10, 200-299): a reconnect asks for it again.
_PERMISSION_CODES = frozenset({10, *range(200, 300)})
#: Graph throttling: app, user, page and rate-limit codes.
_RATE_CODES = frozenset({4, 17, 32, 613})
#: Code 100 with this subcode: "object does not exist" — already deleted.
_GONE_SUBCODE = 33


def _graph_error(resp: httpx.Response) -> tuple[int | None, int | None]:
    """Meta's ``error.code`` and ``error.error_subcode``, or None each."""
    try:
        error = resp.json().get("error") or {}
    except (ValueError, AttributeError):
        return None, None
    code, subcode = error.get("code"), error.get("error_subcode")
    return (code if isinstance(code, int) else None, subcode if isinstance(subcode, int) else None)


async def delete_from_threads(db: Session, connection: SocialConnection, media_id: str) -> str:
    if not str(media_id).isdigit():
        raise deletion.DeleteFailed(deletion.PLATFORM_ERROR, "not a Threads media id")
    if not connection.access_token or (connection.token_status and connection.token_status != "valid"):
        raise deletion.DeleteFailed(deletion.AUTH, "Threads authorization expired")

    from app.services.token_refresh import ensure_threads_token_fresh

    if not await ensure_threads_token_fresh(connection, db):
        raise deletion.DeleteFailed(deletion.AUTH, "Threads authorization expired")
    access_token = connection.access_token
    # The refresh may have written the row: never hold a transaction across the call.
    db.commit()

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.delete(f"{THREADS_API_BASE}/{media_id}", params={"access_token": access_token})
    except httpx.HTTPError as exc:
        raise deletion.DeleteFailed(deletion.PLATFORM_ERROR, f"Threads unreachable: {type(exc).__name__}") from exc

    if resp.status_code == 200:
        try:
            success = resp.json().get("success")
        except (ValueError, AttributeError):
            success = None
        if success is True:
            return deletion.DELETED
        raise deletion.DeleteFailed(deletion.NOT_DELETED, "Threads answered success: false")

    code, subcode = _graph_error(resp)
    if resp.status_code == 404 or (code == 100 and subcode == _GONE_SUBCODE):
        return deletion.ALREADY_GONE
    if code in _TOKEN_CODES or resp.status_code == 401:
        connection.token_status = "expired"
        db.commit()
        raise deletion.DeleteFailed(deletion.AUTH, f"Threads answered {resp.status_code} code {code}")
    if code in _PERMISSION_CODES:
        raise deletion.DeleteFailed(deletion.AUTH, f"Threads permission missing (code {code})")
    if resp.status_code == 429 or code in _RATE_CODES:
        raise deletion.DeleteFailed(deletion.RATE_LIMITED, f"Threads answered {resp.status_code} code {code}")
    if resp.status_code == 403:
        logger.warning("Threads delete forbidden (403) for media %s: %s", media_id, resp.text[:300])
        raise deletion.DeleteFailed(deletion.FORBIDDEN, f"Threads answered 403 code {code}")
    logger.error("Threads delete failed (%s) for media %s: %s", resp.status_code, media_id, resp.text[:300])
    raise deletion.DeleteFailed(deletion.PLATFORM_ERROR, f"Threads answered {resp.status_code} code {code}")
