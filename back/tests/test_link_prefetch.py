"""The current message's link is fetched beside the intent router.

The link node used to start its page read only after the router's model call had
returned. Pinned here: the posts entry starts the fetch; a create turn's link node
adopts it (one extraction, its 90 s bound counted from the start); a route that
never reaches the link node cancels it before any summary call; the turn's end
(a Stop too) cancels what is left and awaits its browser close (the task-level
proof: test_agent_task); button turns and cached links fetch nothing early.
"""

from __future__ import annotations

import asyncio
import time
import uuid

import pytest

from app.agents.graph import posts_workflow as pw
from app.agents.graph.pipeline import context as link_context
from app.agents.graph.pipeline import link_prefetch
from app.agents.graph.pipeline.link_prefetch import pop_link_timing, start_link_prefetch
from app.agents.graph.routing import route_mapper
from app.agents.shared.constants import RECREATE_INTENT, TURN_INTENT_KEY
from app.agents.tools.link_tools.extract import ARTICLE_READER_VERSION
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

URL = "https://ex.io/article"
ARTICLE_BODY = (
    "Usage-based pricing shifts the risk onto the vendor: the customer pays for "
    "what they consumed last month, so a quiet month costs them nothing and the "
    "revenue line moves with their usage rather than with their renewal date."
)


CURRENT_META = {"v": ARTICLE_READER_VERSION, "source_type": "article", "original_length": 400,
                "cleaned_length": len(ARTICLE_BODY), "condensed": False}


class _Extractor:
    """The link extractor: a fetch, then the summary model call, then the source."""

    def __init__(self, fetch_s: float = 0.0, hang: bool = False):
        self.fetch_s, self.hang = fetch_s, hang
        self.calls: list[str] = []
        self.started_at: list[float] = []
        self.summaries = 0
        self.unwound = 0

    async def __call__(self, url, state):
        self.calls.append(url)
        self.started_at.append(time.monotonic())
        try:
            await (asyncio.Event().wait() if self.hang else asyncio.sleep(self.fetch_s))
            self.summaries += 1  # the summary call: never on a turn that does not use it
            state["_parsed_content"] = ARTICLE_BODY
            state["_parsed_url"] = url
            state["_parsed_meta"] = CURRENT_META
            return {"success": True, "source_type": "article", "cleaned_length": len(ARTICLE_BODY)}
        finally:
            self.unwound += 1


@pytest.fixture
def extractor(monkeypatch):
    stub = _Extractor(fetch_s=0.2)
    monkeypatch.setattr(link_context, "extract_link_content_impl", stub)
    return stub


def _ctx(message: str, **extra) -> FakeCtx:
    state = graph_state(**{"studio_source": "idea", "_turn_message": message, **extra})
    return FakeCtx(state, invocation_id=f"inv-{uuid.uuid4().hex[:6]}")


async def _link_node(ctx) -> list:
    return [event async for event in link_context.link_context_node(ctx, None)]


def _route(event):
    return getattr(getattr(event, "actions", None), "route", None)


async def test_a_link_create_turn_fetches_beside_the_router_and_adopts_it(inmemory_adk, monkeypatch):
    """The whole graph: one extraction, started before the router ran, its source planned from."""
    extractor = _Extractor(fetch_s=0.3)
    monkeypatch.setattr(link_context, "extract_link_content_impl", extractor)
    router_ran: list[float] = []
    prefetch_started: list[float] = []

    def route(ctx, node_input):
        router_ran.append(time.monotonic())
        return {"intent": "CREATE"}

    def start(ctx):
        prefetch_started.append(time.monotonic())
        start_link_prefetch(ctx)

    monkeypatch.setattr(pw, "start_link_prefetch", start)

    seen: list = []
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", route))
    monkeypatch.setattr(pw, "create_post_planner", agent_stub("post_planner", {
        "sub_mode": "FROM_LINK", "brief": "summarise the article"}, seen=seen))
    calls = stub_writer(monkeypatch)
    state = graph_state(studio_source="idea")
    uid = uuid.uuid4()
    await inmemory_adk.create_session(
        app_name=adk_session.APP_NAME, user_id=str(uid), session_id=state["_session_id"], state=state,
    )

    result = await run_turn(uid, state["_session_id"], f"make a post from {URL}")

    assert extractor.calls == [URL]
    # The prefetch task starts before the router; its first await is the link's price reservation,
    # so the extractor itself runs once the router yields (a real router's model call).
    assert prefetch_started[0] < router_ran[0]
    assert "Extracted source content IS available" in seen[0]
    assert ARTICLE_BODY in calls[0]["brief"]
    assert result["response"].startswith("Wrote post")
    timing = pop_link_timing(state["_session_id"])
    assert timing["link_extract_ms"] >= 300
    assert 0 <= timing["link_prefetch_saved_ms"] <= timing["link_extract_ms"]
    # run_agent's own marks for the turn's timing event.
    marks = result["timing"]
    assert marks["run_started"] <= marks["first_event"] <= marks["ran"] <= marks["merged"]
    assert (marks["surface"], marks["mode"], marks["studio_source"]) == ("posts", "auto", "idea")


async def test_the_link_node_adopts_the_prefetch_and_copies_its_source(extractor):
    ctx = _ctx(f"write two posts from {URL}")
    start_link_prefetch(ctx)
    await asyncio.sleep(0.25)  # done before the node waits: all of it saved
    events = await _link_node(ctx)
    assert _route(events[-1]) == "PLAN"
    assert extractor.calls == [URL]
    assert ctx.state["_parsed_content"] == ARTICLE_BODY and ctx.state["_parsed_url"] == URL
    assert ctx.state["_parsed_meta"] == CURRENT_META
    assert ctx.state["_parsed_fresh"] is True
    assert ctx.state["external_apis"] == ["web_page"]
    timing = pop_link_timing(ctx.state["_session_id"])
    assert timing["link_prefetch_saved_ms"] == timing["link_extract_ms"] >= 200


