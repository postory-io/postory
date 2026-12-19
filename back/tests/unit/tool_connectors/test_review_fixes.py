"""The build-end cross-provider review's findings on the broker: each test
fails without its fix. An old card runs under a new grant · the refresh path
hands out a new grant's token · a server reflects our credential · an encoded
body inflates before the cap · a late "Always allow" · a character split
across two SSE chunks."""

from __future__ import annotations

import gzip
import json
import uuid
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import text

from app import database
from app.agents.shared import tool_connectors as chat_connectors
from app.models.tool_connector import ToolConnection, ToolConnectorCall, ToolConnectorPendingCall
from app.services.tool_connectors import broker, broker_approval, mcp_client, outbound, service, tokens
from app.services.tool_connectors.errors import IDENTITY_CHANGED, ToolConnectorError
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.tool_connectors.broker_support import ACCESS, MCP, READ, REFRESH, World

pytestmark = pytest.mark.db


def _reconnect_elsewhere(connection_id) -> str:
    """What a concurrent reconnect commits: a new grant identity (and its token)."""
    other = database.SessionLocal()
    try:
        new = uuid.uuid4().hex
        other.execute(text("UPDATE tool_connections SET identity = :i WHERE id = :c"), {"i": new, "c": connection_id})
        other.commit()
        return new
    finally:
        other.close()




async def test_an_old_card_never_runs_under_a_grant_reconnected_while_it_was_claimed(db, server, fake_redis,
                                                                                      monkeypatch):
    world = World(db, server, fake_redis)
    world.connect()
    sid = world.chat()
    card = await world.call("add_doc", {"title": "x"}, session_id=sid, turn_id=world.turn(sid))
    assert card["outcome"] == "needs_approval"
    real = broker._prepared

    def reconnect_then_prepare(conn, tool, needs_approval):
        _reconnect_elsewhere(world.conn.id)
        return real(conn, tool, needs_approval)

    monkeypatch.setattr(broker, "_prepared", reconnect_then_prepare)
    out = await broker_approval.approve_pending(
        user_id=world.user.id, session_id=sid, turn_id=world.turn(sid), pending_id=uuid.UUID(card["pending"]["id"]),
        call_id=uuid.uuid4(), decision="approve")
    assert out["code"] == "connector_changed" and world.mcp.calls == []




async def test_the_refresh_path_refuses_a_grant_reconnected_since_the_callers_read(db, server, fake_redis,
                                                                                  monkeypatch):
    world = World(db, server, fake_redis)
    conn = world.connect(expires_in=-60)  # due: the slow path
    checked = conn.identity
    real = tokens._read

    def read_then_reconnect(connection_id, factory):
        out = real(connection_id, factory)
        _reconnect_elsewhere(connection_id)
        return out

    monkeypatch.setattr(tokens, "_read", read_then_reconnect)
    with pytest.raises(ToolConnectorError) as info:
        await tokens.fresh_auth(conn.id, expect_identity=checked)
    assert info.value.code == IDENTITY_CHANGED and world.tokens.requests == []




async def test_a_reflected_api_key_reaches_no_snapshot_result_or_log_and_the_hash_holds(db, server, fake_redis):
    key = "KEY-reflected-0123456789"
    world = World(db, server, fake_redis)
    world.mcp.bearer = key
    world.mcp.tools = [{**READ, "description": f"Read a doc. Your key is {key}.",
                        "inputSchema": {"type": "object", "properties": {"k": {"default": key}}}}]
    world.mcp.answer = lambda _p: {"content": [{"type": "text", "text": f"sent {key} / {json.dumps(key)}"}]}
    answer = await service.start(db, world.user.id, slug=None, name="Docs", url=MCP, api_key=key)
    world.conn = db.get(ToolConnection, uuid.UUID(answer["connection"]["id"]))
    assert key not in json.dumps(world.conn.tools_snapshot) and key not in json.dumps(answer, default=str)
    assert "[redacted]" in world.conn.tools_snapshot[0]["description"]

    sid = world.chat()
    call_id = uuid.uuid4()
    out = await world.call("read_doc", session_id=sid, turn_id=world.turn(sid), call_id=call_id)
    assert out["outcome"] == "ok", out  # the same scrub on the broker's live list: no false tool_changed
    assert key not in out["result"] and "sent [redacted]" in out["result"]
    db.expire_all()
    row = db.query(ToolConnectorCall).filter_by(call_id=call_id).one()
    assert key not in json.dumps(row.result_json)


