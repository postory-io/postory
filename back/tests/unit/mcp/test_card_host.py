"""A client that draws no card gets the facts, not "the card above"
(``app/mcp/card_host.py``).

* every card sentence of :data:`card_host.NO_CARD` is in its tool's served
  description exactly once, and its replacement names no card;
* the verdict: the UI extension declared, or a hosted card app (Claude,
  ChatGPT) — else no cards; nothing known keeps the card texts;
* over the wire: a handshake without the extension, then ``tools/list``,
  serves the plain texts; a card host keeps them.
"""

from __future__ import annotations

import inspect
from types import SimpleNamespace

import pytest
from fastmcp import Client, FastMCP

from app.mcp import card_host
from app.mcp.registry import TOOL_MANIFEST
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)


def _served(tool: str) -> str:
    import app.mcp.server  # noqa: F401 — registers the manifest

    return inspect.cleandoc(TOOL_MANIFEST[tool].fn.__doc__ or "")


@pytest.mark.parametrize("tool", sorted(card_host.NO_CARD))
def test_every_card_sentence_is_served_once_and_its_plain_text_names_no_card(tool):
    description = _served(tool)
    for card, plain in card_host.NO_CARD[tool]:
        assert len(card_host._pattern(card).findall(description)) == 1, (tool, card)
        assert "card" not in plain.lower()
    plain_text = card_host.plain_description(tool, description)
    assert "sees a card" not in plain_text and "calendar card" not in plain_text
    assert len(plain_text) <= 2048


def test_every_card_tools_card_sentence_has_a_plain_one():
    """A card tool whose description tells the model a card is shown is in
    NO_CARD — a new card sentence without its replacement fails here."""
    import app.mcp.server  # noqa: F401

    told = {name for name in TOOL_MANIFEST if "sees a card" in " ".join(_served(name).split())
            or "sees a calendar card" in " ".join(_served(name).split())}
    assert told <= set(card_host.NO_CARD), told - set(card_host.NO_CARD)


def _params(extensions=None, *, caps=True):
    if not caps:
        return SimpleNamespace(capabilities=None)
    return SimpleNamespace(capabilities=SimpleNamespace(extensions=extensions))


def test_the_ui_extension_is_what_a_card_host_declares():
    assert card_host.declares_ui(_params({card_host.UI_EXTENSION: {"mimeTypes": ["text/html;profile=mcp-app"]}}))
    assert card_host.declares_ui(_params({})) is False
    assert card_host.declares_ui(_params(None)) is False
    assert card_host.declares_ui(_params(caps=False)) is None
    assert card_host.declares_ui(None) is None


def test_the_verdict(monkeypatch):
    families = {"claude-web": "claude", "chatgpt-1": "chatgpt", "cli": "claude_code", "codex": "codex"}
    monkeypatch.setattr(card_host, "_family", families.get)
    assert card_host.verdict("cli", True) is True
    assert card_host.verdict("cli", False) is False
    assert card_host.verdict("codex", False) is False
    # The hosted card apps draw cards whether or not they declare it.
    assert card_host.verdict("claude-web", False) is True
    assert card_host.verdict("chatgpt-1", False) is True
    assert card_host.verdict(None, False) is False
    assert card_host.verdict("cli", None) is None


def test_a_handshake_verdict_is_kept_per_client(fake_redis, monkeypatch):
    monkeypatch.setattr(card_host, "_family", lambda cid: "codex")
    card_host.remember("c1", False)
    card_host.remember("c2", True)
    card_host.remember("c3", None)  # no capabilities: nothing kept
    assert card_host.stored("c1") is False and card_host.stored("c2") is True
    assert card_host.stored("c3") is None and card_host.stored(None) is None
    assert 0 < fake_redis.ttl("mcp:card_host:c1") <= card_host.TTL_S


def _server() -> FastMCP:
    from app.mcp.server import register_tools

    server = FastMCP("card-host-test", middleware=[card_host.CardHostMiddleware()])
    register_tools(server)
    return server


async def _descriptions() -> dict[str, str]:
    async with Client(_server()) as client:
        return {tool.name: tool.description or "" for tool in await client.list_tools()}


async def test_a_client_without_the_extension_is_served_the_plain_texts(fake_redis, monkeypatch):
    monkeypatch.setattr(card_host, "_client_id", lambda: "codex-client")
    monkeypatch.setattr(card_host, "_family", lambda cid: "codex")
    served = await _descriptions()
    assert "sees a card" not in served["list_media_library"]
    assert "List the files: name, type, folder." in served["list_media_library"]
    assert "only the count or empty status" not in served["list_media_library"]
    description = " ".join(served["list_media_library"].split())
    assert "Give file links only on explicit request, using actual returned `url` values." in description
    assert "List the posts briefly, soonest first" in served["list_scheduled"]
    assert "calendar card" not in served["list_scheduled"]
    assert "give the user the `permalink`." in served["publish_draft"]


@pytest.mark.parametrize("family", ["claude", "chatgpt"])
async def test_a_card_host_keeps_the_card_texts(fake_redis, monkeypatch, family):
    monkeypatch.setattr(card_host, "_client_id", lambda: f"{family}-web")
    monkeypatch.setattr(card_host, "_family", lambda cid: family)
    served = await _descriptions()
    description = " ".join(served["list_media_library"].split())
    assert "For a browse or show request, give only the count or empty status in one line." in description
    assert "Answer explicit questions about files, folders, alt text or usage from the returned fields." in description
    assert "No extra file lists, thumbnails, Markdown images, image groups, image search or generation." in description
    assert "Give file links only on explicit request, using actual returned `url` values." in description


async def test_nothing_known_keeps_the_card_texts(fake_redis, monkeypatch):
    async def unknown(context):
        return None

    monkeypatch.setattr(card_host, "renders_cards", unknown)
    served = await _descriptions()
    assert "The user sees a card. For a browse or show request" in " ".join(served["list_media_library"].split())


@pytest.mark.parametrize("family, told", [("chatgpt", True), ("claude", False), ("codex", False)])
async def test_only_chatgpt_is_told_to_have_pictures_asked_by_name(fake_redis, monkeypatch, family, told):
    """Its own image maker takes a message about a picture that does not mention @Postory (live 12-12)."""
    monkeypatch.setattr(card_host, "_client_id", lambda: f"{family}-web")
    monkeypatch.setattr(card_host, "_family", lambda cid: family)
    async with Client(_server()) as client:
        shaken = client.instructions or ""
    # First: ChatGPT shows its model only the opening of the instructions (live 12-12).
    assert shaken.startswith(card_host.CHATGPT_MENTION) is told
