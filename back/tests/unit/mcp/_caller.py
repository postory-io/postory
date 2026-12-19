"""One way to become an authenticated MCP caller in a test.

The tools resolve their caller from the SDK's access-token context
(``fastmcp.server.dependencies.get_access_token``), which only exists inside a
real request. Faking exactly that — and nothing below it — is what lets a test
drive the whole wrapper chain (scope check, rate bucket, kill switch, timeout,
audit row) against a real grant row.
"""

from __future__ import annotations

import uuid

from fastmcp.server.auth import AccessToken

from app.mcp import auth as auth_mod
from app.mcp import grant_store
from app.mcp.oauth_provider import MCP_SCOPES
from app.models.mcp_oauth import McpOAuthClient


def connect_client(db, user, *, scopes=None, client_name="Probe client"):
    """A registered DCR client plus a live grant for ``user``."""
    granted = list(scopes if scopes is not None else MCP_SCOPES)
    client_id = f"client-{uuid.uuid4().hex[:8]}"
    db.add(
        McpOAuthClient(
            client_id=client_id,
            client_data={"client_id": client_id, "client_name": client_name},
        )
    )
    db.flush()
    grant_id = grant_store.create_grant(
        user.id, client_id, granted, user.token_version or 0
    )
    db.flush()
    return client_id, grant_id, granted


def as_caller(monkeypatch, db, user, *, scopes=None, pricing_link=False, claude_host=False):
    """Make every tool call in this test run as ``user``'s connected client.

    ``pricing_link=True`` is a ChatGPT connection: its credit refusals link the
    pricing page (``links.pricing_link_for``), not Billing. ``claude_host=True``
    is a call by Claude's directory address, ``/mcp/claude`` (``claude_catalog.directory_request``)."""
    client_id, grant_id, granted = connect_client(db, user, scopes=scopes)
    token = AccessToken(
        token="probe",
        client_id=client_id,
        scopes=granted,
        expires_at=None,
        claims={
            "user_id": str(user.id),
            "is_admin": bool(getattr(user, "is_admin", False)),
            # The preview networks' gate (`registry.network_available`), as the verifier reads it.
            "is_app_reviewer": bool(getattr(user, "is_app_reviewer", False)),
            "local_subscriptions": (user.agent_preferences or {}).get("local_subscriptions") or {},
            "grant_id": str(grant_id),
            "client_id": client_id,
            "scopes": granted,
            "grant_last_used_ts": None,
            # What `acting_as` names the POSTORY account by (`mcp/identity.py`).
            # The real verifier reads both off the same snapshot row it already
            # loads (`auth._load_caller_snapshot`).
            "email": user.email,
            "plan": user.plan,
            "pricing_link": pricing_link,
        },
    )
    monkeypatch.setattr(auth_mod, "get_access_token", lambda: token)
    if claude_host:
        from app.mcp import claude_catalog

        monkeypatch.setattr(claude_catalog, "directory_request", lambda: True)
    return grant_id
