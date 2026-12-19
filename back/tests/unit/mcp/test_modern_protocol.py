"""A 2026-07-28 client is served on its FIRST post, with no handshake.

Every Claude / Claude Code connect opens with protocol version 2026-07-28.
Until fastmcp 4.0.5 landed our server answered that opening POST
with a 400 — `mcp` 1.29's `_validate_protocol_version` knew nothing past
2025-11-25 — and the client then retried on an older revision, so every session
began with a wasted round trip. Nothing in the suite would have noticed: every
other test here drives the server through `fastmcp.Client`, which negotiates
whatever the installed SDK offers.

The modern revision is a different wire, not a newer handshake: there is no
`initialize`, no `Mcp-Session-Id`, and one self-contained POST carries the
protocol version and the client's capabilities in `params._meta` plus an
`Mcp-Method` header that must equal the body's method
(`mcp/shared/inbound.py`). That shape is what this test pins.

In process, over the ASGI app, like `test_mcp_resource_spellings.py` — the
claim is about the wire contract, and a real socket would only add flakiness.
"""

from __future__ import annotations

import json

import httpx
import pytest

from app.mcp.oauth_provider import MCP_SCOPES
from app.mcp.registry import TOOL_MANIFEST
from app.mcp.server import build_mcp_http_app
from tests.factories import make_user
from tests.unit.mcp.test_mcp_auth import _make_grant, _mcp_token

pytestmark = pytest.mark.db

MODERN = "2026-07-28"
#: The two reserved `_meta` keys the modern envelope requires (a third,
#: `.../clientInfo`, is a SHOULD and is omitted here on purpose).
PROTOCOL_VERSION_META = "io.modelcontextprotocol/protocolVersion"
CLIENT_CAPABILITIES_META = "io.modelcontextprotocol/clientCapabilities"


async def test_a_modern_client_lists_every_tool_without_a_handshake(db):
    user = make_user(db)
    grant = _make_grant(db, user, scopes=list(MCP_SCOPES))
    token = _mcp_token(user, grant, extra={"scp": " ".join(MCP_SCOPES)})

    app = build_mcp_http_app()
    # The mount's lifespan runs the session manager; without it every request
    # fails with "task group is not initialized", stateless or not.
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                    "Accept": "application/json, text/event-stream",
                    "MCP-Protocol-Version": MODERN,
                    "Mcp-Method": "tools/list",
                },
                content=json.dumps({
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/list",
                    "params": {"_meta": {
                        PROTOCOL_VERSION_META: MODERN,
                        CLIENT_CAPABILITIES_META: {},
                    }},
                }),
            )

    assert response.status_code == 200, response.text
    body = response.json()
    assert "error" not in body, body["error"]
    # No session was opened: a modern client that gets one has been downgraded.
    assert "mcp-session-id" not in response.headers
    listed = {tool["name"] for tool in body["result"]["tools"]}
    # 34 tools when this was written; the manifest is the number that matters.
    assert listed == set(TOOL_MANIFEST)
