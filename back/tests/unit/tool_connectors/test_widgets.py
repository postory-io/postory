"""Our own service's card in the chat (``tool_connectors.widgets``): what a call keeps for it, who gets one, and the
document the page frames."""

from __future__ import annotations

import uuid

import pytest

from app.models.tool_connector import ToolConnectorCall
from app.services.tool_connectors import widgets
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.tool_connectors.broker_support import World

pytestmark = pytest.mark.db

KEY = "socialscraper/media"
URI = "ui://socialscraper/media.1.html"
DRAWN = {"files": [], "words": {"lines": [["0:00", "Hello"]]}}


def _page(uri: str, hosts: list) -> dict:
    return {"uri": uri, "mimeType": widgets.MIME, "text": "<!DOCTYPE html><html><head><title>t</title></head><body></body></html>",
            "_meta": {"ui": {"csp": {"resourceDomains": hosts}}}}


@pytest.fixture()
def world(db, server, fake_redis):
    w = World(db, server, fake_redis)
    w.mcp.tools[0] = {**w.mcp.tools[0], "_meta": {"ui": {"resourceUri": URI}}}
    w.connect()
    w.mcp.answer = lambda params: {"content": [{"type": "text", "text": "Hello"}], "_meta": {KEY: DRAWN, "other": 1}}
    w.mcp.resources[URI] = _page(URI, ["https://api.example.com", "https://x.com; script-src *", "http://plain.example"])
    return w


async def _call(world, db, tool="read_doc"):
    sid, call_id = world.chat(), uuid.uuid4()
    turn = world.turn(sid)
    out = await world.call(tool, session_id=sid, turn_id=turn, call_id=call_id)
    db.expire_all()
    again = await world.call(tool, session_id=sid, turn_id=turn, call_id=call_id)
    return out, again, db.query(ToolConnectorCall).filter_by(call_id=call_id).one()


async def test_our_own_service_draws_its_card_and_its_document_is_read_once(world, db, monkeypatch):
    world.make_own(monkeypatch)
    out, again, row = await _call(world, db)
    assert out["widget"] is True and again["widget"] is True and "Hello" in out["result"]
    view = widgets.view(row)
    assert view["data"] == {KEY: DRAWN}
    # Only whole https origins pass into the policy; it comes before anything the document loads.
    head, rest = view["html"].split("<title>")
    assert "script-src &#x27;unsafe-inline&#x27;" in head and "default-src &#x27;none&#x27;" in head
    assert "https://api.example.com;" in head and "x.com" not in head and "plain.example" not in head
    await _call(world, db)
    assert world.mcp.reads == [URI]
    # A new release's card has a new address.
    newer = "ui://socialscraper/media.2.html"
    world.mcp.tools[0] = {**world.mcp.tools[0], "_meta": {"ui": {"resourceUri": newer}}}
    world.mcp.resources[newer] = _page(newer, [])
    await _call(world, db)
    assert world.mcp.reads == [URI, newer]


async def test_another_server_gets_no_card_and_a_card_that_cannot_be_read_costs_no_answer(world, db, monkeypatch):
    out, _, row = await _call(world, db)
    assert out["outcome"] == "ok" and "widget" not in out and widgets.view(row) is None and world.mcp.reads == []
    world.make_own(monkeypatch)
    world.mcp.resources.clear()
    out, _, row = await _call(world, db)
    assert out["outcome"] == "ok" and "Hello" in out["result"] and "widget" not in out and widgets.view(row) is None


async def test_an_answer_too_large_for_the_chat_shows_no_card(world, db, monkeypatch):
    world.make_own(monkeypatch)
    monkeypatch.setattr(widgets, "DATA_LIMIT_BYTES", 10)
    out, _, _ = await _call(world, db)
    assert out["outcome"] == "ok" and "widget" not in out
