"""OAuth 2.1 to a user's MCP server: register, authorize (PKCE), exchange.

Registration order (plan: OAuth): pre-registered (none yet), a client-ID metadata
document (CIMD) when the authorization server supports it AND our document is
served at an https postory.io URL, else dynamic client registration (DCR) with
our redirect, cached per (issuer, redirect URI) — so each environment registers
once per server, again after :data:`CLIENT_MAX_AGE` or once the server says it no
longer knows the client (:func:`forget_client`). PKCE S256 always; a one-time ``state`` bound to the user
(``services/oauth_state``); ``resource=`` (RFC 8707) on the authorize and token
requests; ``iss`` (RFC 9207) checked when the server advertises it, and refused
whenever it is present and wrong.

The redirect URI is a FRONTEND page, ``<app>/settings/connectors/callback``: the
provider's browser redirect carries no Authorization header and the app's token
lives in localStorage, so there is no public backend callback. The page POSTs
``{code, state, iss}`` to the authenticated ``/api/tool-connectors/oauth/complete``,
which consumes the state with the caller's id and finishes here.

Tokens are never logged, never put into an exception, an event or the state
payload; the client secret of a confidential DCR client stays in its encrypted
column. Refresh is A2's (the broker, under a row lock): Notion's refresh token is
single-use, so nothing here ever refreshes.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.models.tool_connector import ToolConnectorOAuthClient
from app.services import oauth_state
from app.services.tool_connectors import outbound
from app.services.tool_connectors.discovery import AuthPlan
from app.services.tool_connectors.errors import (
    ISSUER_MISMATCH,
    REGISTRATION_FAILED,
    STATE_INVALID,
    TOKEN_EXCHANGE_FAILED,
    ToolConnectorError,
)

logger = logging.getLogger(__name__)

STATE_PREFIX = "oauth:toolconn:"
CALLBACK_PATH = "/settings/connectors/callback"
CLIENT_DOCUMENT_PATH = "/api/tool-connectors/client-metadata.json"
CLIENT_NAME = "Postory"
#: The token endpoint's error codes (RFC 6749 §5.2, RFC 8707 §2).
_TOKEN_ERRORS = frozenset({
    "invalid_request", "invalid_client", "invalid_grant", "unauthorized_client", "unsupported_grant_type",
    "invalid_scope", "invalid_target",
})
#: A registration this old is made anew at the next connect. A server that dropped or expired
#: it may say so only on its own authorize page, where we never hear it.
CLIENT_MAX_AGE = timedelta(days=30)


def redirect_uri() -> str:
    return f"{settings.frontend_url.rstrip('/')}{CALLBACK_PATH}"


def client_document_url() -> str | None:
    """Our CIMD client id — only where the document is served over https at a
    public host (a dev or worktree stack on http uses DCR)."""
    base = settings.frontend_url.rstrip("/")
    parts = urlsplit(base)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not settings.serves_documents_at(host):
        return None
    return f"{base}{CLIENT_DOCUMENT_PATH}"


def client_document() -> dict:
    """The CIMD document (draft-ietf-oauth-client-id-metadata-document): public,
    no secret, its ``client_id`` is its own URL."""
    base = settings.frontend_url.rstrip("/")
    return {
        "client_id": client_document_url() or f"{base}{CLIENT_DOCUMENT_PATH}",
        "client_name": CLIENT_NAME,
        "client_uri": base,
        "logo_uri": f"{base}/apple-icon.png",
        "redirect_uris": [redirect_uri()],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    }


@dataclass(frozen=True)
class Client:
    client_id: str
    method: str  # cimd | dcr | pre
    auth_method: str  # none | client_secret_post | client_secret_basic
    row_id: uuid.UUID | None = None


def pkce_pair() -> tuple[str, str]:
    """(verifier, S256 challenge); the verifier is 86 unreserved characters."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _auth_method(plan: AuthPlan) -> str:
    supported = plan.token_auth_methods
    if not supported or "none" in supported:
        return "none"
    for method in ("client_secret_basic", "client_secret_post"):
        if method in supported:
            return method
    return "none"


