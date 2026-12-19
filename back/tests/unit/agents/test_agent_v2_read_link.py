"""Agent v2 reads a link only when it needs it.

Prod: a message holding a video's title and description with two links meant as post text
spent ~7 s reading a link before the agent ran, then the agent wrote from the user's text. Pinned here:
v2's entry and source nodes read no link (no prefetch, no pre-read, no old-chat re-read); ``read_link``
reads one through the create path's read and stores it as the chat's source, or returns the failure;
a ``create`` from the same link reuses that read; a turn whose only work was a failed read stays free.
"""

from __future__ import annotations

import asyncio

import pytest
from google.adk.events import Event
from google.genai import types

from app.agents.graph.agent_v2 import adapters, executor, nodes as v2_nodes
from app.agents.graph.agent_v2.actions import CreateAction
from app.agents.graph.agent_v2.history import READ_TEXT_NOTE, _data_note
from app.agents.graph.agent_v2.prompt import own_post_link_facts
from app.agents.graph.agent_v2.tools import LINK_READ_KEY, link_read_this_turn, read_link
from app.agents.graph.pipeline import context as link_context
from app.agents.graph.pipeline import link_prefetch
from app.agents.graph.pipeline.chat_source import chat_source_facts
from app.agents.graph.pipeline.link_prefetch import LINK_READ_FAILED_KEY
from app.agents.shared.browser_capture import CAPTURE_KEY, capture_state, capture_turn
from app.agents.tools.link_tools.extract import SOURCE_READER_VERSION
from tests.support.fakes.graph import FakeCtx

pytestmark = pytest.mark.unit

URL = "https://example.com/pricing-for-indie-saas"
PAGE = ("Usage-based pricing shifts the risk onto the vendor: the customer pays for what they consumed last "
        "month, so a quiet month costs them nothing and revenue moves with their usage.")
MESSAGE = f"Pricing for indie SaaS\n\nThe whole story: {URL}\nMore at https://example.com/other"


class _Extractor:
    def __init__(self, ok: bool = True):
        self.ok, self.calls = ok, []

    async def __call__(self, url, state):
        self.calls.append(url)
        await asyncio.sleep(0)
        if not self.ok:
            return {"success": False, "error": "I couldn't open that page."}
        state["_parsed_content"] = PAGE
        state["_parsed_url"] = url
        state["_parsed_meta"] = {"v": 99, "source_type": "article", "original_length": len(PAGE),
                                 "cleaned_length": len(PAGE), "condensed": False}
        return {"success": True, "source_type": "article", "cleaned_length": len(PAGE)}


@pytest.fixture
def extractor(monkeypatch):
    stub = _Extractor()
    monkeypatch.setattr(link_context, "extract_link_content_impl", stub)
    monkeypatch.setattr("app.agents.tools.link_tools.extract.parsed_source_current",
                        lambda state: (state.get("_parsed_meta") or {}).get("v") == 99)
    monkeypatch.setattr(link_context, "parsed_source_current",
                        lambda state: (state.get("_parsed_meta") or {}).get("v") == 99)
    return stub


def _ctx(message: str = MESSAGE, **extra) -> FakeCtx:
    return FakeCtx({"posts": [], "_session_id": "s267", "_turn_message": message, **extra}, invocation_id="inv1")


async def _source(monkeypatch, ctx) -> list:
    monkeypatch.setattr(v2_nodes, "apply_router_skills", lambda *a: None)
    return [e async for e in v2_nodes.agent_source_node(ctx, None)]


def _chips(events) -> list[str]:
    return [p.text for e in events if e.content is not None for p in e.content.parts or [] if p.text]


# --- no read before the agent ----------------------------------------------------------------- #
async def test_the_entry_and_source_nodes_read_no_link(monkeypatch, extractor):
    monkeypatch.setattr("app.services.sessions.board_view.turn_board", lambda state: {"gone": [], "drafts": {}})
    monkeypatch.setattr(v2_nodes, "start_account_language", lambda ctx: None)
    ctx = _ctx()
    events = [e async for e in v2_nodes.agent_entry_node(ctx, None)]
    assert events[-1].actions.route == "AGENT"
    assert not any(key.startswith("s267:") for key in link_prefetch._PENDING)  # no prefetch started

    events = await _source(monkeypatch, ctx)
    assert extractor.calls == []
    assert "[progress:extract_link_content]" not in _chips(events)
    assert not ctx.state.get(LINK_READ_FAILED_KEY) and not ctx.state.get("_parsed_content")
    assert own_post_link_facts(ctx.state) == ""  # no "the link in this message" fact for a link no one read


