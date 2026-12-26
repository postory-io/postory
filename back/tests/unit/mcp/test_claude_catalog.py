"""Claude's directory listing is not offered AI image or video generation (``app/mcp/claude_catalog.py``,
Claude's Software Directory Policy 4.B; the video tools).

* the address decides: ``/mcp/claude``, the listing's URL,
  serves any client 114 tools, no image or video tool and no description
  pointing at one, and refuses a hidden tool called by name in plain words;
  ``/mcp`` serves every client the full catalog, Claude's custom connector too;
* the instructions, prompts and the media card's resource text name no image
  generation for anyone; the media card offers none at the listing's address.
"""

from __future__ import annotations

import inspect
import json
import uuid

import httpx
import pytest

from app.mcp import card_host, claude_catalog
from app.mcp.oauth_policy import mcp_issuer, mcp_resource
from app.mcp.registry import TOOL_MANIFEST
from app.mcp.scopes import SCOPE_VOCAB_CLAIM, SCOPE_VOCAB_VERSION
from app.models.mcp_oauth import McpOAuthClient, McpOAuthGrant
from app.services import api_keys
from app.utils.security import create_access_token
from tests.factories import make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

CLAUDE_CALLBACK = "https://claude.ai/api/mcp/auth_callback"
HIDDEN = {"generate_image", "get_image_generation", "generate_video", "get_video_generation", "edit_video",
          "upscale_video", "change_video", "generate_voice", "list_elements", "save_element", "delete_element",
          "list_examples", "list_tool_connectors", "get_tool_connector_link", "update_tool_connector",
          "disconnect_tool_connector", "list_tool_connector_activity",
          # Nothing served there spends credits or changes a plan.
          "set_renewal", "generate_post", "get_generation", "list_generation_options", "format_post", "read_video",
          "refresh_voice_profile", "start_import", "preflight_import", "cancel_import", "get_import_run",
          "list_import_runs", "update_import_settings", "create_feed", "update_feed", "check_feed", "preview_feed",
          "list_feeds", "get_feed", "delete_feed", "set_repeat", "set_auto_plug"}


# --------------------------------------------------------------------------- #
# The real HTTP path: a bearer token and its DCR row, through the host's path entries
# --------------------------------------------------------------------------- #
MODERN = "2026-07-28"
META = {"io.modelcontextprotocol/protocolVersion": MODERN, "io.modelcontextprotocol/clientCapabilities": {}}


def _token(db, user, redirect_uris) -> str:
    client_id = f"client-{uuid.uuid4().hex[:8]}"
    scopes = ["postory:read", "postory:drafts", "postory:publish"]
    db.add(McpOAuthGrant(id=uuid.uuid4(), user_id=user.id, client_id=client_id, scopes=scopes,
                         token_version=user.token_version or 0))
    db.add(McpOAuthClient(client_id=client_id, client_data={
        "client_id": client_id, "client_name": "Claude", "redirect_uris": redirect_uris,
        "scope": " ".join(scopes)}))
    db.flush()
    grant = db.query(McpOAuthGrant).filter_by(client_id=client_id).one()
    return create_access_token(str(user.id), is_admin=False, status=user.status,
                               token_version=user.token_version or 0, purpose="mcp", extra={
                                   "cid": client_id, "gid": str(grant.id), "scp": " ".join(scopes),
                                   "aud": mcp_resource(), "iss": mcp_issuer(),
                                   SCOPE_VOCAB_CLAIM: SCOPE_VOCAB_VERSION})


async def _rpc(bearer: str, method: str, params: dict | None = None, name: str | None = None,
               path: str = "/mcp/claude") -> dict:
    from fastapi import FastAPI

    from app.mcp.resource_paths import install_mcp_routes
    from app.mcp.server import auth_provider, build_mcp_http_app

    headers = {"Authorization": f"Bearer {bearer}", "Content-Type": "application/json",
               "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": MODERN,
               "Mcp-Method": method}
    if name:
        headers["Mcp-Name"] = name
    mcp_app = build_mcp_http_app()
    host = FastAPI()
    install_mcp_routes(host, mcp_app, auth_provider)
    async with mcp_app.router.lifespan_context(mcp_app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(host), base_url="http://test") as client:
            response = await client.post(path, headers=headers, content=json.dumps(
                {"jsonrpc": "2.0", "id": 1, "method": method, "params": {**(params or {}), "_meta": META}}))
    assert response.status_code == 200, response.text
    return response.json()["result"]

def _chars(tools: list) -> int:
    return sum(len(json.dumps({k: v for k, v in t.items() if k != "_meta"}, separators=(",", ":"))) for t in tools)