async def ensure_client(db: Session, plan: AuthPlan) -> Client:
    """Our client at ``plan.issuer``: CIMD, the cached DCR registration, or a new one."""
    document = client_document_url()
    if plan.cimd_supported and document:
        return Client(document, "cimd", "none")
    redirect = redirect_uri()
    cached = db.query(ToolConnectorOAuthClient).filter_by(issuer=plan.issuer, redirect_uri=redirect).one_or_none()
    old = _client(cached) if cached is not None else None
    if cached is not None and (
        cached.registration_method != "dcr" or cached.created_at > datetime.now(timezone.utc) - CLIENT_MAX_AGE
    ):
        return old
    db.commit()  # no transaction across the call
    try:
        fields = await _register(plan, redirect)
    except (ToolConnectorError, outbound.OutboundRefused):
        if old is None:
            raise
        return old  # it may still be good
    if old is not None:
        # A new row, never the old one rewritten: a sign-in under way holds the old row's id for its
        # secret, and must not pair the old client with the new secret.
        db.query(ToolConnectorOAuthClient).filter_by(id=old.row_id).delete(synchronize_session=False)
    row = ToolConnectorOAuthClient(**fields)
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        # Another start registered at the same server meanwhile: use that one.
        db.rollback()
        row = db.query(ToolConnectorOAuthClient).filter_by(issuer=plan.issuer, redirect_uri=redirect).one_or_none()
        if row is None:  # forgotten since: ours stands after all
            row = ToolConnectorOAuthClient(**fields)
            db.add(row)
            db.commit()
    return _client(row)


def _client(row: ToolConnectorOAuthClient) -> Client:
    return Client(row.client_id, row.registration_method, row.token_endpoint_auth_method, row.id)


def forget_client(db: Session, issuer: str | None, client_id: str | None) -> None:
    """Drop the cached registration the server answered ``invalid_client`` to, unless a newer one
    took its place: the next connect registers anew. The caller commits. A connection keeps its
    own copy of the client, so nobody else's is touched."""
    db.query(ToolConnectorOAuthClient).filter_by(
        issuer=issuer, client_id=client_id, registration_method="dcr",
    ).delete(synchronize_session=False)


async def _register(plan: AuthPlan, redirect: str) -> dict:
    """Dynamic client registration at ``plan.issuer``: the new row's fields."""
    if not plan.registration_endpoint:
        raise ToolConnectorError(REGISTRATION_FAILED, "The server offers no registration for Postory here.")
    auth_method = _auth_method(plan)
    body = {
        "client_name": CLIENT_NAME,
        "client_uri": settings.frontend_url.rstrip("/"),
        "redirect_uris": [redirect],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": auth_method,
    }
    if plan.scopes:
        body["scope"] = " ".join(plan.scopes)
    response = await outbound.request(
        "POST", plan.registration_endpoint, json_body=body, headers={"Accept": "application/json"},
    )
    try:
        answer = response.json() if response.status in (200, 201) else None
    except ValueError:
        answer = None
    if not isinstance(answer, dict) or not isinstance(answer.get("client_id"), str):
        logger.info("Tool connector DCR at %s answered %s", outbound.host_of(plan.registration_endpoint), response.status)
        raise ToolConnectorError(REGISTRATION_FAILED, "The server refused Postory's registration.")
    granted_method = answer.get("token_endpoint_auth_method") or auth_method
    return {
        "issuer": plan.issuer, "redirect_uri": redirect, "client_id": answer["client_id"],
        "client_secret": answer.get("client_secret") if isinstance(answer.get("client_secret"), str) else None,
        "registration_method": "dcr", "token_endpoint_auth_method": str(granted_method)[:32],
    }


def authorize_url(plan: AuthPlan, client: Client, state: str, challenge: str) -> str:
    params = {
        "response_type": "code",
        "client_id": client.client_id,
        "redirect_uri": redirect_uri(),
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
        "resource": plan.resource,
    }
    if plan.scopes:
        params["scope"] = " ".join(plan.scopes)
    parts = urlsplit(plan.authorization_endpoint)
    query = parse_qsl(parts.query, keep_blank_values=True) + list(params.items())
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))


async def start(db: Session, user_id: uuid.UUID, plan: AuthPlan, *, slug: str, name: str) -> str:
    """Register (or reuse) our client and mint the authorize URL for ``user_id``."""
    client = await ensure_client(db, plan)
    verifier, challenge = pkce_pair()
    state = oauth_state.issue_state(STATE_PREFIX, user_id, {
        "slug": slug, "name": name, "server_url": plan.server_url, "resource": plan.resource,
        "issuer": plan.issuer, "token_endpoint": plan.token_endpoint,
        "revocation_endpoint": plan.revocation_endpoint, "iss_parameter": plan.iss_parameter,
        "client_id": client.client_id, "client_row_id": str(client.row_id) if client.row_id else None,
        "registration_method": client.method, "auth_method": client.auth_method,
        "verifier": verifier, "scopes": " ".join(plan.scopes),
    })
    return authorize_url(plan, client, state, challenge)


