"""MCP ``search_mentions``: the composer's mention search for
an AI app, read-only. Outside calls stubbed (the X lookup by string, the
Bluesky AppView through a mock transport)."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import httpx
import pytest
from fastmcp.exceptions import ToolError

from app.mcp import server  # noqa: F401  (registers every tool in the manifest)
from app.mcp.registry import TOOL_MANIFEST
from app.mcp.scopes import SCOPE_DRAFTS, SCOPE_READ
from app.models.x_received_reply import XReceivedReply
from app.services.networks import mentions as net_mentions
from tests.factories import (
    make_bluesky_connection,
    make_threads_connection,
    make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db

LOOKUP = "app.services.x_connector_profile.fetch_x_user_by_username_status"


def _tool():
    return TOOL_MANIFEST["search_mentions"].fn


def _fan(db, conn, username="abby") -> None:
    db.add(XReceivedReply(
        user_id=conn.user_id, social_connection_id=conn.id, platform_post_id="10",
        parent_post_id="1", parent_kind="post", author_id="10", author_username=username,
        author_display_name="Abby", text="hi", posted_at=datetime(2026, 11, 1, tzinfo=timezone.utc),
    ))
    db.flush()


async def _no_lookup(handle, **_kw):
    raise AssertionError(f"unexpected X lookup for {handle}")


def test_the_tool_is_a_read_only_open_world_read():
    spec = TOOL_MANIFEST["search_mentions"]
    assert (spec.scope, spec.tool_class.value) == (SCOPE_READ, "READ")
    assert spec.open_world is True and spec.destructive is False
    assert spec.title == "Search mentions"


async def test_x_by_platform_reads_the_archive(db, fake_redis, monkeypatch):
    user = make_user(db)
    conn = make_x_connection(db, user, platform_user_id="1", platform_username="me_x")
    _fan(db, conn)
    monkeypatch.setattr(LOOKUP, _no_lookup)
    as_caller(monkeypatch, db, user)

    out = await _tool()(query="@ab", platform="x")

    assert out["account"]["connection_id"] == str(conn.id)
    assert (out["platform"], out["state"]) == ("x", "available")
    assert out["results"] == [{
        "handle": "abby", "display_name": "Abby", "avatar_url": None,
        "verified": False, "source": "archive",
    }]


async def test_x_without_the_data_scope_skips_the_archive(db, fake_redis, monkeypatch):
    user = make_user(db)
    conn = make_x_connection(db, user, platform_user_id="1", platform_username="me_x")
    _fan(db, conn, username="abbey_road")
    asked = []

    async def lookup(handle, **_kw):
        asked.append(handle)
        return {"username": "abbey_road", "name": "Abbey Road", "verified_type": None}, True

    monkeypatch.setattr(LOOKUP, lookup)
    as_caller(monkeypatch, db, user, scopes=[SCOPE_READ, SCOPE_DRAFTS])

    out = await _tool()(query="abbey_road", connection_id=str(conn.id))

    assert [(c["handle"], c["source"]) for c in out["results"]] == [("abbey_road", "lookup")]
    assert asked == ["abbey_road"]


async def test_bluesky_uses_the_typeahead(db, fake_redis, monkeypatch):
    user = make_user(db)
    conn = make_bluesky_connection(db, user, platform_user_id="did:plc:me", platform_username="me.bsky.social")
    seen = []

    def handler(request):
        seen.append(dict(request.url.params))
        return httpx.Response(200, json={"actors": [{"handle": "alice.bsky.social", "displayName": "Alice"}]})

    monkeypatch.setattr(
        net_mentions, "_bsky_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    as_caller(monkeypatch, db, user)

    out = await _tool()(query="ali", connection_id=str(conn.id))

    assert seen == [{"q": "ali", "limit": "10"}]
    assert [c["handle"] for c in out["results"]] == ["alice.bsky.social"]


async def test_threads_answers_not_available(db, fake_redis, monkeypatch):
    user = make_user(db)
    make_threads_connection(db, user, platform_user_id="t1", platform_username="me_threads")
    as_caller(monkeypatch, db, user)

    out = await _tool()(query="abc", platform="threads")

    assert (out["state"], out["results"]) == ("not_available_yet", [])


async def test_an_account_on_another_platform_is_refused(db, fake_redis, monkeypatch):
    user = make_user(db)
    bsky = make_bluesky_connection(db, user, platform_user_id="did:plc:b", platform_username="b.bsky.social")
    as_caller(monkeypatch, db, user)

    with pytest.raises(ToolError) as raised:
        await _tool()(query="abc", platform="x", connection_id=str(bsky.id))

    body = json.loads(str(raised.value))
    assert (body["code"], body["account_platform"]) == ("invalid_argument", "bluesky")


async def test_another_users_account_is_not_reachable(db, fake_redis, monkeypatch):
    owner = make_user(db)
    theirs = make_x_connection(db, owner, platform_user_id="9", platform_username="theirs")
    me = make_user(db)
    make_x_connection(db, me, platform_user_id="1", platform_username="me_x")
    as_caller(monkeypatch, db, me)

    with pytest.raises(ToolError) as raised:
        await _tool()(query="abc", connection_id=str(theirs.id))

    assert json.loads(str(raised.value))["code"] in {"not_found", "connection_not_found"}
