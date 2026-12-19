"""The Post assistant answers from the link in the message.

The consultant has no tool that reads a link and the link node runs only after a
hand-off, so "what does this video say? <link>" was answered about a video no one
read while its prefetch was cancelled. Pinned here: the ASSIST arm's source node
adopts the prefetch (one extraction), the consultant's per-turn block carries the
read text — or the failure, as a fact — and a hand-off on the same turn reuses the
read: no second fetch, the enrichment marker once.
"""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

import pytest

from app.agents.graph import posts_workflow as pw
from app.agents.graph.consultant import consultant_instruction
from app.agents.graph.pipeline import context as link_context
from app.agents.graph.pipeline.assist_source import assist_source_node, turn_link_facts
from app.agents.graph.pipeline.link_prefetch import LINK_READ_FAILED_KEY, start_link_prefetch
from app.agents.graph.routing import domain_entry_node, route_mapper
from app.agents.shared.constants import RECREATE_INTENT, TURN_INTENT_KEY
from app.agents.tools.handoff import HANDOFF_BRIEF_KEY
from app.agents.tools.link_tools.extract import YOUTUBE_READER_VERSION
from app.services import adk_session

from tests.factories.graph_pipeline_harness import (  # noqa: F401  (fixture imports)
    agent_stub,
    graph_env,
    graph_state,
    inmemory_adk,
    run_turn,
    stub_writer,
)
from tests.factories.link_fixtures import credits_cover_every_act, video_length  # noqa: F401  (fixture imports)
from tests.support.fakes.graph import FakeCtx
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import: the harness uses it)

URL = "https://www.youtube.com/watch?v=abc123def45"
VIDEO_NOTES = (
    "Video title: Pricing for indie SaaS\n\nUsage-based pricing shifts the risk onto the "
    "vendor: the customer pays for what they consumed last month, so a quiet month costs "
    "them nothing and revenue moves with their usage rather than their renewal date."
)
META = {"v": YOUTUBE_READER_VERSION, "source_type": "youtube_video", "original_length": 400,
        "cleaned_length": len(VIDEO_NOTES), "condensed": False}
NOT_READ = "I couldn't get anything to write from out of that YouTube video."


class _Extractor:
    def __init__(self, result: str = "ok", fetch_s: float = 0.05):
        self.result, self.fetch_s = result, fetch_s
        self.calls: list[str] = []

    async def __call__(self, url, state, **_):
        self.calls.append(url)
        await asyncio.sleep(self.fetch_s)
        if self.result == "fail":
            return {"success": False, "error": NOT_READ}
        state["_parsed_content"] = VIDEO_NOTES if self.result == "ok" else "Video title: x"
        state["_parsed_url"] = url
        state["_parsed_meta"] = META
        return {"success": True, "source_type": "youtube_video", "cleaned_length": len(VIDEO_NOTES)}


@pytest.fixture
def extractor(monkeypatch):
    stub = _Extractor()
    monkeypatch.setattr(link_context, "extract_link_content_impl", stub)
    return stub


def _ctx(message: str, **extra) -> FakeCtx:
    state = graph_state(**{"studio_source": "assist", "_turn_message": message, **extra})
    return FakeCtx(state, invocation_id=f"inv-{uuid.uuid4().hex[:6]}")


async def _drain(gen) -> list:
    return [event async for event in gen]


def _route(event):
    return getattr(getattr(event, "actions", None), "route", None)


def _instruction(state) -> str:
    return consultant_instruction(SimpleNamespace(state=state))


async def test_the_assist_arm_adopts_the_prefetch_and_the_consultant_gets_the_text(extractor):
    ctx = _ctx(f"what is this video about? {URL}")
    start_link_prefetch(ctx)
    assert _route(route_mapper(ctx, {"intent": "CONSULT"})) == "ASSIST"
    events = await _drain(assist_source_node(ctx, "consult payload"))

    assert extractor.calls == [URL]
    assert events[-1].output == "consult payload"  # passed through to the consultant
    assert ctx.state["_parsed_url"] == URL and ctx.state["_parsed_content"] == VIDEO_NOTES
    assert ctx.state["_parsed_fresh"] is True
    assert ctx.state["external_apis"] == ["youtube"]
    block = _instruction(ctx.state)
    assert "## The link in this message" in block and "Postory read it" in block
    assert "a YouTube video (not its transcript)" in block and "usage-based pricing" in block.lower()


async def test_a_hand_off_on_the_same_turn_reuses_the_read(extractor):
    ctx = _ctx(f"make a post from this {URL}")
    start_link_prefetch(ctx)
    route_mapper(ctx, {"intent": "CONSULT"})
    await _drain(assist_source_node(ctx, None))
    ctx.state[HANDOFF_BRIEF_KEY] = "one post from the video"
    assert _route(pw.handoff_map_node(ctx, None)) == "WRITE"
    events = await _drain(link_context.link_context_node(ctx, None))

    assert _route(events[-1]) == "PLAN"
    assert extractor.calls == [URL]  # one fetch
    assert ctx.state["external_apis"] == ["youtube"]  # one marker: one enriched run
    assert "Extracted source content IS available" in events[-1].output


