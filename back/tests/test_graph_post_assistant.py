"""The Post assistant arm of the posts graph (studio_source="assist").

Three things make the mode work, and each is invisible when it silently breaks:
the `hand_off_to_writer` tool must leave its brief where `handoff_map` reads it in
the SAME turn; `handoff_map` must route WRITE only then (and `assist_done` must emit
nothing — ADK logs a warning for a dangling route on every conversational turn);
and the CREATE pipeline must treat the brief as the topic (an acceptance like "ok"
is all filler) while idea / link / draft projects never touch the web.
"""

from types import SimpleNamespace

import pytest
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from app.agents.graph.pipeline import context as context_mod
from app.agents.graph.pipeline.context import link_context_node
from app.agents.graph.pipeline import dispatch as dispatch_mod
from app.agents.graph.pipeline.turn_notes import turn_notes
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.graph.posts_workflow import assist_done_node, handoff_map_node
from app.agents.graph.routing import domain_entry_node
from app.agents.tools.handoff import (
    HANDOFF_BRIEF_KEY,
    MAX_BRIEF_CHARS,
    hand_off_to_writer,
    skip_reply_after_spoken_handoff,
)
from tests.support.fakes.graph import FakeCtx

#: The chat's graph runs on a catalogue row.
pytestmark = pytest.mark.usefixtures("model_rows")


def _route(event):
    return getattr(getattr(event, "actions", None), "route", None)


# --------------------------------------------------------------------------- #
# the tool
# --------------------------------------------------------------------------- #
async def test_hand_off_to_writer_leaves_the_brief_in_state():
    ctx = FakeCtx({})
    tool_ctx = SimpleNamespace(state=ctx.state)
    result = await hand_off_to_writer("  3 posts on usage-based pricing, contrarian angle  ", tool_ctx)
    assert result["status"] == "ok"
    assert ctx.state[HANDOFF_BRIEF_KEY] == "3 posts on usage-based pricing, contrarian angle"


async def test_hand_off_to_writer_rejects_an_empty_brief_and_caps_length():
    ctx = FakeCtx({})
    tool_ctx = SimpleNamespace(state=ctx.state)
    assert (await hand_off_to_writer("   ", tool_ctx))["status"] == "error"
    assert HANDOFF_BRIEF_KEY not in ctx.state
    await hand_off_to_writer("x" * (MAX_BRIEF_CHARS + 500), tool_ctx)
    assert len(ctx.state[HANDOFF_BRIEF_KEY]) == MAX_BRIEF_CHARS


# --------------------------------------------------------------------------- #
# one hand-off line: a call that came with its line gets no follow-up reply
# --------------------------------------------------------------------------- #
def _model_turn(*, text=None, thought=None, call="hand_off_to_writer"):
    parts = []
    if thought:
        parts.append(types.Part(text=thought, thought=True))
    if text is not None:
        parts.append(types.Part(text=text))
    parts.append(types.Part(function_call=types.FunctionCall(id="c1", name=call, args={"brief": "b"})))
    return types.Content(role="model", parts=parts)


def _tool_result(name="hand_off_to_writer", status="ok"):
    return types.Content(role="user", parts=[types.Part(function_response=types.FunctionResponse(
        id="c1", name=name, response={"status": status, "message": "m"},
    ))])


def _follow_up(*contents):
    user = types.Content(role="user", parts=[types.Part(text="write one post about this video")])
    return LlmRequest(contents=[user, *contents])


def test_a_hand_off_that_came_with_its_line_ends_the_turn():
    request = _follow_up(_model_turn(text="I'm writing one post now."), _tool_result())
    response = skip_reply_after_spoken_handoff(None, request)
    # an empty response: ADK emits no event for it and calls no model
    assert isinstance(response, LlmResponse) and response.content is None


@pytest.mark.parametrize("contents", [
    # no text beside the call: the follow-up call writes the one line
    (_model_turn(), _tool_result()),
    # only a thought or whitespace beside it is not a line the user saw
    (_model_turn(thought="the user wants one post", text="  "), _tool_result()),
    # the hand-off failed (empty brief): the model must get to retry or explain
    (_model_turn(text="I'm writing it now."), _tool_result(status="error")),
    # another tool's round: the answer comes after it
    (_model_turn(text="Let me look that up.", call="web_search"), _tool_result(name="web_search")),
])
def test_every_other_follow_up_call_goes_to_the_model(contents):
    assert skip_reply_after_spoken_handoff(None, _follow_up(*contents)) is None


def test_a_first_call_and_a_later_turn_go_to_the_model():
    """The first call has no tool round; on the next turn the user's new message
    follows the earlier hand-off round, so that round no longer ends the request."""
    assert skip_reply_after_spoken_handoff(None, _follow_up()) is None
    later = _follow_up(_model_turn(text="I'm writing one post now."), _tool_result(),
                       types.Content(role="user", parts=[types.Part(text="thanks!")]))
    assert skip_reply_after_spoken_handoff(None, later) is None


