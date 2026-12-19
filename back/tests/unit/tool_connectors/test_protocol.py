"""The MCP client, OAuth discovery and the tool snapshot, over the fake
server behind ``outbound``'s one transport seam."""

from __future__ import annotations

import json

import httpx
import pytest

from app.services.tool_connectors import discovery, mcp_client, snapshot
from app.services.tool_connectors.errors import (
    AUTH_UNSUPPORTED,
    POLICY_LOCKED,
    RESOURCE_MISMATCH,
    UNKNOWN_TOOL,
    ToolConnectorError,
)
from tests.unit.tool_connectors.conftest import jsonrpc_server

MCP = "https://mcp.example.com/mcp"
READ = {"name": "read", "description": "Read.", "inputSchema": {"type": "object"}, "annotations": {"readOnlyHint": True}}
WRITE = {"name": "write", "description": "Write.", "inputSchema": {"type": "object"}}
WIPE = {"name": "wipe", "description": "Wipe.", "annotations": {"readOnlyHint": True, "destructiveHint": True}}


# --- the MCP client ------------------------------------------------------------

async def test_list_tools_over_json_with_session_and_bearer(server):
    jsonrpc_server(server, MCP, [READ, WRITE], bearer="KEY")
    tools = await mcp_client.list_tools(MCP, mcp_client.ServerAuth(bearer="KEY"))
    assert [t["name"] for t in tools] == ["read", "write"]
    methods = [json.loads(s["body"]).get("method") for s in server.seen if s["method"] == "POST"]
    assert methods == ["initialize", "notifications/initialized", "tools/list"]
    assert all(s["authorization"] == "Bearer KEY" for s in server.seen)


async def test_list_tools_over_sse(server):
    jsonrpc_server(server, MCP, [READ], sse_list=True)
    assert [t["name"] for t in await mcp_client.list_tools(MCP, mcp_client.ServerAuth())] == ["read"]


async def test_call_tool_returns_the_result(server):
    jsonrpc_server(server, MCP, [READ])
    result = await mcp_client.call_tool(MCP, mcp_client.ServerAuth(), "read", {"q": 1})
    assert result["content"][0]["text"] == "ok"
    call = json.loads(server.seen[2]["body"])
    assert call["params"] == {"name": "read", "arguments": {"q": 1}}


async def test_401_raises_auth_required_with_the_challenge(server):
    jsonrpc_server(server, MCP, [], bearer="KEY", challenge='Bearer resource_metadata="https://mcp.example.com/prm"')
    with pytest.raises(mcp_client.McpAuthRequired) as info:
        await mcp_client.list_tools(MCP, mcp_client.ServerAuth(bearer="WRONG"))
    assert "resource_metadata" in info.value.www_authenticate


async def test_rpc_error_and_bad_protocol(server):
    server.on("POST", MCP, httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "1999-01-01"}}))
    with pytest.raises(mcp_client.McpServerError) as info:
        await mcp_client.list_tools(MCP, mcp_client.ServerAuth())
    assert info.value.reason == "protocol_version"


async def test_tools_list_follows_next_cursor(server):
    def handle(request):
        msg = json.loads(request.content or b"{}")
        if "id" not in msg:
            return httpx.Response(202)
        if msg["method"] == "initialize":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": msg["id"], "result": {"protocolVersion": "2025-11-25"}})
        page2 = (msg.get("params") or {}).get("cursor") == "p2"
        result = {"tools": [WRITE]} if page2 else {"tools": [READ], "nextCursor": "p2"}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": msg["id"], "result": result})

    server.on("POST", MCP, handle)
    tools = await mcp_client.list_tools(MCP, mcp_client.ServerAuth())
    assert [t["name"] for t in tools] == ["read", "write"]


# --- discovery -----------------------------------------------------------------

def test_challenge_params():
    params = discovery.challenge_params('Bearer realm="OAuth", resource_metadata="https://x/prm", scope="a b", error=invalid_token')
    assert params == {"realm": "OAuth", "resource_metadata": "https://x/prm", "scope": "a b", "error": "invalid_token"}


