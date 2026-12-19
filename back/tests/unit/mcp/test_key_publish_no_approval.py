"""A ``pst_`` key publishes with no approval and no yes to wait for.

A key's publish permission is the consent, so a script or an agent on a key never
stalls: the browser-approval setting does not apply to it, the preview says
``not_required``, and the texts served to a key client ask for nothing. A signed-in
AI app keeps the old rule.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.mcp import confirm_store, key_catalog, multi_publish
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
        for ask in ("next-message yes", "END YOUR TURN", "the user's next", "yes\nin chat", "user's yes"):
            assert ask not in text, (name, ask)
    assert set(key_catalog.REPLACEMENTS) - {key_catalog.INSTRUCTIONS_KEY} <= set(TOOL_MANIFEST)


def test_only_a_key_is_a_key():
    assert confirm_store.by_api_key(SimpleNamespace(credential="api_key"))
    assert not confirm_store.by_api_key(SimpleNamespace(credential="oauth"))
    assert confirm_store.approval_mode({"approved_via": "api_key"}) == "api_key"
    assert confirm_store.approval_mode({"approved_via": "chat"}) == "chat"
    assert confirm_store.approval_mode({}) == "browser"


def test_several_accounts_ask_a_key_for_nothing_and_an_app_for_a_yes():
    entry = {"ok": True, "approval_status": confirm_store.NOT_REQUIRED, "cost": {}}
    assert "yes" not in multi_publish._summary([entry, entry])["note"]
    chat = {**entry, "approval_status": confirm_store.NEEDS_CHAT_YES}
    assert "next message says yes" in multi_publish._summary([chat, chat])["note"]
