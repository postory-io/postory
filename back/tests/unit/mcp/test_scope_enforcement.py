"""Every permission row, enforced on every tool it covers, end to end.

``test_tool_manifest.py`` pins WHICH scope each tool declares; ``test_registry``
proves the wrapper checks A scope on a probe tool. Neither proves that an app the user did not give a permission to
is refused on EVERY tool of that class, that a publish needs drafts too, and
that unticking a box in Settings stops the very next call. This file does,
through the real wrapper (and, for the Settings case, the real verifier):

- for each tool and each scope it needs (``scopes.required_for``), a caller
  holding every other scope is refused with ``scope_required`` naming the
  missing one, and the refusal is recorded before the body could run;
- the base scopes alone reach no archive and no publish tool;
- dropping ``postory:data`` / ``postory:publish`` through ``update_grant_scopes``
  removes it from an ALREADY-ISSUED access token on its next verification, and
  the tool then refuses;
- and the mirror, a bug once: ADDING ``postory:publish``
  through the same call reaches that same already-issued token on its next
  verification too, so the tool passes. It used to wait for the token to
  expire, because the ceiling came from the token's own ``scp`` snapshot
  instead of the client's registration (``mcp/auth._registered_scopes``).
"""

from __future__ import annotations

import pytest
from fastmcp.exceptions import ToolError

from app.mcp import auth as auth_mod
from app.mcp.auth import McpCaller, verify_postory_token
from app.mcp.errors import Denied
from app.mcp.registry import TOOL_MANIFEST, require_scope
from app.mcp.scopes import (
    MCP_SCOPES,
    REQUIRED_SCOPES,
    SCOPE_DATA,
    SCOPE_IMPORT,
    SCOPE_PUBLISH,
    required_for,
)
from app.mcp.server import mcp  # noqa: F401 — imports every tool module
from app.models.mcp_oauth import McpAuditEvent, McpOAuthClient, McpOAuthGrant
from app.services import mcp_grants
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp.test_mcp_auth import _mcp_token

pytestmark = pytest.mark.db

@pytest.mark.parametrize("missing", MCP_SCOPES)
async def test_every_tool_is_refused_without_a_scope_it_needs(
    db, user, fake_redis, monkeypatch, missing
):
    grant_id = as_caller(monkeypatch, db, user, scopes=[scope for scope in MCP_SCOPES if scope != missing])
    needing = sorted(name for name, spec in TOOL_MANIFEST.items() if missing in required_for(spec.scope))
    assert needing

    for name in needing:
        # No arguments on purpose: the scope check runs before the body, so a
        # refusal here cannot have come from the tool's own validation.
        with pytest.raises(ToolError) as raised:
            await TOOL_MANIFEST[name].fn()
        assert "scope_required" in str(raised.value), name
        assert missing in str(raised.value), name

    rows = db.query(McpAuditEvent).filter(McpAuditEvent.grant_id == grant_id).all()
    assert sorted(row.tool for row in rows) == needing
    assert {(row.status, row.error_code) for row in rows} == {("denied", "scope_required")}


def test_the_scopes_a_tool_needs_are_enough():
    """The other direction, without running a body: holding exactly the base
    plus what the tool needs passes the check."""
    for scope in {spec.scope for spec in TOOL_MANIFEST.values()}:
        caller = McpCaller(
            user_id=None, is_admin=False,
            scopes=frozenset({*REQUIRED_SCOPES, *required_for(scope)}),
        )
        require_scope(caller, scope)


def test_the_always_on_row_alone_reaches_no_archive_and_no_publish_tool():
    caller = McpCaller(user_id=None, is_admin=False, scopes=frozenset(REQUIRED_SCOPES))
    refused = set()
    for name, spec in TOOL_MANIFEST.items():
        try:
            require_scope(caller, spec.scope)
        except Denied:
            refused.add(name)
    assert refused == {
        name for name, spec in TOOL_MANIFEST.items()
        if spec.scope in (SCOPE_DATA, SCOPE_PUBLISH, SCOPE_IMPORT)
    }
    assert {"list_posts", "search_posts", "get_archive_summary", "publish_draft"} <= refused


@pytest.mark.parametrize(
    "dropped,tool", [(SCOPE_DATA, "list_posts"), (SCOPE_PUBLISH, "preflight_publish")]
)
async def test_unticking_in_settings_stops_the_next_call_on_an_issued_token(
    db, user, fake_redis, monkeypatch, dropped, tool
):
    grant_id = as_caller(monkeypatch, db, user)
    grant = db.get(McpOAuthGrant, grant_id)
    token = _mcp_token(user, grant, extra={"scp": " ".join(MCP_SCOPES)})
    before = await verify_postory_token(token)
    assert dropped in before.scopes

    mcp_grants.update_grant_scopes(
        db, user, grant_id, [scope for scope in MCP_SCOPES if scope != dropped]
    )

    after = await verify_postory_token(token)
    assert dropped not in after.scopes
    monkeypatch.setattr(auth_mod, "get_access_token", lambda: after)
    with pytest.raises(ToolError) as raised:
        await TOOL_MANIFEST[tool].fn()
    assert "scope_required" in str(raised.value)


async def test_ticking_in_settings_reaches_the_next_call_on_an_issued_token(
    db, user, fake_redis, monkeypatch
):
    """A permission added in Settings, end to end.

    A claude.ai connector registered for ``postory:read`` alone, with a grant
    that held everything but publish and a token minted under that grant. The
    user ticks "Publish & schedule posts to your connected accounts" in Settings; the very next call
    must be allowed to publish, with no reconnect and no waiting for the access
    token to expire.
    """
    grant_id = as_caller(
        monkeypatch, db, user,
        scopes=[scope for scope in MCP_SCOPES if scope != SCOPE_PUBLISH],
    )
    grant = db.get(McpOAuthGrant, grant_id)
    # What claude.ai registered that day, and the whole reason the checkbox
    # existed nowhere: `connection_request` is what turns it into every row.
    db.query(McpOAuthClient).filter(
        McpOAuthClient.client_id == grant.client_id
    ).update({"client_data": {"client_id": grant.client_id, "scope": "postory:read"}},
             synchronize_session=False)
    db.flush()
    token = _mcp_token(
        user, grant,
        extra={"scp": " ".join(s for s in MCP_SCOPES if s != SCOPE_PUBLISH)},
    )
    before = await verify_postory_token(token)
    assert SCOPE_PUBLISH not in before.scopes

    mcp_grants.update_grant_scopes(db, user, grant_id, list(MCP_SCOPES))

    # Same token, no refresh, no reconnect.
    after = await verify_postory_token(token)
    assert SCOPE_PUBLISH in after.scopes
    # …and the gate every publish tool runs now lets it through. `require_scope`
    # is what the wrapper calls, so this is the same check the tool would make
    # — without needing a real draft to point it at.
    caller = McpCaller(
        user_id=user.id, is_admin=False, scopes=frozenset(after.scopes)
    )
    publish_tools = [
        name for name, spec in TOOL_MANIFEST.items() if spec.scope == SCOPE_PUBLISH
    ]
    assert "publish_draft" in publish_tools
    for name in publish_tools:
        require_scope(caller, TOOL_MANIFEST[name].scope)