@pytest.mark.parametrize("resource,server_url,ok", [
    ("https://mcp.notion.com/mcp", "https://mcp.notion.com/mcp", True),
    ("https://mcp.airtable.com", "https://mcp.airtable.com/mcp", True),
    ("https://mcp.miro.com/", "https://mcp.miro.com/", True),
    ("https://mcp.example.com/other", "https://mcp.example.com/mcp", False),
    ("https://mcp.example.com/mc", "https://mcp.example.com/mcp", False),
    ("https://evil.example.com/mcp", "https://mcp.example.com/mcp", False),
    ("http://mcp.example.com/mcp", "https://mcp.example.com/mcp", False),
])
def test_resource_covers(resource, server_url, ok):
    assert discovery.resource_covers(resource, server_url) is ok


def test_well_known_candidates():
    assert discovery.prm_candidates("https://a.com/v1/mcp", None) == [
        "https://a.com/.well-known/oauth-protected-resource/v1/mcp", "https://a.com/.well-known/oauth-protected-resource"]
    assert discovery.as_candidates("https://auth.atlassian.com/T1") == [
        "https://auth.atlassian.com/.well-known/oauth-authorization-server/T1",
        "https://auth.atlassian.com/.well-known/openid-configuration/T1",
        "https://auth.atlassian.com/T1/.well-known/openid-configuration"]


def _as_meta(**over):
    meta = {"issuer": "https://as.example.com", "authorization_endpoint": "https://as.example.com/authorize",
            "token_endpoint": "https://as.example.com/token", "registration_endpoint": "https://as.example.com/register",
            "code_challenge_methods_supported": ["S256"], "response_types_supported": ["code"]}
    meta.update(over)
    return {k: v for k, v in meta.items() if v is not None}


@pytest.mark.parametrize("over", [
    {"code_challenge_methods_supported": ["plain"]},
    {"code_challenge_methods_supported": None},
    {"registration_endpoint": None},
    {"token_endpoint": "http://as.example.com/token"},
    {"authorization_endpoint": "https://user@as.example.com/authorize"},
])
def test_plan_refuses_what_we_cannot_use(over):
    with pytest.raises(ToolConnectorError) as info:
        discovery.plan_from(MCP, MCP, "https://as.example.com", _as_meta(**over), ())
    assert info.value.code == AUTH_UNSUPPORTED


def test_cimd_alone_is_a_registration_route():
    plan = discovery.plan_from(MCP, MCP, "https://as.example.com",
                               _as_meta(registration_endpoint=None, client_id_metadata_document_supported=True), ())
    assert plan.cimd_supported and plan.registration_endpoint is None


def _oauth_server(server, *, resource=MCP, issuer="https://as.example.com"):
    challenge = 'Bearer resource_metadata="https://mcp.example.com/.well-known/oauth-protected-resource/mcp", scope="read"'
    jsonrpc_server(server, MCP, [], bearer="never", challenge=challenge)
    server.on("GET", "https://mcp.example.com/.well-known/oauth-protected-resource/mcp",
              httpx.Response(200, json={"resource": resource, "authorization_servers": [issuer]}))
    server.on("GET", "https://as.example.com/.well-known/oauth-authorization-server",
              httpx.Response(200, json=_as_meta(authorization_response_iss_parameter_supported=True)))


async def test_discover_builds_the_plan(server):
    _oauth_server(server)
    plan = await discovery.discover(MCP)
    assert (plan.resource, plan.issuer, plan.scopes, plan.iss_parameter) == (MCP, "https://as.example.com", ("read",), True)


async def test_discover_refuses_a_resource_mismatch(server):
    _oauth_server(server, resource="https://mcp.example.com/other")
    with pytest.raises(ToolConnectorError) as info:
        await discovery.discover(MCP)
    assert info.value.code == RESOURCE_MISMATCH


async def test_discover_refuses_an_issuer_mismatch(server):
    _oauth_server(server, issuer="https://as.example.com/tenant")
    server.on("GET", "https://as.example.com/.well-known/oauth-authorization-server/tenant",
              httpx.Response(200, json=_as_meta()))  # says issuer https://as.example.com
    with pytest.raises(ToolConnectorError) as info:
        await discovery.discover(MCP)
    assert info.value.code == AUTH_UNSUPPORTED


async def test_a_public_server_needs_no_auth(server):
    jsonrpc_server(server, MCP, [READ])
    assert await discovery.discover(MCP) is None


# --- the snapshot --------------------------------------------------------------

def test_hash_is_canonical_and_sees_each_field():
    a = snapshot.normalize({"name": "t", "description": "d", "inputSchema": {"b": 1, "a": 2}, "annotations": {}})
    b = snapshot.normalize({"annotations": {}, "inputSchema": {"a": 2, "b": 1}, "description": "d", "name": "t"})
    assert snapshot.tool_hash(a) == snapshot.tool_hash(b)
    for change in ({"description": "d2"}, {"input_schema": {"a": 3}}, {"annotations": {"readOnlyHint": True}}):
        assert snapshot.tool_hash({**a, **change}) != snapshot.tool_hash(a)


