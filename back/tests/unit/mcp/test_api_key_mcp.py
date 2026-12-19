"""A ``pst_`` API key at ``/mcp``: it lists the tools and calls
them as its user, with the grant's scope, pause and revoke honoured exactly as
for an AI app; and revoking a key cancels what it queued."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import httpx
import pytest

from app.mcp.registry import TOOL_MANIFEST
from app.mcp.scopes import SCOPE_PUBLISH
from app.mcp.server import build_mcp_http_app
from app.models.mcp_oauth import McpAuditEvent, McpOAuthGrant
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.services import api_keys
from tests.factories import make_post, make_publish_task, make_scheduled_post, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

MODERN = "2026-07-28"
META = {"io.modelcontextprotocol/protocolVersion": MODERN, "io.modelcontextprotocol/clientCapabilities": {}}


async def _rpc(key: str, method: str, params: dict | None = None, name: str | None = None) -> httpx.Response:
    headers = {
        "Authorization": f"Bearer {key}", "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": MODERN, "Mcp-Method": method,
    }
    if name:
        headers["Mcp-Name"] = name
    app = build_mcp_http_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
            return await client.post("/", headers=headers, content=json.dumps(
                {"jsonrpc": "2.0", "id": 1, "method": method, "params": {**(params or {}), "_meta": META}}
            ))


async def _call(key: str, tool: str, **arguments) -> dict:
    response = await _rpc(key, "tools/call", {"name": tool, "arguments": arguments}, name=tool)
    assert response.status_code == 200, response.text
    return response.json()["result"]


async def test_a_key_lists_tools_and_calls_list_accounts_as_its_user(db, fake_redis):
    user = make_user(db)
    make_x_connection(db, user, platform_user_id="1", platform_username="keyowner")
    row, key = api_keys.create_key(db, user, name="n8n", scopes=[])

    listed = await _rpc(key, "tools/list")
    assert listed.status_code == 200, listed.text
    assert {t["name"] for t in listed.json()["result"]["tools"]} == set(TOOL_MANIFEST)

    result = await _call(key, "list_accounts")
    assert not result.get("isError"), result
    body = json.loads(result["content"][0]["text"])
    assert body["acting_as"]["postory"] == user.email
    assert "keyowner" in json.dumps(body)

    (audit,) = db.query(McpAuditEvent).filter(
        McpAuditEvent.user_id == user.id, McpAuditEvent.tool == "list_accounts"
    ).all()
    assert audit.client_id == f"apikey:{row['id']}"
    assert (audit.status, audit.transport) == ("ok", "mcp")


async def test_a_key_without_the_scope_is_refused_scope_required(db, fake_redis):
    user = make_user(db)
    make_x_connection(db, user, platform_user_id="1", platform_username="keyowner")
    _, key = api_keys.create_key(db, user, name="drafts only", scopes=[])

    result = await _call(key, "list_posts")  # needs "Read your account data"
    assert result.get("isError")
    refusal = json.loads(result["content"][0]["text"])
    assert refusal["code"] == "scope_required"
    # The way out is ticking it on this same key, not re-adding an app.
    assert refusal["settings_url"].endswith("/settings/api-keys")
    assert "API key" in refusal["message"] and "add it again" not in refusal["message"]
    assert "Edit permissions" in refusal["hint"]


async def test_a_paused_key_is_refused_per_call_not_disconnected(db, fake_redis):
    user = make_user(db)
    row, key = api_keys.create_key(db, user, name="paused", scopes=[])
    db.get(McpOAuthGrant, row["grant_id"]).paused_at = datetime.now(timezone.utc)
    db.flush()

    result = await _call(key, "list_accounts")
    assert result.get("isError")
    assert json.loads(result["content"][0]["text"])["code"] == "app_paused"


async def test_a_revoked_key_gets_401(db, fake_redis):
    user = make_user(db)
    row, key = api_keys.create_key(db, user, name="gone", scopes=[])
    api_keys.revoke_key(db, user, row["id"])

    response = await _rpc(key, "tools/list")
    assert response.status_code == 401
    body = response.json()
    assert body["error"] == "invalid_token"
    assert "API key is invalid or revoked" in body["error_description"]
    assert "MCP client" not in body["error_description"]
    assert body["settings_url"].endswith("/settings/api-keys")
    assert 'error="invalid_token"' in response.headers["www-authenticate"]


async def test_a_bad_oauth_token_keeps_fastmcps_401(db, fake_redis):
    response = await _rpc("not-a-key", "tools/list")
    assert response.status_code == 401
    assert "settings_url" not in response.json()


def test_revoking_a_key_cancels_its_queued_deliveries(db):
    from app.services.publish_credits import publish_cost

    user = make_user(db)
    conn = make_x_connection(db, user, platform_user_id="1", platform_username="keyowner")
    row, _ = api_keys.create_key(db, user, name="scheduler", scopes=[SCOPE_PUBLISH])
    grant_id = row["grant_id"]

    def queued(factory, **extra):
        post = make_post(db, user, content="Queued", social_connection_id=conn.id)
        return factory(
            db, user, post=post, connection=conn, created_via="mcp",
            mcp_grant_id=grant_id, mcp_grant_token_version=user.token_version or 0,
            confirmed_settings={"community_id": None, "share_with_followers": False,
                                "credits_per_delivery": publish_cost(user)},
            resolved_parts=[{"text": "Queued", "media_ids": []}], **extra,
        )

    direct = queued(make_publish_task)
    scheduled = queued(make_scheduled_post, parts_confirmed_at=datetime.now(timezone.utc))
    db.commit()

    revoked = api_keys.revoke_key(db, user, row["id"])

    assert revoked["cancelled_schedules"] == 2
    db.expire_all()
    assert db.get(PublishTask, direct.id).status == "failed"
    assert db.get(ScheduledPost, scheduled.id).status == "cancelled"