async def test_the_bound_counts_from_the_prefetch_start(monkeypatch):
    extractor = _Extractor(hang=True)
    monkeypatch.setattr(link_context, "extract_link_content_impl", extractor)
    monkeypatch.setattr(link_context, "LINK_EXTRACT_TIMEOUT_S", 0.4)
    ctx = _ctx(f"write from {URL}")
    start_link_prefetch(ctx)
    await asyncio.sleep(0.3)

    started = time.monotonic()
    events = await asyncio.wait_for(_link_node(ctx), timeout=2)
    elapsed = time.monotonic() - started

    assert events[-1].output["link_error"] == link_context.LINK_TIMEOUT_ERROR
    assert elapsed < 0.3  # the 0.1 s left of the bound, not a fresh 0.4 s
    await asyncio.sleep(0)  # the cancel is delivered on the loop's next step
    assert extractor.unwound == 1 and len(extractor.calls) == 1
    assert not ctx.state.get("_parsed_url")


@pytest.mark.parametrize("intent", ["CONSULT", "EDIT", "THREAD_EDIT", "MANAGE", "ACCOUNT_CHECK"])
async def test_a_route_that_skips_the_link_node_cancels_before_the_summary(extractor, intent):
    ctx = _ctx(f"what do you think of {URL}?")
    start_link_prefetch(ctx)
    await asyncio.sleep(0)
    route_mapper(ctx, {"intent": intent})
    await asyncio.sleep(0)  # the cancel is delivered on the loop's next step
    assert extractor.summaries == 0 and extractor.unwound == 1


async def test_a_create_route_keeps_the_prefetch_for_the_link_node(extractor):
    ctx = _ctx(f"write from {URL}")
    start_link_prefetch(ctx)
    route_mapper(ctx, {"intent": "CREATE"})
    await asyncio.sleep(0.3)
    assert extractor.summaries == 1
    assert link_prefetch.take_link_prefetch(ctx, URL) is not None


async def test_the_post_assistant_without_a_hand_off_cancels_it(extractor):
    ctx = _ctx(f"thoughts on {URL}?", studio_source="assist")
    start_link_prefetch(ctx)
    await asyncio.sleep(0)
    assert _route(route_mapper(ctx, {"intent": "CONSULT"})) == "ASSIST"  # kept: it may hand off
    assert _route(pw.handoff_map_node(ctx, None)) == "DONE"
    await asyncio.sleep(0)  # the cancel is delivered on the loop's next step
    assert extractor.summaries == 0 and extractor.unwound == 1


async def test_a_link_node_reading_another_source_cancels_the_prefetch_and_fetches_its_own(extractor):
    ctx = _ctx(f"write from {URL}")
    start_link_prefetch(ctx)
    await asyncio.sleep(0)
    ctx.state["_turn_message"] = "write from https://ex.io/other"
    events = await _link_node(ctx)
    assert _route(events[-1]) == "PLAN"
    assert extractor.calls == [URL, "https://ex.io/other"]
    assert extractor.summaries == 1 and ctx.state["_parsed_url"] == "https://ex.io/other"


@pytest.mark.parametrize("extra", [
    {TURN_INTENT_KEY: RECREATE_INTENT},
    {"_parsed_url": URL, "_parsed_content": ARTICLE_BODY, "_parsed_meta": CURRENT_META},
], ids=["button-turn", "already-extracted"])
async def test_nothing_is_fetched_early(extractor, extra):
    ctx = _ctx(f"write from {URL}", **extra)
    start_link_prefetch(ctx)
    await asyncio.sleep(0)
    assert extractor.calls == []


async def test_a_source_an_older_reader_stored_is_fetched_again(extractor):
    """A re-pasted link whose stored text has no current reader stamp is read again."""
    ctx = _ctx(f"write from {URL}", _parsed_url=URL, _parsed_content="Post 1 of 3: four plugins")
    start_link_prefetch(ctx)
    await asyncio.sleep(0)
    assert extractor.calls == [URL]


async def test_a_message_without_a_link_fetches_nothing_early(extractor):
    """The earlier-message source keeps the link node's own fetch."""
    start_link_prefetch(_ctx("write posts from the link above"))
    await asyncio.sleep(0)
    assert extractor.calls == []


async def test_a_stopped_link_node_cancels_its_adopted_fetch(monkeypatch):
    """Stop while the link node awaits the prefetch: the fetch is cancelled with it
    (a page read holds only HTTP connections, nothing to wait for at turn end)."""
    extractor = _Extractor(hang=True)
    monkeypatch.setattr(link_context, "extract_link_content_impl", extractor)
    ctx = _ctx(f"write from {URL}")
    start_link_prefetch(ctx)
    node = asyncio.ensure_future(_link_node(ctx))
    await asyncio.sleep(0.05)
    node.cancel()  # the Stop
    await asyncio.gather(node, return_exceptions=True)
    await asyncio.sleep(0)
    assert extractor.unwound == 1 and extractor.summaries == 0
    assert not link_prefetch._PENDING
    await link_prefetch.settle_link_fetches(ctx.state["_session_id"])  # nothing left: a no-op


async def test_the_turn_end_settle_cancels_a_prefetch_no_node_took(extractor):
    ctx = _ctx(f"write from {URL}")
    start_link_prefetch(ctx)
    await asyncio.sleep(0)
    await link_prefetch.settle_link_fetches(ctx.state["_session_id"])
    assert extractor.summaries == 0 and extractor.unwound == 1
