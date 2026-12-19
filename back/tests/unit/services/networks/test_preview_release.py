"""A network in preview (``release = "preview"``): in the registry,
but seen and used only by admins and app reviewers until its platform approves
the app — refused with ``network_not_available`` at every entry point:
``GET /api/networks``, the connect routes, MCP and REST v1, and delivery.
"""

from __future__ import annotations

import httpx
import pytest
from fastapi import HTTPException
from fastmcp.exceptions import ToolError

from app.mcp.scopes import SCOPE_PUBLISH
from app.services import api_keys
from app.services import publish_failure_codes as failure_codes
from app.services.networks import registry
from app.services.networks.base import Capabilities, MediaRules, NetworkProvider, TextRules
from app.services.networks.registry import NETWORK_NOT_AVAILABLE, network_available, publish_platforms
from app.services.networks.settings_models import NetworkSettings
from tests.factories import auth_headers, make_connection, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._media_support import error

pytestmark = pytest.mark.db


class _Settings(NetworkSettings):
    pass


class _Preview(NetworkProvider):
    """A network still in its platform's app review."""

    platform = "preview_test"
    label = "Preview Test"
    release = "preview"
    order = 60
    text = TextRules(counting="code_points", limit=500)
    media = MediaRules(max_items_per_part=1, max_images=1, max_videos=0, max_gifs=0,
                       mix_images_and_video=False)
    capabilities = Capabilities()
    settings_model = _Settings

    async def publish_part(self, db, req) -> dict:
        return {"platform_post_id": "sent"}


@pytest.fixture
def preview(monkeypatch):
    monkeypatch.setitem(registry.PROVIDERS, _Preview.platform, _Preview())
    return _Preview.platform


@pytest.fixture
def people(db):
    return {
        "normal": make_user(db),
        "admin": make_user(db, is_admin=True),
        "reviewer": make_user(db, is_app_reviewer=True),
    }


ALLOWED = ("admin", "reviewer")


def test_only_admins_and_reviewers_may_use_a_preview_network(preview, people):
    assert not network_available(people["normal"], preview)
    assert not network_available(None, preview)
    for who in ALLOWED:
        assert network_available(people[who], preview)
    # The public networks stay open to everyone; off the registry is no network.
    assert all(network_available(people["normal"], p) for p in publish_platforms())
    assert not network_available(people["admin"], "no_such_network")
    assert preview not in publish_platforms() and preview not in publish_platforms(people["normal"])
    assert preview in publish_platforms(people["reviewer"])


def test_the_catalog_lists_a_preview_network_per_user(client, preview, people):
    def listed(who):
        body = client.get("/api/networks", headers=auth_headers(people[who])).json()
        return {n["platform"]: n for n in body["networks"]}

    assert preview not in listed("normal")
    assert listed("normal")["x"]["release"] == "public"
    for who in ALLOWED:
        assert listed(who)[preview]["release"] == "preview"
    # The frozen contract (no user) holds the public networks only.
    from app.services.networks.catalog import networks_catalog

    assert preview not in {n["platform"] for n in networks_catalog()["networks"]}


def test_instagram_and_facebook_are_public_for_every_user(client, people):
    """Instagram and Facebook were in preview until Meta approved the app:
    every user now sees both networks, none of them writing-only."""
    def body(who):
        return client.get("/api/networks", headers=auth_headers(people[who])).json()

    for who in ("normal", *ALLOWED):
        seen = {n["platform"]: n for n in body(who)["networks"]}
        assert seen["instagram"]["release"] == seen["facebook"]["release"] == "public"
        assert seen["instagram"]["limits"]["base"] == 2200
        assert [t["id"] for t in seen["instagram"]["post_types"]] == ["post", "carousel", "reel", "story"]
        assert body(who)["writing_only_limits"] == {}