@pytest.mark.parametrize("result,reason", [("fail", "extract_failed"), ("thin", "video_no_notes")])
async def test_a_failed_read_is_a_fact_and_the_hand_off_fails_without_a_refetch(monkeypatch, result, reason):
    extractor = _Extractor(result=result)
    monkeypatch.setattr(link_context, "extract_link_content_impl", extractor)
    ctx = _ctx(URL)
    start_link_prefetch(ctx)
    route_mapper(ctx, {"intent": "CONSULT"})
    events = await _drain(assist_source_node(ctx, None))

    assert _route(events[-1]) is None
    failed = ctx.state[LINK_READ_FAILED_KEY]
    assert (failed["url"], failed["reason"]) == (URL, reason)
    block = _instruction(ctx.state)
    assert "FAILED" in block and failed["error"] in block
    assert "Postory read it" not in block

    ctx.state[HANDOFF_BRIEF_KEY] = "posts from the video"
    events = await _drain(link_context.link_context_node(ctx, None))
    assert _route(events[-1]) == "FAIL"
    assert events[-1].output["link_error"] == failed["error"]
    assert extractor.calls == [URL]


async def test_a_timed_out_read_is_a_fact(monkeypatch):
    extractor = _Extractor(fetch_s=5)
    monkeypatch.setattr(link_context, "extract_link_content_impl", extractor)
    monkeypatch.setattr(link_context, "YOUTUBE_EXTRACT_TIMEOUT_S", 0.2)
    ctx = _ctx(f"summarise {URL}")
    await asyncio.wait_for(_drain(assist_source_node(ctx, None)), timeout=2)
    assert ctx.state[LINK_READ_FAILED_KEY]["reason"] == "video_timeout"
    assert "reading the video took longer than the time limit" in turn_link_facts(ctx.state)


async def test_an_older_chat_source_is_re_read_and_reaches_the_consultant(extractor):
    """No link in the message: an old reader's stored source is brought up to date."""
    ctx = _ctx("what were the main points of that video?", _parsed_url=URL,
               _parsed_content="Post 1 of 3: pricing")
    await _drain(assist_source_node(ctx, None))
    assert extractor.calls == [URL]
    block = _instruction(ctx.state)
    assert "## The link in this message" not in block
    assert "## The chat's source" in block and "usage-based pricing" in block.lower()


async def test_a_current_stored_source_is_not_fetched_again(extractor):
    ctx = _ctx(f"and what else does {URL} say?", _parsed_url=URL, _parsed_content=VIDEO_NOTES,
               _parsed_meta=META)
    start_link_prefetch(ctx)
    await _drain(assist_source_node(ctx, None))
    assert extractor.calls == []
    assert "Postory read it" in turn_link_facts(ctx.state)


async def test_a_button_turn_or_no_link_reads_nothing(extractor):
    for ctx in (_ctx(f"Recreate {URL}", **{TURN_INTENT_KEY: RECREATE_INTENT}), _ctx("hi there")):
        events = await _drain(assist_source_node(ctx, "x"))
        assert events[-1].output == "x"
        assert turn_link_facts(ctx.state) == ""
    assert extractor.calls == []


def test_a_failed_link_is_this_turns_alone():
    ctx = _ctx("next message", **{LINK_READ_FAILED_KEY: {"url": URL, "reason": "timeout", "error": "e"}})
    domain_entry_node(ctx, None)
    assert ctx.state[LINK_READ_FAILED_KEY] is None


async def test_a_post_assistant_link_turn_through_the_graph(inmemory_adk, monkeypatch):
    """The whole graph: router → assist_source → consultant (stub) sees the transcript → hand-off → one fetch."""
    extractor = _Extractor(fetch_s=0.2)
    monkeypatch.setattr(link_context, "extract_link_content_impl", extractor)
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "CONSULT"}))
    blocks: list[str] = []

    def consult(ctx, node_input):
        blocks.append(_instruction(ctx.state))
        ctx.state[HANDOFF_BRIEF_KEY] = "One post on the video's pricing point."
        return "I'll write it now."

    monkeypatch.setattr(pw, "create_consultant_agent", agent_stub("consultant", consult))
    seen: list = []
    monkeypatch.setattr(pw, "create_post_planner", agent_stub("post_planner", {
        "sub_mode": "FROM_LINK", "brief": "one post from the video", "count": 1}, seen=seen))
    calls = stub_writer(monkeypatch)
    state = graph_state(studio_source="assist")
    uid = uuid.uuid4()
    await inmemory_adk.create_session(
        app_name=adk_session.APP_NAME, user_id=str(uid), session_id=state["_session_id"], state=state,
    )

    await run_turn(uid, state["_session_id"], f"make a post from this {URL}")

    assert extractor.calls == [URL]
    assert "usage-based pricing" in blocks[0].lower()
    assert "Extracted source content IS available" in seen[0]
    assert VIDEO_NOTES in calls[0]["brief"]