async def test_an_unfinished_link_is_kept_as_a_failed_read_and_its_reply_is_free(monkeypatch, extractor):
    """qa FIX: "What's on this page? youtube.com/watch?v=…" was billed once the pre-read went."""
    from app.agents.tools.link_tools.shared import UNFINISHED_LINK_ERROR

    ctx = _ctx("What's on this page? youtube.com/watch?v=…")
    await _source(monkeypatch, ctx)
    failed = ctx.state[LINK_READ_FAILED_KEY]
    assert failed["reason"] == "unfinished" and failed["error"] == UNFINISHED_LINK_ERROR
    assert (await read_link(ctx, failed["url"]))["error"] == "unfinished" and extractor.calls == []
    state = {**ctx.state, "_noop": False}
    await executor.executor_node(FakeCtx(state, invocation_id="inv1"), None).__anext__()
    assert state["_noop"] is True

    plain = _ctx(f"What's on this page? {URL}")  # a whole link marks nothing
    await _source(monkeypatch, plain)
    assert not plain.state.get(LINK_READ_FAILED_KEY) and extractor.calls == []


async def test_an_old_chats_source_is_not_read_again_before_the_agent(monkeypatch, extractor):
    old = {"_parsed_url": URL, "_parsed_content": PAGE,
           "_parsed_meta": {"v": SOURCE_READER_VERSION - 1, "source_type": "article"}}
    ctx = _ctx("two more from it", **old)
    events = await _source(monkeypatch, ctx)
    assert extractor.calls == [] and "[progress:extract_link_content]" not in _chips(events)
    assert PAGE in chat_source_facts(ctx.state)  # its stored text still reaches the agent


async def test_a_chrome_selection_is_still_the_chats_source(monkeypatch, extractor):
    sent = "Write a post based on this quote"
    state = {"posts": [], "_session_id": "s267", **capture_state(
        "selection", "https://example.com/notes", "Notes", "Ship small, ship often.", sent)}
    read, state[CAPTURE_KEY] = capture_turn(state, sent, sent)
    state["_turn_message"] = read
    ctx = FakeCtx(state, invocation_id="inv1")
    await _source(monkeypatch, ctx)
    assert extractor.calls == []
    assert "Ship small, ship often." in ctx.state["_parsed_content"]
    assert ctx.state["_parsed_meta"]["source_type"] == "browser_selection"


# --- read_link -------------------------------------------------------------------------------- #
async def test_read_link_reads_once_stores_the_source_and_a_create_reuses_it(monkeypatch, extractor):
    ctx = _ctx(f"what is this article about? {URL}")
    result = await read_link(ctx, URL)
    assert result["success"] is True and PAGE in result["text"] and "<extracted_content>" in result["text"]
    assert (ctx.state["_parsed_url"], ctx.state["_parsed_content"], ctx.state["_parsed_fresh"]) == (URL, PAGE, True)
    assert ctx.state[LINK_READ_KEY] == {"turn": "inv1", "url": URL}
    assert link_read_this_turn(ctx) == URL
    assert link_read_this_turn(FakeCtx(ctx.state, invocation_id="inv2")) == ""  # the next turn: the block shows it

    # The same link's create this turn: no second fetch, the writer gets the read page.
    seen: dict = {}

    async def dispatch(dctx, plan):
        seen["source"] = dctx.state.get("_parsed_content")
        yield Event(output={"ok": True})

    monkeypatch.setattr("app.agents.graph.pipeline.dispatch.create_dispatch_node", dispatch)
    monkeypatch.setattr("app.agents.graph.pipeline.create_place.create_place_node", lambda c, i: i)
    monkeypatch.setattr("app.agents.graph.pipeline.image_draw.draw_node", lambda c, i: i)
    monkeypatch.setattr("app.agents.graph.finalize.create_finalize_node", lambda c, i: None)
    action = CreateAction.model_validate({"kind": "create", "brief": "a post from it", "source": "link", "url": URL})
    events = [e async for e in adapters.run_create(ctx, action)]
    assert extractor.calls == [URL] and seen["source"] == PAGE
    assert "[progress:extract_link_content]" not in _chips([e for e in events if isinstance(e, Event)])


