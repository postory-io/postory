"""A ``pst_`` key publishes with no approval and no yes to wait for.

A key's publish permission is the consent, so a script or an agent on a key never
stalls: the browser-approval setting does not apply to it, the preview says
``not_required``, and the texts served to a key client ask for nothing. In a signed-in
AI app the user's own ask is the yes, a scheduled
task's too: no text there makes it wait for a second one.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.api.v1_rest_text import REST_TEXT
from app.mcp import confirm_store, key_catalog, multi_publish, paid_quote, reply_plan_ops, reply_prep_ops, reply_send_ops
from app.mcp.publish_preview import chat_approval_text
from app.mcp.registry import TOOL_MANIFEST

pytestmark = pytest.mark.unit


async def _served() -> dict[str, str]:
    from app.mcp.server import MCP_INSTRUCTIONS, mcp

    tools = {tool.name: tool.description for tool in await mcp.list_tools(run_middleware=False)}
    return {key_catalog.INSTRUCTIONS_KEY: MCP_INSTRUCTIONS, **tools}


async def test_every_replaced_piece_is_still_in_the_registered_text():
    served = await _served()
    for name, pairs in key_catalog.REPLACEMENTS.items():
        for old, _ in pairs:
            assert old in served[name], f"{name}: the registered text moved; update mcp/key_catalog.py\n{old}"


async def test_a_key_client_is_told_to_wait_for_no_yes():
    served = await _served()
    for name in key_catalog.REPLACEMENTS:
        text = key_catalog.reworded(name, served[name])
        for ask in ("next-message yes", "END YOUR TURN", "the user's next"):
            assert ask not in text, (name, ask)
    assert set(key_catalog.REPLACEMENTS) - {key_catalog.INSTRUCTIONS_KEY} <= set(TOOL_MANIFEST)


def test_only_a_key_is_a_key():
    assert confirm_store.by_api_key(SimpleNamespace(credential="api_key"))
    assert not confirm_store.by_api_key(SimpleNamespace(credential="oauth"))
    assert confirm_store.approval_mode({"approved_via": "api_key"}) == "api_key"
    assert confirm_store.approval_mode({"approved_via": "chat"}) == "chat"
    assert confirm_store.approval_mode({}) == "browser"


async def test_no_text_makes_an_app_wait_for_a_second_yes():
    served = await _served()
    notes = (chat_approval_text({"credits_per_delivery": 3}), reply_plan_ops._CHAT_NOTE, reply_prep_ops.NOTE,
             reply_send_ops._DRAFT_CHANGED, REST_TEXT["reply_draft_changed"]["message"])
    for text in (*served.values(), *notes):
        for ask in ("next-message yes", "next message says yes", "end your turn", "same turn as", "explicit yes",
                    "explicitly say yes"):
            assert ask not in text, (ask, text[:80])
    # What was only drafted, or asked to be seen first, is still shown.
    assert "asked to see it first" in notes[0] and "asked for drafts" in notes[1]
    assert "send nothing until the user says so" in notes[2]


def test_a_paid_make_states_its_price_and_a_key_waits_for_nobody():
    app = paid_quote.approval(SimpleNamespace(credential="oauth"), show="the price", tool="generate_image", hint_id="image_quote")
    assert app["approval_status"] == "yes_or_prior_ask"
    assert "the price" in app["note"] and "scheduled task" in app["note"]
    key = paid_quote.approval(SimpleNamespace(credential="api_key"), show="the price", tool="generate_image", hint_id="image_quote")
    assert key["approval_status"] == "not_required" and "no yes to wait for" in key["note"]


def test_several_accounts_are_published_one_call_each():
    entry = {"ok": True, "approval_status": confirm_store.NOT_REQUIRED, "cost": {}}
    assert "yes" not in multi_publish._summary([entry, entry])["note"]
    paged = {**entry, "approval_url": "https://postory.io/x"}
    assert "approval_url" in multi_publish._summary([paged, paged])["note"]
