"""A named account on a network a capability-scoped tool does not take.

``accounts._one_of`` refused a LinkedIn channel named to the archive or the
received replies with the registry's web ``CodedHTTPException``; the chat
tools that reuse the MCP path expect our own refusals (``app.mcp.errors``),
so a Home-chat turn on a LinkedIn channel crashed. Now:

* LinkedIn + the archive → ``McpFailure`` ``capability_unsupported`` (the
  capability, the network) — a clean MCP refusal, and 422 with the same body
  on ``/api/v1``;
* a preview network (Instagram) named by a normal user →
  ``network_not_available``; the same call by an admin passes.
"""

from __future__ import annotations

import json

import httpx
import pytest
from fastmcp.exceptions import ToolError

from app.mcp import server  # noqa: F401  (registers every tool in the manifest)
from app.mcp.accounts import ARCHIVE_PLATFORMS, RECEIVED_PLATFORMS, read_connections
from app.mcp.auth import McpCaller
from app.mcp.errors import Denied, McpFailure
from app.mcp.registry import TOOL_MANIFEST
from app.mcp.scopes import SCOPE_DATA
from app.services import api_keys
from app.services.networks.registry import acting_for
from tests.factories import make_connection, make_linkedin_connection, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db


def _caller(user) -> McpCaller:
    return McpCaller(user_id=user.id, is_admin=bool(user.is_admin))


def _instagram(db, user):
    return make_connection(
        db, user, platform="instagram", platform_user_id="17841400000000001",
        platform_username="me", auth_version="oauth2", token_expires_at=None,
        access_token="ig-tok",
    )


@pytest.mark.parametrize("platforms, capability", [
    (ARCHIVE_PLATFORMS, "archive"), (RECEIVED_PLATFORMS, "replies"),
])
def test_linkedin_named_to_a_capability_it_lacks_is_our_refusal(db, platforms, capability):
    user = make_user(db)
    make_x_connection(db, user, platform_user_id="1")
    linkedin = make_linkedin_connection(db, user)

    with acting_for(user), pytest.raises(McpFailure) as refused:
        read_connections(db, _caller(user), linkedin.id, platforms=platforms)

    body = refused.value.to_dict()
    assert body["code"] == "capability_unsupported"
    assert body["capability"] == capability and body["network"] == "linkedin"
    assert body["connection_id"] == str(linkedin.id)
    assert body["message"] and "LinkedIn" in body["message"]


async def test_the_mcp_archive_tool_answers_capability_unsupported(db, fake_redis, monkeypatch):
    user = make_user(db)
    make_x_connection(db, user, platform_user_id="1")
    linkedin = make_linkedin_connection(db, user)
    as_caller(monkeypatch, db, user)

    with pytest.raises(ToolError) as refused:
        await TOOL_MANIFEST["list_posts"].fn(connection_id=str(linkedin.id), refresh=False)

    body = json.loads(str(refused.value))
    assert body["code"] == "capability_unsupported", body
    assert body["capability"] == "archive" and body["network"] == "linkedin"


async def test_rest_answers_422_with_the_same_body(fastapi_app, db, fake_redis):
    user = make_user(db)
    make_x_connection(db, user, platform_user_id="1")
    linkedin = make_linkedin_connection(db, user)
    _, key = api_keys.create_key(db, user, name="cap", scopes=[SCOPE_DATA])

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(fastapi_app), base_url="http://test",
        headers={"Authorization": f"Bearer {key}"},
    ) as client:
        resp = await client.get(
            "/api/v1/archive/posts", params={"connection_id": str(linkedin.id), "refresh": "false"},
        )

    assert resp.status_code == 422, resp.text
    body = resp.json()
    assert body["code"] == "capability_unsupported"
    assert body["capability"] == "archive" and body["network"] == "linkedin"
    assert body["connection_id"] == str(linkedin.id)


def test_a_preview_network_named_by_a_normal_user_is_not_available(db, meta_preview):
    user = make_user(db)
    make_x_connection(db, user, platform_user_id="1")
    instagram = _instagram(db, user)

    with acting_for(user), pytest.raises(Denied) as refused:
        read_connections(db, _caller(user), instagram.id, platforms=ARCHIVE_PLATFORMS)

    assert refused.value.code == "network_not_available"
    assert refused.value.fields["network"] == "instagram"


def test_the_same_call_by_an_admin_passes(db):
    admin = make_user(db, is_admin=True)
    make_x_connection(db, admin, platform_user_id="1")
    instagram = _instagram(db, admin)

    with acting_for(admin):
        [conn] = read_connections(db, _caller(admin), instagram.id, platforms=ARCHIVE_PLATFORMS)

    assert conn.id == instagram.id
