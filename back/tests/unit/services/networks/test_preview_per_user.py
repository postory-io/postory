"""A network in preview is usable everywhere by whom it is open
to — an admin or an app reviewer — and by no one else.

The MCP operations, REST v1 and the Studio agent read the networks per call or
turn (``registry.acting_user``): an admin's Instagram or Facebook account is a
publishing account there; a normal user's MCP client and API key never see or
reach one (``network_not_available``); a tool's description stays public.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from fastmcp.exceptions import ToolError

from app.mcp.scopes import SCOPE_PUBLISH
from app.models.scheduled_post import ScheduledPost
from app.services import api_keys
from app.services.networks import registry
from app.services.networks.registry import NETWORK_NOT_AVAILABLE
from tests.factories import make_connection, make_credit_purchase, make_post, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._media_support import error
from tests.factories.credits import grant_channels

#: Instagram and Facebook are public since Meta's approval: the tests put them back in preview.
pytestmark = [pytest.mark.db, pytest.mark.usefixtures("meta_preview")]

PREVIEW = ("instagram", "facebook")


def _soon(minutes: int = 60) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


def _accounts(db, user) -> dict:
    """An X account and an Instagram and a Facebook one (left on a normal user:
    a reviewer flag since removed)."""
    make_credit_purchase(db, user, credits=100)
    # Two bought slots: three accounts, none suspended over the cap.
    for _ in range(2):
        grant_channels(db, user)
    return {
        "x": make_x_connection(db, user, platform_user_id=f"x-{user.id}", platform_username="me"),
        "instagram": make_connection(db, user, platform="instagram", platform_user_id=f"ig-{user.id}",
                                     platform_username="me.ig"),
        "facebook": make_connection(db, user, platform="facebook", platform_user_id=f"fb-{user.id}",
                                    platform_username="My Page"),
    }


@pytest.fixture
def people(db):
    return {
        "normal": make_user(db),
        "admin": make_user(db, is_admin=True),
        "reviewer": make_user(db, is_app_reviewer=True),
    }


ALLOWED = ("admin", "reviewer")


async def _v1(app, method: str, path: str, key: str, json=None) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as http:
        return await http.request(method, path, headers={"Authorization": f"Bearer {key}"}, json=json)


# --------------------------------------------------------------------------- #
# MCP
# --------------------------------------------------------------------------- #
async def test_mcp_never_shows_or_takes_a_preview_network_for_a_normal_user(db, fake_redis, monkeypatch, people):
    from app.mcp.tools_accounts import list_accounts
    from app.mcp.tools_drafts import create_draft
    from app.mcp.tools_mentions import search_mentions
    from app.mcp.tools_platform import get_platform_rules

    user = people["normal"]
    accounts = _accounts(db, user)
    as_caller(monkeypatch, db, user)

    listed = await list_accounts()
    assert {a["platform"] for a in listed["accounts"]} == {"x"}
    assert not set(PREVIEW) & set(str(listed).lower().split("'"))
    for network in PREVIEW:
        with pytest.raises(ToolError) as raised:
            await create_draft(parts=[{"text": "hi"}], connection_ids=[str(accounts[network].id)])
        assert error(raised)["code"] == NETWORK_NOT_AVAILABLE
        with pytest.raises(ToolError) as raised:
            await get_platform_rules(platform=network)
        assert error(raised)["code"] == NETWORK_NOT_AVAILABLE
        with pytest.raises(ToolError) as raised:
            await search_mentions(query="ann", platform=network)
        assert error(raised)["code"] == NETWORK_NOT_AVAILABLE


@pytest.mark.parametrize("who", ALLOWED)
async def test_mcp_lists_drafts_and_schedules_a_preview_account_for_admins_and_reviewers(
    db, fake_redis, monkeypatch, people, who
):
    from app.mcp.tools_accounts import list_accounts
    from app.mcp.tools_drafts import create_draft
    from app.mcp.tools_platform import get_platform_rules
    from app.mcp.tools_publish import schedule_draft

    user = people[who]
    accounts = _accounts(db, user)
    as_caller(monkeypatch, db, user)

    listed = await list_accounts()
    assert {a["platform"] for a in listed["accounts"]} == {"x", *PREVIEW}
    assert (await get_platform_rules(platform="instagram"))["platform"] == "instagram"

    drafted = await create_draft(parts=[{"text": "for the grid"}], connection_ids=[str(accounts["instagram"].id)])
    assert drafted["draft"]["connection_id"] == str(accounts["instagram"].id)

    page = await create_draft(parts=[{"text": "for the page"}], connection_ids=[str(accounts["facebook"].id)])
    body = await schedule_draft(post_id=page["draft"]["id"], scheduled_at=_soon())
    db.expire_all()
    row = db.get(ScheduledPost, body["scheduled_post_id"])
    assert row.social_connection_id == accounts["facebook"].id and row.status == "pending"


async def test_the_connect_tools_enum_names_preview_networks_only_to_whom_they_are_open(monkeypatch):
    """The registered schema is built at import, so this test reads the networks in preview there
    (Google Business Profile, Snapchat), not Instagram and Facebook put back by ``meta_preview``."""
    from app.mcp import tools_accounts
    from app.mcp.server import mcp

    PREVIEW = ("google_business", "snapchat")  # noqa: N806

    tool = await mcp.get_tool(tools_accounts.CONNECT_TOOL)
    assert not set(PREVIEW) & set(tool.parameters["properties"]["network"]["enum"])

    def served(**claims) -> list:
        token = SimpleNamespace(claims=claims)
        monkeypatch.setattr("fastmcp.server.dependencies.get_access_token", lambda: token)
        (out,) = tools_accounts.served_tools([tool])
        return out.parameters["properties"]["network"]["enum"]

    assert not set(PREVIEW) & set(served(is_admin=False))
    assert set(PREVIEW) <= set(served(is_admin=True))
    assert set(PREVIEW) <= set(served(is_app_reviewer=True))
    # The registered schema itself never changes.
    assert not set(PREVIEW) & set(tool.parameters["properties"]["network"]["enum"])


def test_descriptions_and_lists_read_outside_a_call_stay_public(people):
    from app.mcp import networks

    assert not set(PREVIEW) & set(networks.publish_platforms())
    with registry.acting_for(people["normal"]):
        assert not set(PREVIEW) & set(networks.publish_platforms())
    with registry.acting_for(people["admin"]):
        assert set(PREVIEW) <= set(networks.publish_platforms())
    assert not set(PREVIEW) & set(networks.publish_platforms())


# --------------------------------------------------------------------------- #
# REST v1
# --------------------------------------------------------------------------- #
async def test_v1_drafts_and_schedules_a_preview_account_only_for_whom_it_is_open(fastapi_app, db, fake_redis, people):
    normal = people["normal"]
    theirs = _accounts(db, normal)
    _, key = api_keys.create_key(db, normal, name="script", scopes=[SCOPE_PUBLISH])
    refused = await _v1(fastapi_app, "POST", "/api/v1/drafts", key,
                        {"parts": [{"text": "hi"}], "connection_ids": [str(theirs["facebook"].id)]})
    assert refused.status_code == 403 and refused.json()["code"] == NETWORK_NOT_AVAILABLE
    listed = await _v1(fastapi_app, "GET", "/api/v1/accounts", key)
    assert {a["platform"] for a in listed.json()["accounts"]} == {"x"}

    for who in ALLOWED:
        user = people[who]
        mine = _accounts(db, user)
        _, key = api_keys.create_key(db, user, name="script", scopes=[SCOPE_PUBLISH])
        listed = await _v1(fastapi_app, "GET", "/api/v1/accounts", key)
        assert {a["platform"] for a in listed.json()["accounts"]} == {"x", *PREVIEW}
        draft = await _v1(fastapi_app, "POST", "/api/v1/drafts", key,
                          {"parts": [{"text": "hi"}], "connection_ids": [str(mine["instagram"].id)]})
        assert draft.status_code == 201, draft.text
        page = await _v1(fastapi_app, "POST", "/api/v1/drafts", key,
                         {"parts": [{"text": "hi"}], "connection_ids": [str(mine["facebook"].id)]})
        scheduled = await _v1(fastapi_app, "POST", f"/api/v1/drafts/{page.json()['draft']['id']}/schedule", key,
                              {"scheduled_at": _soon()})
        assert scheduled.status_code == 201, scheduled.text


# --------------------------------------------------------------------------- #
# The Studio agent
# --------------------------------------------------------------------------- #
def test_studio_places_and_schedules_a_preview_account_only_in_an_allowed_users_turn(db, fake_redis, people):
    from app.agents.shared import networks as agent_networks
    from app.agents.shared.connected_accounts import load_connected_accounts
    from app.services import studio_actions
    from app.services.studio_plan import chat_connections

    normal, admin = people["normal"], people["admin"]
    theirs, mine = _accounts(db, normal), _accounts(db, admin)

    # Outside a turn and in a normal user's: writing-only, as before.
    assert agent_networks.provider_of("instagram") is None
    with registry.acting_for(normal):
        assert agent_networks.provider_of("instagram") is None
        assert "facebook" not in agent_networks.platforms()
    assert {a["platform"] for a in load_connected_accounts(normal.id)} == {"x"}
    assert chat_connections(db, normal, [theirs["facebook"].id]) == []

    # An admin's turn: a provider, a connected account, a schedule.
    assert {a["platform"] for a in load_connected_accounts(admin.id)} == {"x", *PREVIEW}
    assert chat_connections(db, admin, [mine["facebook"].id]) == [mine["facebook"]]
    post = make_post(db, admin, content="for the page", social_connection_id=mine["facebook"].id)
    at = datetime.now(timezone.utc) + timedelta(hours=2)
    with registry.acting_for(admin):
        assert agent_networks.provider_of("instagram").platform == "instagram"
        assert {"instagram", "facebook"} <= set(agent_networks.platforms())
        (result,) = studio_actions.schedule(db, admin, post, [str(mine["facebook"].id)], at)
    assert result.ok and result.code == "scheduled", result
    # The same op in a normal user's turn on their left-over account is refused.
    theirs_post = make_post(db, normal, content="x", social_connection_id=theirs["facebook"].id)
    with registry.acting_for(normal):
        (refused,) = studio_actions.schedule(db, normal, theirs_post, [str(theirs["facebook"].id)], at)
    assert not refused.ok and refused.code in (NETWORK_NOT_AVAILABLE, "not_found")
    assert db.query(ScheduledPost).filter(ScheduledPost.user_id == normal.id).count() == 0


def test_a_studio_turn_acts_for_its_user(db, people):
    from app.services.agent_runner import _turn_user

    assert registry.preview_access(_turn_user(people["reviewer"].id))
    assert not registry.preview_access(_turn_user(people["normal"].id))
