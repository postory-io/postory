"""Settings → MCP "Pause AI access": nothing works while it is on, reads included.

Our rule: while the switch is on, no connected AI app can
use the account — every tool is refused — and turning it off restores access
with nothing reconnected. Three things pinned here:

- **every tool** in the manifest is refused with ``access_paused`` before its
  body runs, whatever scopes the app holds, and the refusal is audited;
- **the connection is kept**: the verifier still accepts the token while paused
  (a 401 would make the client re-run OAuth or show the app as disconnected);
- **the real chain, end to end, on a read tool**: an issued token works, the
  Settings service pauses, the next verification carries the pause and the read
  is refused; resuming makes the same token work again.
"""

from __future__ import annotations

import json

import pytest
from fastmcp.exceptions import ToolError

from app.mcp import auth as auth_mod
from app.mcp.auth import verify_postory_token
from app.mcp.oauth_provider import MCP_SCOPES
from app.mcp.registry import TOOL_MANIFEST
from app.mcp.server import mcp  # noqa: F401 — imports every tool module
from app.models.mcp_oauth import McpAuditEvent, McpOAuthGrant
from app.services import mcp_grants
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp.test_mcp_auth import _mcp_token

pytestmark = pytest.mark.db


def _code(raised) -> str:
    return json.loads(str(raised.value))["code"]


async def test_every_tool_is_refused_while_access_is_paused(db, user, fake_redis, monkeypatch):
    grant_id = as_caller(monkeypatch, db, user)
    token = auth_mod.get_access_token()
    token.claims["access_paused"] = True

    for name, spec in TOOL_MANIFEST.items():
        # No arguments on purpose: the pause is checked before the body, so the
        # refusal cannot have come from the tool's own validation.
        with pytest.raises(ToolError) as raised:
            await spec.fn()
        assert _code(raised) == "access_paused", name

    rows = db.query(McpAuditEvent).filter(McpAuditEvent.grant_id == grant_id).all()
    assert sorted(row.tool for row in rows) == sorted(TOOL_MANIFEST)
    assert {(row.status, row.error_code) for row in rows} == {("denied", "access_paused")}


async def test_a_read_is_refused_while_paused_and_works_after_resume(
    db, user, fake_redis, monkeypatch
):
    from app.mcp.tools_drafts import list_drafts

    grant_id = as_caller(monkeypatch, db, user)
    grant = db.get(McpOAuthGrant, grant_id)
    token = _mcp_token(user, grant, extra={"scp": " ".join(MCP_SCOPES)})

    async def call_as_next_request():
        # What a new MCP request does: verify the token against the live rows,
        # then run the tool under that access token.
        access = await verify_postory_token(token)
        assert access is not None  # a pause never disconnects the app
        monkeypatch.setattr(auth_mod, "get_access_token", lambda: access)
        return await list_drafts()

    assert "items" in await call_as_next_request()

    mcp_grants.set_access_paused(db, user, True)
    with pytest.raises(ToolError) as raised:
        await call_as_next_request()
    assert _code(raised) == "access_paused"
    assert "paused AI access" in json.loads(str(raised.value))["message"]

    mcp_grants.set_access_paused(db, user, False)
    assert "items" in await call_as_next_request()

    statuses = [
        (row.status, row.error_code)
        for row in db.query(McpAuditEvent)
        .filter(McpAuditEvent.tool == "list_drafts")
        .order_by(McpAuditEvent.id)
    ]
    assert statuses == [("ok", None), ("denied", "access_paused"), ("ok", None)]