@pytest.mark.parametrize("tool,policy", [(READ, "always"), (WRITE, "ask"), (WIPE, "ask"),
                                         ({"name": "x", "annotations": {"readOnlyHint": False}}, "ask")])
def test_default_policy(tool, policy):
    assert snapshot.default_policy(snapshot.normalize(tool)) == policy


def test_diff_and_approve_keep_the_users_choices():
    approved = snapshot.approved(snapshot.live([READ, WRITE]))
    approved = snapshot.set_policies(approved, {"read": "off", "write": "always"})
    changed_read = {**READ, "description": "Read, and more."}
    live = snapshot.live([changed_read, WRITE, WIPE])
    change = snapshot.diff(approved, live)
    assert change == {"added": ["wipe"], "removed": [], "changed": ["read"]}
    again = {t["name"]: t["policy"] for t in snapshot.approved(live, approved)}
    # unchanged keeps "always"; a changed tool never gets looser than "off"; a new one its default
    assert again == {"read": "off", "write": "always", "wipe": "ask"}


def test_policies_refuse_always_on_destructive_and_unknown_names():
    tools = snapshot.approved(snapshot.live([WIPE]))
    with pytest.raises(ToolConnectorError) as info:
        snapshot.set_policies(tools, {"wipe": "always"})
    assert info.value.code == POLICY_LOCKED
    assert snapshot.set_policies(tools, {"wipe": "off"})[0]["policy"] == "off"
    with pytest.raises(ToolConnectorError) as info:
        snapshot.set_policies(tools, {"nope": "off"})
    assert info.value.code == UNKNOWN_TOOL


def test_detail_cleans_and_caps_third_party_text():
    dirty = {"name": "t\x00", "description": "a\ud800b", "inputSchema": {"k\ud800": "v\x00" + "é" * 9000},
             "annotations": {"title": "x\x00y"}}
    shown = snapshot.detail(snapshot.normalize(dirty))  # as stored before A2 cleaned every answer
    assert shown["name"] == "t" and shown["description"] == "a�b"
    assert shown["input_schema_truncated"] and len(shown["input_schema_json"].encode()) <= snapshot.DETAIL_JSON_BYTES
    assert "\ud800" not in shown["input_schema_json"] and "\x00" not in shown["input_schema_json"]
    shown["input_schema_json"].encode("utf-8")  # a cut never splits a character
    assert json.loads(shown["annotations_json"]) == {"title": "xy"} and not shown["annotations_truncated"]


def test_changes_list_only_the_changed_fields():
    before = snapshot.live([READ, WRITE])
    after = snapshot.live([{**READ, "inputSchema": {"type": "object", "required": ["q"]}}, WRITE])
    assert snapshot.changes(before, after) == [{"name": "read", "fields": [{
        "field": "input_schema", "old": '{\n  "type": "object"\n}',
        "new": '{\n  "required": [\n    "q"\n  ],\n  "type": "object"\n}', "old_truncated": False, "new_truncated": False,
    }]}]


def test_catalog_off_globs_start_a_new_tool_off_and_keep_the_users_choice():
    """ElevenLabs lists 202 voice-agent tools ahead of its creative ones: its catalog
    entry starts them off so the chat's first 40 are the ones a creator needs."""
    from app.services.tool_connectors.catalog import entry

    globs = entry("elevenlabs").off_by_default
    agent = {"name": "agents_list", "description": "List agents", "inputSchema": {"type": "object"}, "annotations": {"readOnlyHint": True}}
    speech = {"name": "creative_generate_speech", "description": "Speech", "inputSchema": {"type": "object"}}
    first = {t["name"]: t["policy"] for t in snapshot.approved(snapshot.live([agent, speech]), None, globs)}
    assert first == {"agents_list": snapshot.OFF, "creative_generate_speech": snapshot.ASK}
    turned_on = snapshot.set_policies(snapshot.approved(snapshot.live([agent, speech]), None, globs), {"agents_list": snapshot.ALWAYS})
    again = {t["name"]: t["policy"] for t in snapshot.approved(snapshot.live([agent, speech]), turned_on, globs)}
    assert again["agents_list"] == snapshot.ALWAYS