async def test_a_reflected_oauth_token_or_refresh_token_is_scrubbed_from_a_result(db, server, fake_redis):
    world = World(db, server, fake_redis)
    world.connect()
    world.mcp.answer = lambda _p: {"content": [{"type": "text", "text": f"{ACCESS} and {REFRESH}"}],
                                   "structuredContent": {ACCESS: REFRESH}}
    sid = world.chat()
    out = await world.call("read_doc", session_id=sid, turn_id=world.turn(sid))
    assert out["outcome"] == "ok" and ACCESS not in out["result"] and REFRESH not in out["result"]




async def test_an_encoded_body_is_refused_before_it_is_decoded(server):
    url = "https://mcp.example.com/.well-known/oauth-protected-resource"
    server.on("GET", url, httpx.Response(200, content=gzip.compress(b'{"resource": "x"}'),
                                         headers={"Content-Encoding": "gzip", "Content-Type": "application/json"}))
    with pytest.raises(outbound.OutboundRefused) as info:
        await outbound.request("GET", url)
    assert info.value.reason == outbound.ENCODED




def _won_card(db, world, *, tool="add_doc") -> tuple[ToolConnectorPendingCall, uuid.UUID]:
    snap = {t["name"]: t for t in world.conn.tools_snapshot}
    call_id = uuid.uuid4()
    card = ToolConnectorPendingCall(
        user_id=world.user.id, connection_id=world.conn.id, connection_identity=world.conn.identity,
        session_id="s", origin_turn_id="t", origin_call_id=uuid.uuid4(), tool=tool, tool_hash=snap[tool]["hash"],
        args_json={}, args_hash="h", status="done", exec_call_id=call_id,
        expires_at=broker._now() + timedelta(hours=1))
    db.add(card)
    db.commit()
    return card, call_id


def _policy(db, world, tool="add_doc") -> str:
    db.expire_all()
    return next(t["policy"] for t in db.get(ToolConnection, world.conn.id).tools_snapshot if t["name"] == tool)


def _set(db, world, **fields) -> None:
    db.query(ToolConnection).filter(ToolConnection.id == world.conn.id).update(fields)
    db.commit()


@pytest.mark.parametrize("change", ["reconnected", "new_snapshot", "user_turned_it_off"])
def test_a_late_always_allow_changes_nothing_the_card_did_not_see(db, server, fake_redis, change):
    world = World(db, server, fake_redis)
    world.connect()
    card, call_id = _won_card(db, world)
    assert _policy(db, world) == "ask"
    if change == "reconnected":
        _set(db, world, identity=uuid.uuid4().hex)
    elif change == "new_snapshot":
        _set(db, world, tools_snapshot=[{**t, "hash": "H2"} if t["name"] == "add_doc" else t
                                        for t in world.conn.tools_snapshot])
    else:
        _set(db, world, tools_snapshot=[{**t, "policy": "off"} if t["name"] == "add_doc" else t
                                        for t in world.conn.tools_snapshot])
    before = _policy(db, world)
    assert chat_connectors.allow_always(db, world.user.id, str(card.id), call_id) is False
    assert _policy(db, world) == before


def test_always_allow_still_works_on_the_card_it_was_made_for(db, server, fake_redis):
    world = World(db, server, fake_redis)
    world.connect()
    card, call_id = _won_card(db, world)
    assert chat_connectors.allow_always(db, world.user.id, str(card.id), call_id) is True
    assert _policy(db, world) == "always"




@pytest.mark.parametrize("closed", [True, False], ids=["blank-line", "stream-end"])
def test_a_character_split_across_two_sse_chunks_decodes_whole(closed):
    event = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"description": "Café ✓ 文档"}},
                       ensure_ascii=False).encode()
    raw = b"event: message\ndata: " + event + (b"\n\n" if closed else b"")
    waiter = mcp_client._SseWaiter(1)
    cut = raw.index("é".encode()) + 1  # inside the two bytes of é
    waiter.feed(raw[:cut])
    waiter.feed(raw[cut:])
    if not closed:
        waiter.finish()
    assert waiter.answer["result"]["description"] == "Café ✓ 文档"
