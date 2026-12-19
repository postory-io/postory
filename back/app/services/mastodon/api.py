"""An account's calls to its Mastodon server, and what each answer means.

The server is the connection's own (``platform_auth_meta.instance``). What an
error answer means is read from its HTTP status, never its words:

* 401 — the token is gone (the user revoked Postory, or the server dropped the
  app; Mastodon tokens never expire): the row is marked ``revoked`` — only
  while the token the call sent is still the stored one — so Channels, the
  reconnect alert (``connection_auth_alerts``) and the next Schedule see it;
* 403 — the account may not do this (suspended, limited, or a scope missing);
* 429 — the server's rate limit; 5xx or no answer — retried later;
* any other 4xx — the server refused this post (its ``error`` shown as given).
"""

from __future__ import annotations

import html
import json
import logging
import re
from typing import Any, NoReturn

import httpx
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.services import publish_failure_codes as failure_codes
from app.services.publish_failure_codes import with_failure_code

logger = logging.getLogger(__name__)

_TERMINAL_TOKEN = frozenset({"expired", "revoked", "refresh_failed"})


def plain_text(markup: str | None) -> str:
    """A Mastodon HTML field (a bio, a status) as plain text: paragraphs and
    line breaks kept, tags dropped, entities decoded."""
    if not markup:
        return ""
    text = re.sub(r"<br\s*/?>", "\n", markup, flags=re.I)
    text = re.sub(r"</p>\s*<p[^>]*>", "\n\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    return html.unescape(text).strip()


def meta(connection: SocialConnection) -> dict[str, Any]:
    try:
        value = json.loads(connection.platform_auth_meta or "{}")
    except (TypeError, ValueError):
        value = {}
    return value if isinstance(value, dict) else {}


def host_of(connection: SocialConnection) -> str:
    """The connection's server; its platform user id (``<id>@<host>``) when the meta lacks it."""
    host = meta(connection).get("instance") or (connection.platform_user_id or "").rpartition("@")[2]
    if not host:
        raise reconnect_required()
    return host


def account_id_of(connection: SocialConnection) -> str:
    return str(meta(connection).get("account_id") or (connection.platform_user_id or "").partition("@")[0])


def reconnect_required() -> HTTPException:
    return with_failure_code(HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Mastodon no longer accepts this account's connection. Reconnect Mastodon.",
    ), failure_codes.AUTH)


def require_token(connection: SocialConnection) -> str:
    """The stored token, or 401 ``auth`` when there is none or it is known dead."""
    if not connection.access_token or connection.token_status in _TERMINAL_TOKEN:
        raise reconnect_required()
    return connection.access_token


def mark_revoked(db: Session, connection: SocialConnection, token: str) -> None:
    """Mark the row ``revoked`` — only while ``token`` is still the stored one
    (a reconnect meanwhile keeps the new grant valid)."""
    db.refresh(connection, with_for_update=True)
    if connection.access_token == token and connection.token_status != "revoked":
        connection.token_status = "revoked"
        logger.info("Mastodon: connection %s marked revoked (401)", connection.id)
    db.commit()


def server_error_text(response: httpx.Response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    text = body.get("error") if isinstance(body, dict) else None
    return str(text)[:300] if text else None


def raise_for(db: Session, connection: SocialConnection, token: str, response: httpx.Response, what: str) -> NoReturn:
    """The publisher's exception for a failed Mastodon call (module docstring)."""
    code = response.status_code
    said = server_error_text(response)
    logger.warning("%s: Mastodon answered %s (connection %s)", what, code, connection.id,
                   extra={"platform": "mastodon", "status_code": code})
    if code == 401:
        mark_revoked(db, connection, token)
        raise reconnect_required()
    if code == 403:
        raise with_failure_code(HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"{what}: Mastodon does not allow this account to post right now ({said})." if said
            else f"{what}: Mastodon does not allow this account to post right now.",
        ), failure_codes.ACCOUNT_RESTRICTED)
    if code == 429:
        raise with_failure_code(HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Mastodon's rate limit for this account is reached. Try again later.",
        ), failure_codes.RATE_LIMITED)
    if code >= 500:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"{what}: the Mastodon server is not answering right now. Please retry later.",
        )
    raise with_failure_code(HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=f"{what}: {said}" if said else what,
    ), failure_codes.CLIENT_ERROR)


def unreachable(what: str) -> HTTPException:
    """No answer (a timeout, a dropped connection): unknown, retried later."""
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail=f"{what}: the Mastodon server is not answering right now. Please retry later.",
    )
