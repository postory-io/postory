"""Facebook Page Graph calls beside publishing: the error map, delete and edit.

A Page connection holds the Page token in ``access_token``
(it never expires) and the Page id in ``platform_user_id``. Every refusal is
read from Meta's ``error.code`` / ``error_subcode`` and the HTTP status, never
from Meta's prose; Meta's own message is only carried into the
detail the user reads. No token is ever logged: Graph error bodies carry none
and request URLs are not logged here.

https://developers.facebook.com/docs/graph-api/guides/error-handling
"""

from __future__ import annotations

import logging
from typing import NoReturn

import httpx
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.services import publish_failure_codes as failure_codes
from app.services.networks import deletion
from app.services.publish_failure_codes import with_failure_code

logger = logging.getLogger(__name__)

#: The permission each kind of write needs (plan "…" 5): a refusal names it.
PERM_POSTS = "pages_manage_posts"
PERM_ENGAGEMENT = "pages_manage_engagement"

#: The token is dead (190 invalid/expired/revoked, 102 invalid session): reconnect.
TOKEN_CODES = frozenset({190, 102})
#: The token lacks a permission (10, 200-299): a reconnect asks for it again.
PERMISSION_CODES = frozenset({10, *range(200, 300)})
#: Graph throttling: app, user, Page and custom rate limits.
RATE_CODES = frozenset({4, 17, 32, 613, 80001})
#: "Temporarily blocked for policies violations" — Meta lifts it after a while.
BLOCKED_CODE = 368
#: Meta's unknown / service errors: worth a retry.
TRANSIENT_CODES = frozenset({1, 2})
#: Code 100 with this subcode: the object does not exist (deleted).
GONE_SUBCODE = 33


def graph_error(response: httpx.Response) -> dict:
    """Meta's ``error`` object of a failed Graph answer ({} when it gave none)."""
    try:
        error = response.json().get("error") or {}
    except (ValueError, AttributeError):
        return {}
    return error if isinstance(error, dict) else {}


def _int(value) -> int | None:
    return value if isinstance(value, int) else None


def error_codes(response: httpx.Response) -> tuple[int | None, int | None]:
    error = graph_error(response)
    return _int(error.get("code")), _int(error.get("error_subcode"))


def mark_page_token_dead(db: Session, connection: SocialConnection, code: int | None) -> None:
    """Record that Meta refused this Page's token for good, so every surface
    (the reconnect alert, the composer's gates) agrees. ``meta_oauth`` owns
    the write; imported at call time."""
    from app.services.connectors.meta_oauth import mark_token_dead

    try:
        mark_token_dead(db, connection, error_code=code)
    except Exception:
        db.rollback()
        logger.error("Failed to mark Facebook connection %s dead", connection.id, exc_info=True)


def raise_graph_error(
    db: Session, connection: SocialConnection, response: httpx.Response, what: str, *, permission: str,
) -> NoReturn:
    """Raise the publisher's exception for a failed Graph write.

    401 ``auth`` (token dead, row marked) · 403 ``auth`` naming the missing
    permission · 429 ``rate_limited`` (throttled, or 368 a temporary block) ·
    502 when Meta is failing (retried) · else 400 ``client_error`` carrying
    Meta's own message (terminal: the same post would be refused again).
    """
    error = graph_error(response)
    code, subcode = _int(error.get("code")), _int(error.get("error_subcode"))
    logger.warning(
        "%s: Facebook answered %s code %s subcode %s (connection %s)",
        what, response.status_code, code, subcode, connection.id,
        extra={"platform": "facebook", "graph_code": code, "graph_subcode": subcode},
    )
    if code in TOKEN_CODES:
        mark_page_token_dead(db, connection, code)
        raise with_failure_code(HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Facebook no longer accepts this Page's connection. Reconnect the Page.",
        ), failure_codes.AUTH)
    if code in PERMISSION_CODES:
        raise with_failure_code(HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Facebook refused: this Page's connection lacks the {permission} permission. "
                "Reconnect the Page and allow it."
            ),
        ), failure_codes.AUTH)
    if code == BLOCKED_CODE:
        raise with_failure_code(HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Facebook has temporarily blocked posting from this Page. Try again later.",
        ), failure_codes.RATE_LIMITED)
    if code in RATE_CODES or response.status_code == 429:
        raise with_failure_code(HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Facebook's posting limit for this Page is reached. Try again later.",
        ), failure_codes.RATE_LIMITED)
    meta_message = error.get("error_user_msg") or error.get("message")
    if response.status_code >= 500 or error.get("is_transient") or code in TRANSIENT_CODES:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"{what}: Facebook is not answering right now. Please retry later.",
        )
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=f"{what}: {meta_message}" if meta_message else what,
    )


