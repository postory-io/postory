"""QA round 3 on A4c.

1 — A bare "@handle" answering "pick one on the card, or name it when you
schedule" was demoted to ACCOUNT_CHECK: the routing exemption reads the asked
mark, and only a ``needs_account`` outcome set it. ``remember_account_ask`` is
now the one place a turn that tells the user to name or pick an account is
marked, from structured facts (a ``needs_account`` outcome, or the turn's new
posts left on no account); the schedule planner's own question marks too.

2 — The schedule planner's question reached an English user in Russian:
``localize_reply`` skipped English targets. A model-written line
(``model_written``) now goes through the translator into English too.
"""

from __future__ import annotations

import pytest

from app.agents.graph.reply_language import localize_reply
from app.agents.graph.schedule_finalize import schedule_finalize_node
from app.agents.shared.turn_quotes import (
    ASKED_REQUEST_KEY,
    PENDING_REQUEST_KEY,
    remember_account_ask,
    start_turn_request,
)
from app.agents.tools.post_limits import TURN_DESTINATION_ACCOUNT_KEY
from tests.support.fakes.graph import FakeCtx
from tests.test_graph_reply_language import model  # noqa: F401  (fixture)

ASK = "Write a post for Threads about green tea"


def _state(status=None, **extra) -> dict:
    state = {"_turn_message": ASK, **extra}
    if status:
        state[TURN_DESTINATION_ACCOUNT_KEY] = {"status": status, "platform": "threads", "id": None,
                                               "handles": ["a", "b"]}
    return state


@pytest.mark.parametrize("status", ["several", "none"])
def test_a_create_reply_that_leaves_its_post_on_no_account_marks_the_ask(status):
    state = _state(status)
    remember_account_ask(state)  # no placement ran: no results
    assert state[PENDING_REQUEST_KEY] == ASK
    start_turn_request(state)  # the answer's turn: "@b" is no account check (routing reads it)
    assert state[ASKED_REQUEST_KEY] == ASK


@pytest.mark.parametrize("status", [None, "main", "picked"])
def test_a_post_on_an_account_asks_nothing(status):
    state = _state(status)
    remember_account_ask(state)
    assert not state.get(PENDING_REQUEST_KEY)


def test_a_needs_account_outcome_still_marks():
    state = _state()
    remember_account_ask(state, [{"code": "needs_account"}])
    assert state[PENDING_REQUEST_KEY] == ASK


@pytest.mark.asyncio
async def test_the_schedule_planners_question_marks_the_ask():
    from app.agents.graph.pipeline.schedule import schedule_apply_node

    state = _state(_turn_message="schedule it tomorrow at 9")
    await schedule_apply_node(FakeCtx(state), {"operations": [], "error_code": "other",
                                               "error": "Which Threads account should it go on?"})
    assert state[PENDING_REQUEST_KEY] == "schedule it tomorrow at 9"


@pytest.mark.asyncio
async def test_a_model_written_line_is_put_into_english_too(model):  # noqa: F811
    model.reply = "Which Threads account should I schedule the post on?"
    russian = "На каком аккаунте Threads запланировать пост?"
    assert await localize_reply({}, russian, model_written=True) == model.reply
    (call,) = model.calls
    assert "English" in call.prompt and russian in call.prompt
    assert await localize_reply({}, "Created!") == "Created!" and len(model.calls) == 1  # code's English: no call


@pytest.mark.asyncio
async def test_the_schedule_planners_question_reaches_the_user_in_the_reply_language(model):  # noqa: F811
    model.reply = "Which Threads account should I schedule the post on?"
    state = {"_session_id": "t", "posts": []}
    event = await schedule_finalize_node(FakeCtx(state), {"error_code": "other",
                                                          "error": "На каком аккаунте Threads запланировать пост?"})
    assert event.content.parts[0].text == model.reply
