"""Bluesky connector core: config, session meta, and the authed PDS request.

Shared low-level helpers used across the Bluesky connect / feed / publish /
analysis modules. Token-refresh imports stay local so the higher-level modules
can share it without an import cycle.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlparse, urlunparse

from authlib.jose import JsonWebKey
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.config import settings
from app.models.social_connection import SocialConnection
from app.services.bluesky import oauth
from app.services import publish_failure_codes as failure_codes
from app.services.publish_failure_codes import with_failure_code

logger = logging.getLogger(__name__)

OAUTH_SCOPE = "atproto transition:generic"


_LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")


def is_loopback_client() -> bool:
    """True when Bluesky runs as the atproto loopback (public) client.

    An empty client id, or one on a localhost host: an auth server cannot fetch
    metadata from a loopback URL, so such an id is never a confidential client.
    https://atproto.com/specs/oauth#localhost-client-development
    """
    client_id = settings.bluesky_client_id
    return not client_id or urlparse(client_id).hostname in _LOOPBACK_HOSTS


def _client_secret_jwk() -> JsonWebKey | None:
    """The private_key_jwt signing key; None for the loopback public client."""
    if is_loopback_client():
        return None
    raw = settings.bluesky_client_secret_jwk
    if not raw:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Bluesky connection is not configured (missing client secret JWK).",
        )
    return JsonWebKey.import_key(json.loads(raw))


def _loopback_redirect() -> str:
    """The configured callback on http://127.0.0.1, port and path kept.

    atproto forbids "localhost" in a loopback redirect_uri. A non-loopback
    configured redirect (the prod default) keeps its path on the front origin.
    """
    configured = urlparse(settings.bluesky_redirect_uri)
    source = configured
    if configured.hostname not in _LOOPBACK_HOSTS:
        source = urlparse(settings.frontend_url)._replace(path=configured.path)
    netloc = "127.0.0.1" + (f":{source.port}" if source.port else "")
    return urlunparse(("http", netloc, source.path, "", source.query, ""))


def _client_id_and_redirect() -> tuple[str, str]:
    """Return (client_id, redirect_uri); the loopback client builds both."""
    if not is_loopback_client():
        return settings.bluesky_client_id, settings.bluesky_redirect_uri
    redirect_uri = _loopback_redirect()
    client_id = "http://localhost?" + urlencode(
        {"redirect_uri": redirect_uri, "scope": OAUTH_SCOPE}
    )
    return client_id, redirect_uri


def _dump_auth_meta(meta: dict) -> str:
    return json.dumps(meta)


def _load_auth_meta(connection: SocialConnection) -> dict:
    raw = connection.platform_auth_meta
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return {}


def _session_user(connection: SocialConnection) -> dict:
    meta = _load_auth_meta(connection)
    return {
        "did": connection.platform_user_id,
        "handle": connection.platform_username,
        "pds_url": meta.get("pds_url"),
        "authserver_iss": meta.get("authserver_iss"),
        "access_token": connection.access_token,
        "refresh_token": connection.refresh_token,
        "dpop_private_jwk": meta.get("dpop_private_jwk"),
        "dpop_authserver_nonce": meta.get("dpop_authserver_nonce") or "",
        "dpop_pds_nonce": meta.get("dpop_pds_nonce") or "",
    }


def _persist_session(connection: SocialConnection, user: dict, *, access_token: str | None = None,
                     refresh_token: str | None = None, expires_in: int | None = None) -> None:
    meta = _load_auth_meta(connection)
    # Keys not listed (``client_id``, the issuing OAuth client) are kept as stored.
    for key in ("pds_url", "authserver_iss", "dpop_private_jwk",
                "dpop_authserver_nonce", "dpop_pds_nonce"):
        if user.get(key) is not None:
            meta[key] = user[key]
    connection.platform_auth_meta = _dump_auth_meta(meta)
    if access_token is not None:
        connection.access_token = access_token
    if refresh_token is not None:
        connection.refresh_token = refresh_token
    if expires_in is not None:
        connection.token_expires_at = datetime.now(timezone.utc) + timedelta(seconds=expires_in)
    connection.token_status = "valid"


def grapheme_len(text: str) -> int:
    try:
        import regex
        return len(regex.findall(r"\X", text))
    except Exception:
        return len(text)


def post_url(handle: str, uri: str) -> str:
    # at://did:.../app.bsky.feed.post/rkey
    rkey = uri.rsplit("/", 1)[-1] if uri else ""
    return f"https://bsky.app/profile/{handle}/post/{rkey}"


#: The XRPC error name a PDS answers (HTTP 400) when ``getRecord`` names a
#: record that does not exist — deleted, or never there.
RECORD_NOT_FOUND = "RecordNotFound"


def pds_refusal(exc) -> tuple[int | None, str | None]:
    """``(the PDS's HTTP status, its XRPC error name)`` that ``_pds_req`` put on
    the 502 it raised for a refusal it does not classify itself, else
    ``(None, None)``. A fact the provider gives as a code, never its message."""
    return getattr(exc, "upstream_status", None), getattr(exc, "xrpc_error", None)


def _xrpc_error(resp) -> str | None:
    """The ``error`` name of an XRPC error body, or None."""
    try:
        body = resp.json()
    except ValueError:
        return None
    name = body.get("error") if isinstance(body, dict) else None
    return name if isinstance(name, str) else None


async def _pds_req(
    connection: SocialConnection,
    db: Session,
    method: str,
    path: str,
    *,
    body: dict | None = None,
    params: dict | None = None,
    finish_prepare: Callable[[], None] | None = None,
) -> dict:
    """Authenticated XRPC call; refresh and retry once after a PDS 401."""

    async def _request():
        user = _session_user(connection)
        pds = (user.get("pds_url") or "").rstrip("/")
        if not pds:
            raise with_failure_code(HTTPException(
                    status_code=400,
                    detail="Missing PDS URL; reconnect Bluesky.",
                ), failure_codes.AUTH)
        url = f"{pds}{path}" if path.startswith("/") else f"{pds}/{path}"
        # The publication operation explicitly owns this boundary. The DPoP
        # request uses a plain credential dict, never an expired ORM row.
        if finish_prepare is not None:
            finish_prepare()

        def _do():
            return oauth.pds_authed_req(
                method, url, user, body=body, params=params
            )

        response, nonce = await asyncio.to_thread(_do)
        user["dpop_pds_nonce"] = nonce
        _persist_session(connection, user)
        if finish_prepare is not None:
            finish_prepare()
        return response

    resp = await _request()
    if resp.status_code == 401:
        from app.services.bluesky.token_refresh import (
            BlueskyTokenRefreshTransient,
            ensure_bluesky_token_fresh,
        )

        logger.warning(
            "Bluesky PDS rejected access token; refreshing once for connection %s",
            connection.id,
        )
        try:
            refreshed = await ensure_bluesky_token_fresh(
                connection, db, force=True
            )
        except BlueskyTokenRefreshTransient as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Could not refresh Bluesky authorization. Please try again.",
            ) from exc
        if refreshed:
            resp = await _request()

    if resp.status_code in (401, 403):
        logger.error(
            "Bluesky PDS auth error after refresh attempt %s: %s",
            resp.status_code,
            resp.text[:300],
            extra={
                "failure_kind": "bluesky_pds_auth_failed",
                "connection_id": str(connection.id),
                "user_id": str(connection.user_id),
                "platform": "bluesky",
            },
        )
        connection.token_status = "expired"
        db.commit()
        raise with_failure_code(HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Bluesky authorization expired. Please reconnect.",
            ), failure_codes.AUTH)
    if resp.status_code >= 400:
        name = _xrpc_error(resp)
        # A record that is gone is the user's outcome, not a fault of ours.
        expected = resp.status_code == 400 and name == RECORD_NOT_FOUND
        logger.log(
            logging.WARNING if expected else logging.ERROR,
            "Bluesky PDS error %s: %s", resp.status_code, resp.text[:400],
        )
        refused = HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Bluesky API error ({resp.status_code})",
        )
        refused.upstream_status, refused.xrpc_error = resp.status_code, name
        raise refused
    if not resp.content:
        return {}
    return resp.json()
