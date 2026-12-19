"""What an AI app reads of AI post generation: when the paid
``generate_post`` is the call and when ``create_draft`` is."""

from __future__ import annotations

import pytest

from app.edition_text import SELLS
from app.mcp import claude_catalog
from app.mcp.registry import TOOL_MANIFEST
from tests.support.repo import REPO_ROOT

GENERATION = ("generate_post", "get_generation", "list_generation_options")


def _text(key: str) -> str:
    from app.mcp.server import MCP_INSTRUCTIONS

    return MCP_INSTRUCTIONS if key == "instructions" else TOOL_MANIFEST[key].fn.__doc__


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_a_ready_text_goes_to_create_draft_and_only_postory_writing_is_paid():
    """An edition that sells nothing names no charge (``edition_doc``)."""
    paid, draft = _flat(_text("generate_post")), _flat(_text("create_draft"))
    charge = ", no AI charge" if SELLS else ""
    assert ("PAID" in paid) == SELLS and "Only when the user asks that Postory write" in paid
    assert f"Text already written, the user's or yours: `create_draft`{charge}." in paid
    assert draft.startswith(
        f"Save a written post or thread as a draft ({'no AI charge; ' if SELLS else ''}Postory's AI: `generate_post`)"
    )
    assert f"`generate_post`{' (paid)' if SELLS else ''}: only when asked that Postory write." in _text("instructions")


def test_the_paid_tool_is_a_destructive_open_world_write():
    """Its words may schedule, ``reply_to`` rewrites its drafts, it reads links."""
    spec = TOOL_MANIFEST["generate_post"]
    assert (spec.read_only, spec.destructive, spec.open_world) == (False, True, True)
    for name in ("get_generation", "list_generation_options"):
        assert TOOL_MANIFEST[name].read_only and not TOOL_MANIFEST[name].destructive


@pytest.mark.parametrize("name", GENERATION)
def test_claude_reads_no_ai_image_in_them(name):
    text = claude_catalog.rewrite(TOOL_MANIFEST[name].fn.__doc__, claude_catalog.NO_IMAGE_GENERATION.get(name, ()))
    assert "AI image" not in text and "`image`" not in text