@pytest.mark.db
async def test_an_api_key_keeps_the_full_catalog(db, fake_redis):
    user = make_user(db)
    _, key = api_keys.create_key(db, user, name="n8n", scopes=[])
    tools = (await _rpc(key, "tools/list", path="/mcp"))["tools"]
    assert {t["name"] for t in tools} == set(TOOL_MANIFEST)


# --------------------------------------------------------------------------- #
# The served texts
# --------------------------------------------------------------------------- #
def _served(tool: str) -> str:
    import app.mcp.server  # noqa: F401 — registers the manifest

    return inspect.cleandoc(TOOL_MANIFEST[tool].fn.__doc__ or "")


def test_every_description_naming_a_hidden_tool_has_a_claude_text():
    """A new pointer at an image tool without its Claude text fails here."""
    import app.mcp.server  # noqa: F401

    naming = {name for name in TOOL_MANIFEST if name not in HIDDEN
              and any(hidden in _served(name) for hidden in HIDDEN)}
    assert naming <= set(claude_catalog.NO_IMAGE_GENERATION), naming - set(claude_catalog.NO_IMAGE_GENERATION)


async def test_instructions_prompts_and_cards_offer_no_image_generation_to_anyone():
    from app.mcp.server import MCP_INSTRUCTIONS, mcp
    from app.mcp.widgets import WIDGETS

    words = MCP_INSTRUCTIONS.lower().replace("`generate_post`", "")  # the post writer, which Claude keeps
    assert "generat" not in words and "ai image" not in words
    for prompt in await mcp.list_prompts():
        text = " ".join(filter(None, (prompt.description, inspect.getsource(prompt.fn) if getattr(prompt, "fn", None)
                                      else "")))
        assert not any(hidden in text for hidden in HIDDEN), prompt.name
    assert "AI image" not in WIDGETS["media"].description


def test_the_media_card_offers_generation_only_where_the_tools_are():
    from app.mcp.widgets import PAYLOAD_KEY, widget_result

    body = {"items": [], "folders": [], "total": 0, "has_more": False}
    offered, _ = widget_result("list_media_library", body, {})
    assert offered[PAYLOAD_KEY]["generate"] is True
    claude, _ = widget_result("list_media_library", body, {}, image_generation=False)
    assert "generate" not in claude[PAYLOAD_KEY]


async def test_the_card_host_path_filters_for_claude_only(fake_redis, monkeypatch):
    from fastmcp import Client, FastMCP

    from app.mcp.server import register_tools

    server = FastMCP("claude-catalog-test", middleware=[card_host.CardHostMiddleware()])
    register_tools(server)
    for claude, expected in ((True, set(TOOL_MANIFEST) - HIDDEN), (False, set(TOOL_MANIFEST))):
        monkeypatch.setattr(claude_catalog, "request_is_claude", lambda claude=claude: claude)
        async with Client(server) as client:
            assert {t.name for t in await client.list_tools()} == expected


def test_a_voice_refused_in_the_directory_connector_is_told_as_a_voice():
    said = claude_catalog.refusal("generate_voice")
    assert "AI voice" in str(said) and "image" not in str(said)


@pytest.mark.db
async def test_the_directory_address_knows_writing_skills_alone(db, fake_redis):
    """No picture or video skill there, by list, name, save or delete; ``/mcp`` keeps them all."""
    user = make_user(db)
    bearer = _token(db, user, [CLAUDE_CALLBACK])

    async def call(tool: str, args: dict, path: str = "/mcp/claude") -> tuple[bool, dict]:
        result = await _rpc(bearer, "tools/call", {"name": tool, "arguments": args}, name=tool, path=path)
        return bool(result.get("isError")), json.loads(result["content"][0]["text"])

    full = (await call("list_skills", {}, "/mcp"))[1]
    assert {s["kind"] for s in full["skills"]} >= {"general", "image"} and full["built_in"]
    error, listed = await call("list_skills", {})
    assert not error and listed["built_in"] == [] and {s["kind"] for s in listed["skills"]} == {"general"}
    assert listed["count"] == len(listed["skills"])
    for tool, args in (("list_skills", {"skill": "video-director"}), ("list_skills", {"skill": "create-character"}),
                       ("save_skill", {"skill": "create-character", "name": "x"}),
                       ("delete_skill", {"skill": "create-character"})):
        error, body = await call(tool, args)
        assert error and body["code"] == "not_found", (tool, body)
        assert "create-character" not in [s["slug"] for s in body["skills"]]
    error, body = await call("save_skill", {"name": "Clips", "instructions": "x", "kind": "video"})
    assert error and body["code"] == "not_offered_in_claude"
    error, saved = await call("save_skill", {"name": "Hook first", "instructions": "Open with the hook."})
    assert not error and saved["skill"]["kind"] == "general"