def consume(user_id: uuid.UUID, state: str | None, iss: str | None) -> dict:
    """The state's payload, once, for its owner only; the ``iss`` checked."""
    try:
        payload = oauth_state.consume_state(STATE_PREFIX, user_id, state)
    except HTTPException:
        raise ToolConnectorError(STATE_INVALID, "This sign-in expired or was already used. Connect again.") from None
    issuer = payload.get("issuer") or ""
    if (payload.get("iss_parameter") or iss is not None) and (iss or "").rstrip("/") != issuer.rstrip("/"):
        raise ToolConnectorError(ISSUER_MISMATCH, "The sign-in came back from another server. Connect again.")
    return payload


@dataclass(frozen=True)
class Tokens:
    access_token: str
    refresh_token: str | None
    expires_at: datetime | None
    scope: str | None

    def __repr__(self) -> str:  # never print a token
        return f"Tokens(refresh={'set' if self.refresh_token else None}, expires_at={self.expires_at})"


def logged_error(error: object) -> str:
    """A token endpoint's ``error`` for a log: a standard code, else ``other``, since a server's own
    text can echo the code or a secret we sent it."""
    return error if isinstance(error, str) and error in _TOKEN_ERRORS else "other"


async def exchange(db: Session, payload: dict, code: str) -> tuple[Tokens, str | None]:
    """The authorization code for tokens at the token endpoint, through the pinned
    layer. Returns the tokens and the client secret used (to store on the row)."""
    secret = None
    if payload.get("client_row_id"):
        row = db.get(ToolConnectorOAuthClient, uuid.UUID(payload["client_row_id"]))
        secret = row.client_secret if row is not None else None
    db.commit()  # no transaction across the call
    form = {
        "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri(),
        "code_verifier": payload["verifier"], "client_id": payload["client_id"], "resource": payload["resource"],
    }
    headers = {"Accept": "application/json"}
    method = payload.get("auth_method") or "none"
    if secret and method == "client_secret_basic":
        pair = f"{payload['client_id']}:{secret}".encode()
        headers["Authorization"] = "Basic " + base64.b64encode(pair).decode("ascii")
    elif secret and method == "client_secret_post":
        form["client_secret"] = secret
    response = await outbound.request("POST", payload["token_endpoint"], form=form, headers=headers)
    try:
        answer = response.json()
    except ValueError:
        answer = None
    token = answer.get("access_token") if response.status == 200 and isinstance(answer, dict) else None
    token_type = str(answer.get("token_type") or "bearer").lower() if isinstance(answer, dict) else ""
    if not isinstance(token, str) or not token or token_type != "bearer":
        error = answer.get("error") if isinstance(answer, dict) else None
        logger.info("Tool connector token exchange at %s refused: %s %s",
                    outbound.host_of(payload["token_endpoint"]), response.status, logged_error(error))
        if error == "invalid_client":
            forget_client(db, payload["issuer"], payload["client_id"])
            db.commit()
        raise ToolConnectorError(TOKEN_EXCHANGE_FAILED, "The server did not accept the sign-in. Connect again.")
    expires_in = answer.get("expires_in")
    expires_at = (
        datetime.now(timezone.utc) + timedelta(seconds=int(expires_in))
        if isinstance(expires_in, (int, float)) and expires_in > 0 else None
    )
    refresh = answer.get("refresh_token")
    scope = answer.get("scope")
    return Tokens(token, refresh if isinstance(refresh, str) and refresh else None, expires_at,
                  scope if isinstance(scope, str) else None), secret


async def revoke(revocation_endpoint: str | None, client_id: str | None, token: str | None,
                 client_secret: str | None = None, auth_method: str | None = None) -> bool:
    """RFC 7009 revoke at the server, best effort; True when it answered 200."""
    if not revocation_endpoint or not client_id or not token:
        return False
    form = {"token": token, "client_id": client_id}
    headers: dict[str, str] = {}
    if client_secret and auth_method == "client_secret_basic":
        headers["Authorization"] = "Basic " + base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    elif client_secret:
        form["client_secret"] = client_secret
    try:
        response = await outbound.request("POST", revocation_endpoint, form=form, headers=headers, deadline_s=10.0)
    except outbound.OutboundRefused as exc:
        logger.info("Tool connector revoke at %s failed: %s", exc.host, exc.reason)
        return False
    return response.status == 200
