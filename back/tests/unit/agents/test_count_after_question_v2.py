"""A chat v2 turn that ran no action keeps its request for the next turn: "create 3 posts from
this video" → the agent asked in its own words → "go" still quotes "3"; a turn that ran a batch keeps nothing."""

import pytest

from app.agents.graph.agent_v2 import executor
from app.agents.graph.agent_v2.apply_tool import BATCH_KEY
from app.agents.graph.pipeline.planner import count_quoted
from app.agents.graph.routing import domain_entry_node
from app.agents.shared.turn_quotes import ASKED_REQUEST_KEY, PENDING_REQUEST_KEY
from tests.support.fakes.graph import FakeCtx, text_event

FIRST = "https://www.youtube.com/watch?v=BdsCVvEYgHU create 3 posts from this video"


def _enter(state, message):
    domain_entry_node(FakeCtx(state, [text_event("user", message)]), message)
    return state


async def _no_action_turn(state):
    return [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]


@pytest.mark.asyncio
async def test_a_turn_that_ran_nothing_keeps_its_count_for_the_answer():
    state = _enter({"posts": []}, FIRST)
    await _no_action_turn(state)
    assert state[PENDING_REQUEST_KEY] == FIRST

    _enter(state, "go")
    assert state[ASKED_REQUEST_KEY] == FIRST
    assert count_quoted(state, 3, "create 3 posts")


@pytest.mark.asyncio
async def test_two_turns_that_ran_nothing_keep_the_first_request():
    state = _enter({"posts": []}, FIRST)
    await _no_action_turn(state)
    _enter(state, "go")
    await _no_action_turn(state)  # the agent asked again
    _enter(state, "3")
    assert count_quoted(state, 3, "create 3 posts") and count_quoted(state, 3, "3")


@pytest.mark.asyncio
async def test_a_turn_that_ran_a_batch_carries_no_count():
    state = _enter({"posts": []}, FIRST)
    await _no_action_turn(state)
    _enter(state, "go")
    state[BATCH_KEY] = {"turn": "other", "actions": []}  # not this turn's: still no action here
    state[PENDING_REQUEST_KEY] = ""  # what a turn that ran its batch leaves (nothing kept)
    _enter(state, "write a post about tea")
    assert not state[ASKED_REQUEST_KEY]
    assert not count_quoted(state, 3, "create 3 posts")
