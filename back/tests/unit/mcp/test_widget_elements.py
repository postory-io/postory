"""The elements card: characters and places as pictures, not a list of names.

* ``list_elements`` draws every element in the user's order, ``save_element`` the one it
  saved; only what the card draws reaches it — no id, no file id;
* a picture only from Postory's own media; a deleted file draws the element's mark;
* a save that was refused draws nothing.
"""

from __future__ import annotations

import json

import pytest
from fastmcp import Client, FastMCP

from app.mcp import links
from app.mcp.result_middleware import StructuredContentStrip
from app.mcp.widgets import PAYLOAD_KEY, TOOL_WIDGET, WIDGETS
from app.mcp.widgets import payloads as P
from app.mcp.widgets.dev import cards_elements as fx
from app.mcp.widgets.pages import PAGE_KEYS
from app.mcp.widgets.payload_common import CLOCK_KEYS
from app.mcp.widgets.payloads_elements import ELEMENT_KEYS, ELEMENTS_KEYS, FILE_KEYS
from tests.unit.mcp._media_support import make_asset, store  # noqa: F401  (fixture import)
from tests.unit.mcp.test_elements_mcp import _item, owner  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)


def test_the_read_and_the_save_share_the_card():
    assert TOOL_WIDGET["list_elements"] is TOOL_WIDGET["save_element"] is WIDGETS["elements"]
    assert WIDGETS["elements"].display_only == ("save_element",)


def _res(tool, body, args, with_meta=True):
    return P.build_payload(tool, body, args)


def test_every_element_is_drawn_in_the_users_order_with_only_what_the_card_shows():
    drawn, _raw = fx.states(_res, lambda: None)
    card = drawn["full"]["result"]
    assert set(card) <= set(ELEMENTS_KEYS) | CLOCK_KEYS | PAGE_KEYS and card["mode"] == "list" and card["total"] == 7
    assert [e["slug"] for e in card["items"]] == [
        "mira", "teo", "kiln-studio", "kitchen", "speckled-mug", "mira-voice", "cta"]
    assert card["link"].endswith("/settings/elements")
    for element in card["items"]:
        assert set(element) <= set(ELEMENT_KEYS)
        assert all(set(f) <= set(FILE_KEYS) for f in element.get("files", []))
    mira = card["items"][0]
    assert len(mira["files"]) == 3 and mira["voice"] == "Mira's voice"
    assert mira["locations"] == ["Kiln Studio", "Kitchen by the window"]
    assert "files" not in card["items"][1], "no picture: the card draws the element's mark"
    assert "0f000000" not in json.dumps(card) and "0a300000" not in json.dumps(card)
    assert P.find_forbidden(card) == []
    assert drawn["saved"]["result"]["saved"] == "created" and drawn["saved"]["result"]["mode"] == "item"
    assert drawn["empty"]["result"]["items"] == []


def test_a_foreign_or_deleted_picture_never_reaches_the_card():
    files = [{"url": "https://evil.example/a.jpg", "media_type": "image", "available": True},
             {"url": "https://pbs.twimg.com/a.jpg", "media_type": "image", "available": False}]
    row = {"id": "0f000000-0000-4000-8000-000000000001", "slug": "a", "name": "A", "category": "nonsense",
           "text": "", "images": files}
    card = P.build_payload("list_elements", {"items": [row], "count": 1}, {})
    assert "evil" not in json.dumps(card) and "twimg" not in json.dumps(card)
    assert card["items"][0]["category"] == "other"


@pytest.mark.db
async def test_the_card_rides_beside_the_models_answer_over_the_wire(db, owner, store):
    from app.mcp.server import register_tools

    _item(db, owner, "Mira", category="character", asset_ids=[make_asset(db, owner, store, name="mira.png").id])
    server = FastMCP("elements-card", middleware=[StructuredContentStrip()])
    register_tools(server)
    async with Client(server) as client:
        listed = await client.call_tool("list_elements", {})
        refused = await client.call_tool("save_element", {"item": "nobody", "text": "x"}, raise_on_error=False)
    assert json.loads(listed.content[0].text)["count"] == 1 and listed.structured_content is None
    [element] = listed.meta[PAYLOAD_KEY]["items"]
    assert listed.meta[PAYLOAD_KEY]["link"] == links.elements_url()
    assert element["name"] == "Mira" and element["category"] == "character"
    assert PAYLOAD_KEY not in (refused.meta or {})