def test_a_connect_route_refuses_a_preview_network(client, monkeypatch, people):
    from app.api.routes import connectors

    monkeypatch.setattr(registry.PROVIDERS["linkedin"], "release", "preview")
    monkeypatch.setattr(connectors, "get_linkedin_auth_url", lambda user_id: {"auth_url": "https://l", "state": "s"})

    refused = client.get("/api/accounts/linkedin/auth-url", headers=auth_headers(people["normal"]))
    assert refused.status_code == 403
    assert refused.json()["code"] == NETWORK_NOT_AVAILABLE and refused.json()["platform"] == "linkedin"
    callback = client.post("/api/accounts/linkedin/callback", headers=auth_headers(people["normal"]),
                           json={"code": "c", "state": "s"})
    assert callback.status_code == 403 and callback.json()["code"] == NETWORK_NOT_AVAILABLE
    for who in ALLOWED:
        assert client.get("/api/accounts/linkedin/auth-url", headers=auth_headers(people[who])).status_code == 200


async def test_mcp_connect_link_refuses_a_preview_network_with_its_code(db, fake_redis, monkeypatch, preview, people):
    from app.mcp.tools_accounts import ConnectNetwork, get_connect_link
    from pydantic import TypeAdapter

    # The tool's schema names the public networks alone.
    assert preview not in TypeAdapter(ConnectNetwork).json_schema()["enum"]
    as_caller(monkeypatch, db, people["normal"])
    with pytest.raises(ToolError) as raised:
        await get_connect_link(network=preview)
    assert error(raised)["code"] == NETWORK_NOT_AVAILABLE
    with pytest.raises(ToolError) as raised:
        await get_connect_link(network="no_such_network")
    assert error(raised)["code"] == "invalid_argument"

    for who in ALLOWED:
        as_caller(monkeypatch, db, people[who])
        body = await get_connect_link(network=preview)
        assert body["network"] == preview and body["connect_url"].endswith(f"?connect={preview}")


async def _v1(app, method: str, path: str, key: str, json=None) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as http:
        return await http.request(method, path, headers={"Authorization": f"Bearer {key}"}, json=json)


async def test_v1_refuses_a_preview_network_and_its_account(fastapi_app, db, fake_redis, preview, people):
    normal = people["normal"]
    _, key = api_keys.create_key(db, normal, name="script", scopes=[SCOPE_PUBLISH])

    link = await _v1(fastapi_app, "GET", f"/api/v1/networks/{preview}/connect-link", key)
    assert link.status_code == 403 and link.json()["code"] == NETWORK_NOT_AVAILABLE

    # An account left on it (an app reviewer flag since removed) is refused by name.
    make_x_connection(db, normal, platform_user_id="x1", platform_username="mine")
    account = make_connection(db, normal, platform=preview, platform_user_id="p1", platform_username="kept")
    draft = await _v1(fastapi_app, "POST", "/api/v1/drafts", key,
                      {"parts": [{"text": "hi"}], "connection_ids": [str(account.id)]})
    assert draft.status_code == 403 and draft.json()["code"] == NETWORK_NOT_AVAILABLE

    _, reviewer_key = api_keys.create_key(db, people["reviewer"], name="script", scopes=[SCOPE_PUBLISH])
    allowed = await _v1(fastapi_app, "GET", f"/api/v1/networks/{preview}/connect-link", reviewer_key)
    assert allowed.status_code == 200 and allowed.json()["network"] == preview


async def test_delivery_refuses_a_preview_network_without_calling_it_a_broken_grant(db, preview, people):
    from app.services.publish.delivery import publish_part
    from app.tasks.publisher.failures import _is_mcp_authorization_error

    def send(user):
        return publish_part(db, platform=preview, user_id=user.id, connection_id=user.id, text="hi",
                            post_id=None, media_ids=None, reply_to=None, is_first=True)

    with pytest.raises(HTTPException) as raised:
        await send(people["normal"])
    assert raised.value.status_code == 403 and raised.value.code == NETWORK_NOT_AVAILABLE
    # Terminal and ours: the row says Postory does not publish there, not "reconnect".
    assert failure_codes.carried_code(raised.value) == failure_codes.UNSUPPORTED_PLATFORM
    assert _is_mcp_authorization_error(raised.value)

    for who in ALLOWED:
        assert await send(people[who]) == {"platform_post_id": "sent"}