async def test_a_create_from_a_link_still_reads_it(monkeypatch, extractor):
    ctx = _ctx(f"make a post from {URL}")
    monkeypatch.setattr("app.agents.graph.pipeline.dispatch.create_dispatch_node", lambda c, i: Event(output={}))
    monkeypatch.setattr("app.agents.graph.pipeline.create_place.create_place_node", lambda c, i: i)
    monkeypatch.setattr("app.agents.graph.pipeline.image_draw.draw_node", lambda c, i: i)
    monkeypatch.setattr("app.agents.graph.finalize.create_finalize_node", lambda c, i: None)
    action = CreateAction.model_validate({"kind": "create", "brief": "a post from it", "source": "link", "url": ""})
    events = [e async for e in adapters.run_create(ctx, action)]
    assert extractor.calls == [URL] and ctx.state["_parsed_content"] == PAGE
    assert "[progress:extract_link_content]" in _chips([e for e in events if isinstance(e, Event)])


async def test_a_failed_read_returns_the_users_error_and_keeps_it_for_the_turn(monkeypatch, extractor):
    extractor.ok = False
    ctx = _ctx(f"what is this? {URL}")
    result = await read_link(ctx, URL)
    assert result == {"success": False, "error": "extract_failed", "message": "I couldn't open that page."}
    assert ctx.state[LINK_READ_FAILED_KEY]["url"] == URL and not ctx.state.get(LINK_READ_KEY)
    again = await read_link(ctx, URL)  # never fetched twice in a turn
    assert again["message"] == "I couldn't open that page." and extractor.calls == [URL]


async def test_read_link_refuses_what_is_no_link_and_the_users_own_post(extractor):
    from app.agents.graph.pipeline.own_post_link import OWN_POST_LINK_KEY

    assert (await read_link(_ctx(), "not a link"))["error"] == "no_link"
    own = "https://x.com/me/status/1"
    ctx = _ctx(own, **{OWN_POST_LINK_KEY: {"url": own, "bare": True, "id": "c1", "platform": "x",
                                          "username": "me"}})
    assert (await read_link(ctx, own))["error"] == "own_post"
    assert extractor.calls == []


# --- facts and billing ------------------------------------------------------------------------ #
def _read_link_call() -> list:
    return [Event(author="chat_agent", invocation_id="inv1", content=types.Content(role="model", parts=[
        types.Part(function_call=types.FunctionCall(name="read_link", args={"url": URL}))]))]


async def test_a_turn_whose_only_work_was_a_failed_read_is_free(monkeypatch):
    failed = {LINK_READ_FAILED_KEY: {"url": URL, "reason": "extract_failed", "error": "e"}}
    state = {"posts": [], "_noop": False, **failed}
    await executor.executor_node(FakeCtx(state, _read_link_call(), invocation_id="inv1"), None).__anext__()
    assert state["_noop"] is True

    # A read that worked this turn bills the turn, even beside a later failed one.
    state = {"posts": [], "_noop": False, **failed, LINK_READ_KEY: {"turn": "inv1", "url": "https://a.io/x"}}
    await executor.executor_node(FakeCtx(state, _read_link_call(), invocation_id="inv1"), None).__anext__()
    assert state["_noop"] is False


def test_the_block_leaves_out_a_source_read_this_turn_and_history_keeps_no_page_text(monkeypatch):
    from types import SimpleNamespace

    from app.agents.graph.agent_v2.prompt import chat_agent_instruction

    monkeypatch.setattr("app.agents.model_config.model_configs_snapshot", lambda: {})  # the model list: no DB here
    state = {"posts": [], "_parsed_url": URL, "_parsed_content": PAGE, "_parsed_meta": {"source_type": "article"},
             "_turn_message": f"what is this? {URL}", LINK_READ_KEY: {"turn": "inv1", "url": URL}}
    this_turn = chat_agent_instruction(SimpleNamespace(state=state, invocation_id="inv1"))
    next_turn = chat_agent_instruction(SimpleNamespace(state=state, invocation_id="inv2"))
    assert PAGE not in this_turn and "The link in this message" not in this_turn  # the tool result holds it
    assert PAGE in next_turn and "It WAS read in this chat" in next_turn

    note = _data_note(types.FunctionResponse(name="read_link", response={"success": True, "url": URL,
                                                                          "text": PAGE}))
    assert PAGE not in note.text and READ_TEXT_NOTE in note.text and URL in note.text
