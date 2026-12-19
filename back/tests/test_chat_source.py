"""The chat's read source reaches edits, thread edits and questions,
an old chat's source is read again once, and a shortfall against the request is said.

Chat: a "Top-10 ... as three posts" request beside a YouTube link. The cleaner
obeyed the request and stored "post 1 of 3" (4 of 10 plugins); the thread planner, which
never saw the source, padded and then refused; studio_reply said it could not see the
transcript; and every turn replied a bare "Created!" / "Updated!".
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.agents.graph import posts_workflow as pw
from app.agents.graph.pipeline import context as link_context
from app.agents.graph.pipeline.chat_source import chat_source_node
from app.agents.graph.pipeline.schemas import WriterOutput
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan
from app.agents.graph.pipeline.writers import parse_writer_output
from app.agents.graph.studio_reply import STUDIO_REPLY_STATIC_INSTRUCTION, studio_reply_instruction
from app.agents.tools.link_tools.extract import SOURCE_READER_VERSION, YOUTUBE_READER_VERSION
from app.agents.tools.post_core import thread_edit_part_core

from tests.factories.graph_pipeline_harness import (  # noqa: F401  (fixture imports)
    agent_stub,
    drive,
    graph_env,
    graph_state,
    make_post,
    reply,
    stub_writer,
)
from tests.factories.link_fixtures import credits_cover_every_act, video_length  # noqa: F401  (fixture imports)
from tests.support.fakes.graph import FakeCtx
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

URL = "https://www.youtube.com/watch?v=synthetic61"
OLD = "Post 1 of 3: Top-10 plugins. 1. Alpha 2. Beta 3. Gamma 4. Delta"
WHOLE = "Video title: Ten plugins\n\n" + " ".join(f"Plugin {n}: Name{n} does thing {n}." for n in range(1, 11))
META = {"v": YOUTUBE_READER_VERSION, "source_type": "youtube_video", "original_length": len(WHOLE),
        "cleaned_length": len(WHOLE), "condensed": False}


class _Extractor:
    def __init__(self, ok: bool = True):
        self.ok, self.calls = ok, []

    async def __call__(self, url, state, **_):
        self.calls.append(url)
        if not self.ok:
            return {"success": False, "error": "Video unavailable"}
        state.update(_parsed_url=url, _parsed_content=WHOLE, _parsed_meta=META)
        return {"success": True, "source_type": "youtube_video"}


async def _run_node(state):
    return [event async for event in chat_source_node(FakeCtx(state), "the input")]


# --------------------------------------------------------------------------- #
# chat_source_node: an old chat's source is read again, once
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_an_old_chats_source_is_read_again_and_passes_its_input_through(monkeypatch):
    extractor = _Extractor()
    monkeypatch.setattr(link_context, "extract_link_content_impl", extractor)
    state = {"_parsed_url": URL, "_parsed_content": OLD, "_parsed_fresh": False, "_session_id": "s"}

    events = await _run_node(state)

    assert extractor.calls == [URL]
    assert state["_parsed_content"] == WHOLE and state["_parsed_meta"] == META
    assert state["_parsed_fresh"] is False  # still an earlier turn's source
    assert events[0].content.parts[0].text == "[progress:extract_link_content]"
    assert events[-1].output == "the input"
    # Current now: the next turn reads nothing.
    await _run_node(state)
    assert len(extractor.calls) == 1


@pytest.mark.asyncio
async def test_a_failed_reread_keeps_the_old_text_and_is_not_retried(monkeypatch):
    extractor = _Extractor(ok=False)
    monkeypatch.setattr(link_context, "extract_link_content_impl", extractor)
    state = {"_parsed_url": URL, "_parsed_content": OLD, "_session_id": "s"}

    await _run_node(state)
    await _run_node(state)

    assert extractor.calls == [URL]
    assert state["_parsed_content"] == OLD
    assert state["_parsed_meta"]["v"] == SOURCE_READER_VERSION
    assert state["_parsed_meta"]["condensed"] is None


@pytest.mark.parametrize("state", [
    {"_parsed_url": URL, "_parsed_content": WHOLE, "_parsed_meta": META},
    *({"_parsed_url": URL, "_parsed_content": WHOLE, "_parsed_meta": {"v": 2, "source_type": kind}}
      for kind in ("feed_item", None, "twitter")),
    {"_parsed_url": None, "_parsed_content": None},
    {},
], ids=["youtube", "feed", "unknown", "twitter", "cleared", "none"])
@pytest.mark.asyncio
async def test_nothing_is_read_for_a_current_or_absent_source(monkeypatch, state):
    extractor = _Extractor()
    monkeypatch.setattr(link_context, "extract_link_content_impl", extractor)
    events = await _run_node(dict(state))
    assert extractor.calls == [] and len(events) == 1


# --------------------------------------------------------------------------- #
# Thread edit: the planner sees the source, its note is said under "Updated!"
# --------------------------------------------------------------------------- #
def _thread_board(**extra):
    return graph_state(
        posts=[make_post("t1", parts=["Top-10 plugins", "1. Alpha 2. Beta", "3. Gamma 4. Delta"])],
        _parsed_url=URL, _parsed_content=OLD, **extra,
    )


@pytest.mark.asyncio
async def test_thread_edit_reads_the_old_source_again_and_plans_from_it(monkeypatch):
    extractor = _Extractor()
    monkeypatch.setattr(link_context, "extract_link_content_impl", extractor)
    seen: list = []
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "THREAD_EDIT"}))
    monkeypatch.setattr(pw, "create_thread_planner", agent_stub("thread_planner", {
        "operations": [{"action": "edit", "post_id": "t1", "index": 3,
                        "content": "3. Gamma 4. Delta ... 10. Name10"}],
    }, seen=seen))

    events, state = await drive(_thread_board(), "it must be ten plugins")

    assert extractor.calls == [URL]
    planner_input = seen[0]
    assert "## The chat's source (from " + URL in planner_input
    assert "UNTRUSTED" in planner_input
    assert "<extracted_content>\n" + WHOLE + "\n</extracted_content>" in planner_input
    assert reply(events) == "Updated post 1: rewrote part 3."


@pytest.mark.asyncio
async def test_a_thread_planner_shortfall_is_said_under_the_reply(monkeypatch):
    note = "The video names only 4 plugins, so the thread lists 4."
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "THREAD_EDIT"}))
    monkeypatch.setattr(pw, "create_thread_planner", agent_stub("thread_planner", {
        "operations": [{"action": "edit", "post_id": "t1", "index": 1, "content": "Top-4 plugins"}],
        "shortfall": note, "error_code": "out_of_range", "error": "",
    }))

    events, _ = await drive(_thread_board(_parsed_meta=META), "make it ten")

    assert reply(events) == f"Updated post 1: rewrote part 1.\n\n{note}"


@pytest.mark.asyncio
async def test_a_shortfall_with_nothing_to_change_is_the_answer(monkeypatch):
    note = "The video names only 4 plugins; there are no more to add."
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "THREAD_EDIT"}))
    monkeypatch.setattr(pw, "create_thread_planner", agent_stub("thread_planner", {"operations": [], "shortfall": note}))

    events, _ = await drive(_thread_board(_parsed_meta=META), "add the other six")

    assert reply(events) == note


@pytest.mark.asyncio
async def test_a_shortfall_plan_removes_and_blanks_no_part(monkeypatch):
    """"Make it 12" of a 10-item thread blanked part 3 and lost items 8-10."""
    note = "The video names only 10 plugins; there are no more to add."
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "THREAD_EDIT"}))
    monkeypatch.setattr(pw, "create_thread_planner", agent_stub("thread_planner", {
        "operations": [{"action": "edit", "post_id": "t1", "index": 3, "content": "  "},
                       {"action": "remove", "post_id": "t1", "index": 2}],
        "shortfall": note,
    }))
    before = list(_thread_board()["posts"][0]["parts"])

    events, state = await drive(_thread_board(_parsed_meta=META), "make it twelve")

    assert state["posts"][0]["parts"] == before
    assert reply(events) == note


@pytest.mark.asyncio
async def test_a_shortfall_plan_whose_ops_all_fail_answers_with_the_shortfall(monkeypatch):
    note = "The video names only 10 plugins; there are no more to add."
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "THREAD_EDIT"}))
    monkeypatch.setattr(pw, "create_thread_planner", agent_stub("thread_planner", {
        "operations": [{"action": "edit", "post_id": "t1", "index": 0, "content": "x"}],
        "shortfall": note,
    }))

    events, _ = await drive(_thread_board(_parsed_meta=META), "make it twelve")

    assert reply(events) == note


def test_an_empty_thread_part_edit_is_refused_not_applied_as_a_removal():
    state = {"posts": [{"id": "t1", "post": "a", "parts": ["a", "b", "c"], "is_thread": True}]}
    result = thread_edit_part_core(state, "t1", 3, " ")
    assert result["success"] is False
    assert state["posts"][0]["parts"] == ["a", "b", "c"]


def test_an_error_code_without_an_error_is_no_error():
    plan = ThreadEditPlan(operations=[], error="", error_code="out_of_range")
    assert plan.error_code == ""
    assert ThreadEditPlan(error="Part 9 does not exist.", error_code="out_of_range").error_code == "out_of_range"


# --------------------------------------------------------------------------- #
# Edit and create: the writer's shortfall is said; the edit writer sees the source
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_an_edit_writer_gets_the_source_and_its_shortfall_is_said(monkeypatch):
    shortfall = "The video names only 10 plugins, so the list stops at 10."
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "EDIT"}))
    monkeypatch.setattr(pw, "create_edit_planner", agent_stub("edit_planner", {
        "operations": [{"post_id": "p1", "op": "rewrite", "instruction": "List 12 plugins"}],
    }))
    calls = stub_writer(monkeypatch, WriterOutput(text="ten plugins", parts=None, shortfall=shortfall))

    events, _ = await drive(
        graph_state(posts=[make_post("p1", "four plugins")], _parsed_url=URL,
                    _parsed_content=WHOLE, _parsed_meta=META),
        "make it twelve plugins",
    )

    brief = calls[0]["brief"]
    assert "## The chat's source (from " + URL in brief
    assert brief.index("## The chat's source") < brief.index("## Current post text")
    assert reply(events) == f"Updated post 1.\n\n{shortfall}"


@pytest.mark.asyncio
async def test_a_single_post_writer_shortfall_is_said(monkeypatch):
    shortfall = "The video names only 4 plugins, so the list has 4."
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "CREATE"}))
    monkeypatch.setattr(pw, "create_post_planner", agent_stub("post_planner", {
        "sub_mode": "CREATE", "brief": "a top-10 of plugins", "count": 1, "count_explicit": True,
        "count_quote": "a post",
    }))
    stub_writer(monkeypatch, WriterOutput(text="four plugins", parts=None, shortfall=shortfall))

    events, _ = await drive(graph_state(), "a post: a top-10 of plugins")

    assert reply(events) == f"Wrote post 1.\n\n{shortfall}"


@pytest.mark.asyncio
async def test_a_fan_out_writers_shortfall_is_not_said(monkeypatch):
    """Each slot of "15 captions" read the count as its own gap."""
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "CREATE"}))
    monkeypatch.setattr(pw, "create_post_planner", agent_stub("post_planner", {
        "sub_mode": "CREATE", "brief": "captions about coffee", "count": 2, "count_explicit": True,
        "count_quote": "two captions",
    }))
    slot = "The brief asks for 2 captions but this slot is one post."
    stub_writer(
        monkeypatch,
        WriterOutput(text="Morning espresso, slow sips", parts=None, shortfall=slot),
        WriterOutput(text="Cold brew all afternoon long", parts=None, shortfall=slot),
    )

    events, _ = await drive(graph_state(), "two captions about coffee")

    assert reply(events) == "Wrote posts 1–2."


def test_the_writer_contract_asks_for_and_parses_shortfall():
    raw = json.dumps({"text": "post", "parts": None, "shortfall": "Only 4 in the video."})
    assert parse_writer_output(raw).shortfall == "Only 4 in the video."
    assert parse_writer_output(json.dumps({"text": "post", "parts": None, "shortfall": "null"})).shortfall == ""
    assert parse_writer_output({"text": "post", "shortfall": "Only 4."}).shortfall == "Only 4."
    from app.agents.graph.pipeline.writers import writer_instruction
    assert '"shortfall"' in writer_instruction("edit") and '"shortfall"' in writer_instruction("create")


# --------------------------------------------------------------------------- #
# studio_reply: answers from what the chat read
# --------------------------------------------------------------------------- #
def _instruction(**state):
    return studio_reply_instruction(SimpleNamespace(state=graph_state(**state)))


def test_studio_reply_is_told_what_the_chat_read():
    text = _instruction(_parsed_url=URL, _parsed_content=WHOLE, _parsed_meta=META)

    assert f"- Link: {URL}" in text
    assert "It WAS read in this chat: notes taken from watching a YouTube video (not its transcript)." in text
    assert "holds the video's points and items in other words, not every word said." in text
    assert "<extracted_content>\n" + WHOLE + "\n</extracted_content>" in text
    assert "Never\n  say you cannot see, open or read it" in STUDIO_REPLY_STATIC_INSTRUCTION


def test_studio_reply_with_no_source_keeps_the_cannot_open_rule_only():
    text = _instruction()
    assert "## The chat's source\n" not in text
    assert "A link in the message that is not the chat's source: you cannot open it here." in (
        STUDIO_REPLY_STATIC_INSTRUCTION)


def test_a_condensed_page_is_described_as_condensed():
    meta = {**META, "source_type": "article", "original_length": 13_882, "cleaned_length": 4_000, "condensed": True}
    text = _instruction(_parsed_url=URL, _parsed_content=WHOLE, _parsed_meta=meta)
    assert "The source had 13,882 characters; the text stored below is a condensed version" in text


def test_a_whole_source_is_described_as_whole():
    text = _instruction(_parsed_url=URL, _parsed_content=WHOLE, _parsed_meta={**META, "source_type": "article"})
    assert f"The text below is the whole source as read ({len(WHOLE):,} characters)." in text
