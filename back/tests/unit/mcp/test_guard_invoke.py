"""``guard.invoke`` — the REST transport's entry into the one guarded call path.

A REST call has no FastMCP request, so the tool body's own ``resolve_caller()``
must find the principal ``invoke`` was handed, the body must run exactly once
(so the rate limit is charged once), and a refusal must carry the same code it
carries over MCP. Here FastMCP's token lookup is made to FAIL, so any path that
still reads it is caught.
"""

from __future__ import annotations

import json
import uuid

import pytest
from fastmcp.exceptions import ToolError

from app.mcp import auth as auth_mod
from app.mcp import errors, ratelimit
from app.mcp.auth import McpCaller, resolve_caller
from app.mcp.errors import McpFailure
from app.mcp.guard import invoke
from app.mcp.registry import SCOPE_DRAFTS, SCOPE_READ, TOOL_MANIFEST, ToolClass, mcp_tool
from app.models.mcp_oauth import McpAuditEvent, McpCallLog
from tests.factories import make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller, connect_client

pytestmark = pytest.mark.db

TOOL_NAME = "guard_invoke_probe_tool"


@pytest.fixture()
def probe():
    """A real registered WRITE tool whose body reports the caller it resolved."""
    seen: list[McpCaller] = []

    @mcp_tool(scope=SCOPE_DRAFTS, tool_class=ToolClass.WRITE, name=TOOL_NAME)
    async def _probe(post_id: str = "", note: str = "") -> dict:
        seen.append(resolve_caller())
        return {"ok": True}

    try:
        yield _probe, seen
    finally:
        TOOL_MANIFEST.pop(TOOL_NAME, None)


@pytest.fixture()
def no_fastmcp_context(monkeypatch):
    def _no_request():
        raise RuntimeError("no FastMCP request in this context")

    monkeypatch.setattr(auth_mod, "get_access_token", _no_request)


@pytest.fixture()
def takes(monkeypatch):
    """Every ``ratelimit.take`` the call makes, still charged for real."""
    calls: list[tuple] = []
    real = ratelimit.take

    def _counting(user_id, rate_class, **kw):
        calls.append((user_id, rate_class))
        return real(user_id, rate_class, **kw)

    monkeypatch.setattr(ratelimit, "take", _counting)
    return calls


def _principal(db, user, *, scopes=None) -> McpCaller:
    client_id, grant_id, granted = connect_client(db, user, scopes=scopes)
    return McpCaller(
        user_id=user.id,
        is_admin=False,
        scopes=frozenset(granted),
        grant_id=grant_id,
        client_id=client_id,
        email=user.email,
        plan=user.plan,
    )


async def test_invoke_runs_the_body_once_as_the_given_principal(
    db, fake_redis, no_fastmcp_context, takes, probe
):
    _tool, seen = probe
    user = make_user(db)
    caller = _principal(db, user)
    post_id = str(uuid.uuid4())

    result = await invoke(TOOL_NAME, caller, post_id=post_id, note="private text")

    assert result["ok"] is True
    assert result["acting_as"]["postory"] == user.email
    assert seen == [caller]  # the body ran once and resolved the REST principal
    assert len(takes) == 1  # the bucket was charged once, not per layer
    assert auth_mod._CALLER.get() is None  # the override does not outlive the call

    (row,) = db.query(McpAuditEvent).filter(McpAuditEvent.tool == TOOL_NAME).all()
    assert (row.status, row.grant_id, row.transport) == ("ok", caller.grant_id, "rest")
    assert row.args_summary == {"post_id": post_id, "note_len": len("private text")}
    (log,) = db.query(McpCallLog).filter(McpCallLog.tool == TOOL_NAME).all()
    assert (log.status, log.args) == ("ok", {"post_id": post_id, "note": "private text"})


async def test_missing_scope_has_the_same_code_on_rest_as_on_mcp(
    db, fake_redis, monkeypatch, takes, probe
):
    tool, seen = probe
    user = make_user(db)

    # Over MCP: the wrapper answers a ToolError carrying the JSON body.
    as_caller(monkeypatch, db, user, scopes=[SCOPE_READ])
    with pytest.raises(ToolError) as over_mcp:
        await tool(post_id=str(uuid.uuid4()))
    mcp_code = json.loads(str(over_mcp.value))["code"]

    # Over REST: the original McpFailure, for the adapter to map.
    def _no_request():
        raise RuntimeError("no FastMCP request in this context")

    monkeypatch.setattr(auth_mod, "get_access_token", _no_request)
    caller = _principal(db, user, scopes=[SCOPE_READ])
    with pytest.raises(McpFailure) as over_rest:
        await invoke(TOOL_NAME, caller, post_id=str(uuid.uuid4()))

    assert mcp_code == "scope_required"
    assert errors.error_body(over_rest.value)["code"] == mcp_code
    assert seen == []  # refused before the body on both transports
    assert takes == []  # and before the bucket
    rows = db.query(McpAuditEvent).filter(McpAuditEvent.tool == TOOL_NAME).all()
    assert sorted((r.status, r.transport) for r in rows) == [("denied", "mcp"), ("denied", "rest")]


async def test_invoke_refuses_an_unknown_operation(db, no_fastmcp_context):
    caller = McpCaller(user_id=uuid.uuid4(), is_admin=False)
    with pytest.raises(LookupError):
        await invoke("no_such_operation", caller)