def test_the_consultant_runs_the_check_before_its_turn_block():
    from app.agents.graph.consultant import create_consultant_agent

    callbacks = create_consultant_agent(None).canonical_before_model_callbacks
    assert callbacks[0] is skip_reply_after_spoken_handoff


# --------------------------------------------------------------------------- #
# handoff_map / assist_done
# --------------------------------------------------------------------------- #
def test_handoff_map_writes_only_when_a_brief_was_left():
    ctx = FakeCtx({HANDOFF_BRIEF_KEY: "write 2 posts about X"})
    assert _route(handoff_map_node(ctx, "the consultant's reply")) == "WRITE"

    for state in ({}, {HANDOFF_BRIEF_KEY: None}, {HANDOFF_BRIEF_KEY: ""}):
        ctx = FakeCtx(dict(state))
        assert _route(handoff_map_node(ctx, "reply")) == "DONE"


def test_assist_done_emits_nothing():
    assert assist_done_node(FakeCtx({}), "reply") is None


def test_domain_entry_resets_the_brief_every_turn():
    """A brief left by last turn's hand-off would otherwise send THIS turn's plain
    question straight into the writer."""
    ctx = FakeCtx({HANDOFF_BRIEF_KEY: "stale", "surface": "posts"})
    domain_entry_node(ctx, "what about threads?")
    assert ctx.state[HANDOFF_BRIEF_KEY] is None


# --------------------------------------------------------------------------- #
# link_context: the brief is the topic; research is mode-gated
# --------------------------------------------------------------------------- #
def _state(message: str, **extra) -> dict:
    state = {
        "mode": {"name": "Auto", "slug": "auto"},
        "posts": [],
        "archived_posts": [],
        "selected_post_id": None,
        "_turn_message": message,
        "_turn_tail": "(no prior conversation)",
    }
    state.update(extra)
    return state


async def _plan_payload(state: dict) -> str:
    events = [e async for e in link_context_node(FakeCtx(state), None)]
    (plan,) = [e for e in events if _route(e) == "PLAN"]
    return plan.output


async def test_recent_post_samples_go_to_the_planner_only_with_nothing_else(monkeypatch):
    """With no brief, no fresh link and no posts the planner gets the creator's
    recent posts and decides itself whether the message names a subject
    (topic_from_profile). The Post assistant's brief IS the topic."""
    seen = []

    def profile(state, with_samples=False):
        seen.append(with_samples)
        return "Bio: synthetic"

    monkeypatch.setattr(context_mod, "build_creator_profile", profile)
    payload = await _plan_payload(_state("ok", studio_source="assist", **{HANDOFF_BRIEF_KEY: "2 posts: why usage-based pricing beats seats"}))
    assert "Assistant brief" in payload
    assert "why usage-based pricing beats seats" in payload
    await _plan_payload(_state("ok", studio_source="assist"))
    assert seen == [False, True]


@pytest.mark.parametrize("source,available", [("agent", True), ("assist", True), (None, True), ("idea", False), ("link", False), ("draft", False)])
async def test_planner_is_told_whether_research_exists(source, available):
    state = _state("research the best posting times and write 2 posts")
    if source is not None:
        state["studio_source"] = source
    payload = await _plan_payload(state)
    if available:
        assert "web search is available" in payload
    else:
        assert "Research: OFF in this mode" in payload


# --------------------------------------------------------------------------- #
# dispatch: no web in generation projects; reuse the assistant's research
# --------------------------------------------------------------------------- #
def test_turn_notes_do_not_blame_the_web_for_a_dropped_search():
    """The note fires when a search was wanted and nothing came back. A search the
    mode never allowed must be nulled BEFORE the notes run, or every idea-mode
    "research X" turn ends with "I couldn't reach the web"."""
    plan = PostPlan(sub_mode="CREATE", brief="b", count=1, web_search_query="posting times")
    state = _state("research posting times", studio_source="idea")
    norm = normalize_plan(state, plan)
    # the note DOES fire while the query is still set and nothing came back...
    assert any("web research you asked for could not be reached" in n for n in turn_notes(state, plan, norm, 1))
    # ...which is why dispatch nulls it first in generation projects (mirrors the guard)
    if plan.web_search_query and not dispatch_mod.allows_research(state):
        plan.web_search_query = None
    assert not any("web research you asked for could not be reached" in n for n in turn_notes(state, plan, norm, 1))


def test_allows_research_is_the_dispatch_gate():
    assert dispatch_mod.allows_research({"studio_source": "agent"})
    assert dispatch_mod.allows_research({"studio_source": "assist"})
    assert dispatch_mod.allows_research({})
    assert not dispatch_mod.allows_research({"studio_source": "idea"})
