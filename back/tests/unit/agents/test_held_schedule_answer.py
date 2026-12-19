""""Write a post for Threads … and schedule it for tomorrow at 9"
with two Threads accounts asked which one; "@handle" then went to MANAGE 3 of 9
times: "Saved to drafts!", no time, and the reply never said it was dropped.

A turn whose ``needs_account`` outcome held a schedule (its time, or
``params.held``) is remembered (``PENDING_SCHEDULE_KEY`` → ``ASKED_SCHEDULE_KEY``);
the router's ``answers_account_question`` (its read) then routes the answer to
SCHEDULE in code, which completes it at the kept time on that account.
"""

from __future__ import annotations

import pytest

from app.agents.graph.routing import route_mapper
from app.agents.shared.turn_quotes import (
    ASKED_SCHEDULE_KEY,
    PENDING_SCHEDULE_KEY,
    remember_account_ask,
    start_turn_request,
)
from tests.support.fakes.graph import FakeCtx

ASK = "Write a post for Threads about green tea and schedule it for tomorrow at 9"


@pytest.mark.parametrize("result", [
    {"code": "needs_account", "at": "2026-11-22T09:00:00+02:00"},  # the create turn's placement
    {"code": "needs_account", "params": {"held": 1, "handles": ["a", "b"]}},  # a schedule op
])
def test_an_account_ask_that_held_a_schedule_is_remembered_for_one_turn(result):
    state = {"_turn_message": ASK}
    remember_account_ask(state, [result])
    assert state[PENDING_SCHEDULE_KEY]
    start_turn_request(state)
    assert state[ASKED_SCHEDULE_KEY] and not state[PENDING_SCHEDULE_KEY]
    start_turn_request(state)
    assert not state[ASKED_SCHEDULE_KEY]  # the turn after the answer: gone


def test_an_ask_with_nothing_held_holds_no_schedule():
    state = {"_turn_message": "write a post for Threads"}
    remember_account_ask(state, [{"code": "needs_account"}])
    assert not state.get(PENDING_SCHEDULE_KEY)


def _routed(state: dict, decision: dict) -> str:
    route_mapper(FakeCtx(state), decision)
    return state["_turn_intent"]


@pytest.mark.parametrize("intent", ["MANAGE", "SCHEDULE", "CREATE"])
def test_the_account_answer_to_a_held_schedule_is_scheduled(intent):
    state = {"_turn_message": "@user_b", ASKED_SCHEDULE_KEY: "held", "_asked_request_message": ASK, "posts": []}
    assert _routed(state, {"intent": intent, "answers_account_question": True}) == "SCHEDULE"


def test_without_a_held_schedule_or_the_routers_read_the_intent_stands():
    state = {"_turn_message": "@user_b", "_asked_request_message": "write a post for Threads", "posts": []}
    assert _routed(state, {"intent": "MANAGE", "answers_account_question": True}) == "MANAGE"
    held = {"_turn_message": "save it as a draft", ASKED_SCHEDULE_KEY: "held", "posts": []}
    assert _routed(held, {"intent": "MANAGE", "answers_account_question": False}) == "MANAGE"
