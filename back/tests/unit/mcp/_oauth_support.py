"""Shared arrange helpers for the MCP OAuth tests.

Both halves of the flow are tested — ``test_mcp_oauth.py`` up to a minted
token, ``test_mcp_oauth_tokens.py`` the life of that token — and both need the
same DCR client, the same authorize params and the same "what the consent
route does" sequence. One home so the two files cannot drift on what a
correctly consented grant looks like.
"""

from __future__ import annotations

import secrets
import uuid

from mcp.server.auth.provider import AuthorizationParams
from mcp.shared.auth import OAuthClientInformationFull

from app.mcp import grant_store, oauth_store
from app.mcp.oauth_provider import MCP_SCOPES, mint_authorization_code
from app.models.mcp_oauth import McpOAuthGrant

REDIRECT = "http://localhost:19999/callback"


def _client_info(**overrides) -> OAuthClientInformationFull:
    data = {
        "client_id": f"client-{uuid.uuid4().hex[:8]}",
        "client_name": "Test MCP Client",
        "redirect_uris": [REDIRECT],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
        "scope": " ".join(MCP_SCOPES),
    }
    data.update(overrides)
    return OAuthClientInformationFull.model_validate(data)


def _params(**overrides) -> AuthorizationParams:
    data = {
        "state": "st4te",
        "scopes": list(MCP_SCOPES),
        "code_challenge": "challenge",
        "redirect_uri": REDIRECT,
        "redirect_uri_provided_explicitly": True,
        "resource": None,
    }
    data.update(overrides)
    return AuthorizationParams.model_validate(data)


def _consent(txn: dict, user) -> tuple[str, uuid.UUID]:
    """What ``routes/mcp_oauth.submit_mcp_oauth_consent`` does: create the
    grant for the authenticated user, then mint the code bound to it."""
    grant_id = grant_store.create_grant(
        user.id,
        txn["client_id"],
        list(txn.get("scopes") or []),
        user.token_version or 0,
    )
    code = secrets.token_urlsafe(48)
    oauth_store.store_code(
        code,
        mint_authorization_code(txn, user.id, user.token_version or 0, grant_id),
    )
    return code, grant_id


async def _authorize(provider, client, user) -> tuple[str, uuid.UUID]:
    url = await provider.authorize(client, _params())
    txn = oauth_store.consume_txn(url.split("txn=")[1])
    return _consent(txn, user)


async def _grant(provider, client, user):
    """authorize → consent → exchange: one approved grant's OAuthToken."""
    code, _ = await _authorize(provider, client, user)
    loaded = await provider.load_authorization_code(client, code)
    assert loaded is not None
    return await provider.exchange_authorization_code(client, loaded)


def _live_grants(db, user) -> list[McpOAuthGrant]:
    return (
        db.query(McpOAuthGrant)
        .filter(McpOAuthGrant.user_id == user.id, McpOAuthGrant.revoked_at.is_(None))
        .all()
    )
