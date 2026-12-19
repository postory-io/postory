"""A schedule turn that planned nothing marks its request asked only when
its reply asks something the next message answers.

"add an image and schedule it for tomorrow 9:00" on an empty board planned
``post_not_found`` ("I couldn't find that post"), yet ``schedule_apply_node`` marked the
request asked; the next turn's "write a short post about …" quoted its time and image
ask from it, so the new post was scheduled on both accounts and an image drawn and
charged. The mark now follows the plan's structured fields, as the reply does.
"""

from __future__ import annotations

import pytest

from app.agents.graph.pipeline.schedule import schedule_apply_node
from app.agents.shared.turn_quotes import ASKED_REQUEST_KEY, PENDING_REQUEST_KEY, start_turn_request
from tests.support.fakes.graph import FakeCtx

ASK = "add an image and schedule it for tomorrow 9:00"


def _state(posts: int = 0) -> dict:
    return {"_turn_message": ASK, "posts": [{"id": f"p{n}"} for n in range(1, posts + 1)]}


@pytest.mark.asyncio
@pytest.mark.parametrize("plan", [
    {"operations": [], "error_code": "post_not_found", "error": "I couldn't find that post."},
    {"operations": [], "error_code": "needs_post", "candidates": []},  # same not-found line
    {"operations": [], "error_code": "needs_post", "candidates": [1]},
    {"operations": [], "error_code": "other", "error": ""},  # "I couldn't tell what to do"
    {"operations": []},
])
async def test_a_no_op_that_asks_nothing_leaves_nothing_quotable(plan):
    state = _state(posts=1)
    await schedule_apply_node(FakeCtx(state), plan)
    assert not state.get(PENDING_REQUEST_KEY)
    start_turn_request(state)  # the next turn ("write a short post about …")
    assert not state.get(ASKED_REQUEST_KEY)


@pytest.mark.asyncio
async def test_which_post_marks_the_ask():
    state = _state(posts=2)
    await schedule_apply_node(FakeCtx(state), {"operations": [], "error_code": "needs_post", "candidates": [1, 2]})
    assert state[PENDING_REQUEST_KEY] == ASK
    start_turn_request(state)  # "the second one" may quote "tomorrow 9:00"
    assert state[ASKED_REQUEST_KEY] == ASK


@pytest.mark.asyncio
async def test_the_planners_question_marks_the_ask():
    state = _state()
    await schedule_apply_node(FakeCtx(state), {"operations": [], "error_code": "other",
                                               "error": "Which Threads account should it go on?"})
    assert state[PENDING_REQUEST_KEY] == ASK