def require_page_token(connection: SocialConnection) -> str:
    """The Page token, or 401 ``auth`` when the row has none or is known dead."""
    if not connection.access_token or (connection.token_status and connection.token_status != "valid"):
        raise with_failure_code(HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Facebook no longer accepts this Page's connection. Reconnect the Page.",
        ), failure_codes.AUTH)
    return connection.access_token


async def delete_from_facebook(db: Session, connection: SocialConnection, object_id: str) -> str:
    """``DELETE /{object-id}`` — a Page post, a video or a comment.

    https://developers.facebook.com/docs/graph-api/reference/post#deleting —
    ``pages_manage_posts`` (a comment: ``pages_manage_engagement``). Answers
    ``deletion.DELETED`` or ``ALREADY_GONE``, else ``deletion.DeleteFailed``.
    """
    from app.services.connectors.meta_oauth import FACEBOOK_GRAPH

    if not connection.access_token or (connection.token_status and connection.token_status != "valid"):
        raise deletion.DeleteFailed(deletion.AUTH, "Facebook authorization expired")
    access_token = connection.access_token
    db.commit()  # never hold a transaction across the call
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.delete(f"{FACEBOOK_GRAPH}/{object_id}", params={"access_token": access_token})
    except httpx.HTTPError as exc:
        raise deletion.DeleteFailed(deletion.PLATFORM_ERROR, f"Facebook unreachable: {type(exc).__name__}") from exc

    if resp.status_code == 200:
        try:
            success = resp.json().get("success")
        except (ValueError, AttributeError):
            success = None
        if success is True:
            return deletion.DELETED
        raise deletion.DeleteFailed(deletion.NOT_DELETED, "Facebook answered success: false")

    code, subcode = error_codes(resp)
    if resp.status_code == 404 or (code == 100 and subcode == GONE_SUBCODE):
        return deletion.ALREADY_GONE
    if code in TOKEN_CODES:
        mark_page_token_dead(db, connection, code)
        raise deletion.DeleteFailed(deletion.AUTH, f"Facebook answered {resp.status_code} code {code}")
    if code in PERMISSION_CODES:
        raise deletion.DeleteFailed(deletion.AUTH, f"Facebook permission missing (code {code})")
    if resp.status_code == 429 or code in RATE_CODES or code == BLOCKED_CODE:
        raise deletion.DeleteFailed(deletion.RATE_LIMITED, f"Facebook answered {resp.status_code} code {code}")
    if resp.status_code == 403:
        raise deletion.DeleteFailed(deletion.FORBIDDEN, f"Facebook answered 403 code {code}")
    logger.error("Facebook delete failed (%s) for %s: code %s subcode %s", resp.status_code, object_id, code, subcode)
    raise deletion.DeleteFailed(deletion.PLATFORM_ERROR, f"Facebook answered {resp.status_code} code {code}")


def is_video_id(object_id: str) -> bool:
    """A Page post's id is ``<page>_<post>``; a video's (``/videos``, reels) is
    digits alone — its text is its ``description``, not a ``message``."""
    return "_" not in str(object_id)


async def edit_on_facebook(db: Session, connection: SocialConnection, object_id: str, text: str) -> None:
    """Replace a live post's text: ``POST /{post-id}`` with ``message`` (a
    video: ``description``). https://developers.facebook.com/docs/graph-api/reference/post#updating
    — ``pages_manage_posts``. Raises the same exceptions as a publish."""
    from app.services.connectors.meta_oauth import FACEBOOK_GRAPH

    access_token = require_page_token(connection)
    field = "description" if is_video_id(object_id) else "message"
    db.commit()
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{FACEBOOK_GRAPH}/{object_id}", params={"access_token": access_token}, json={field: text},
            )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Facebook is not answering right now. Please retry later.",
        ) from exc
    if resp.status_code == 200:
        try:
            body = resp.json()
        except ValueError:
            body = {}
        if body.get("success") is not False:
            return
    code, subcode = error_codes(resp)
    if resp.status_code == 404 or (code == 100 and subcode == GONE_SUBCODE):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="This post is no longer on Facebook.",
        )
    raise_graph_error(db, connection, resp, "Facebook refused the edit", permission=PERM_POSTS)
