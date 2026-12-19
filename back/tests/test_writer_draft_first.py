"""The writer drafts first, its facts question after the post.

(ChatGPT 6.2 Sol): "write a post about my coffee grinder launch for X" saved no
post: the writer's own gate returned missing_facts with no text and the turn ended on
its question. (the planner's question): a solid draft first, the question
after it, billed as a created post. The writer's question now follows its draft the same way;
the protection (no disclaimer saved) stays: a writer that still writes nothing is sent
back once to draft, then the turn asks, free. Decided by fields only.
"""

import json

import pytest

from app.agents.graph.finalize import create_finalize_node
from app.agents.graph.pipeline import dispatch
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.post_runs import DRAFT_FIRST_FEEDBACK, run_one_post
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.graph.pipeline.writers import writer_instruction

_JSON_INSTRUCTION = writer_instruction("create")
from tests.support.fakes.graph import FakeCtx

# The node module's autouse fixtures (offline batch guard, pinned writer model).
from tests.test_graph_dispatch_node import (  # noqa: F401
    WRITER_SLUG,
    _offline_batch_guard,
    _pinned_model_config,
    _run,
    _state,
    _summary,
)

QUESTION = "What is the grinder, when does it launch, and what makes it different?"
DRAFT = json.dumps({"text": "My coffee grinder is almost here. More soon.", "parts": None,
                    "facts_question": QUESTION})
DRAFT_WITH_GAP = json.dumps({"text": "My coffee grinder is almost here.", "parts": None,
                             "facts_question": QUESTION, "shortfall": "The brief names no launch date."})
EMPTY = json.dumps({"text": "", "parts": None, "missing_facts": True, "facts_question": QUESTION})
PLAN = {"brief": "a post about my coffee grinder launch", "count": 1, "count_explicit": True}


def test_the_writer_is_told_to_draft_and_ask_after():
    assert "write no post" not in _JSON_INSTRUCTION
    assert "still write the" in _JSON_INSTRUCTION and '"facts_question"' in _JSON_INSTRUCTION
    # The protection: the post never speaks about the writer.
    assert "never write about yourself" in _JSON_INSTRUCTION
    # QA minor: a Grok draft said "It's live now." for a launch the user only said they have.
    assert "nor whether it has already happened" in " ".join(_JSON_INSTRUCTION.split())


async def test_a_draft_with_a_question_is_saved_and_carries_it():
    state = _state(studio_source="idea")
    norm = normalize_plan(state, PostPlan(brief="my coffee grinder launch", count=1))
    ctx = FakeCtx(state, responses=[DRAFT])
    result = await run_one_post(ctx, WRITER_SLUG, "BRIEF", norm, 0)
    assert result["success"] is True and result["facts_question"] == QUESTION
    assert len(ctx.run_calls) == 1


async def test_a_writer_that_writes_nothing_is_sent_back_once_to_draft():
    state = _state(studio_source="idea")
    norm = normalize_plan(state, PostPlan(brief="my coffee grinder launch", count=1))
    ctx = FakeCtx(state, responses=[EMPTY, DRAFT])
    result = await run_one_post(ctx, WRITER_SLUG, "BRIEF", norm, 0)
    assert result["success"] is True and result["facts_question"] == QUESTION
    assert len(ctx.run_calls) == 2
    assert DRAFT_FIRST_FEEDBACK in str(ctx.run_calls[1]["node_input"])


async def test_the_users_own_text_carries_no_writer_question():
    state = _state(studio_source="idea")
    norm = normalize_plan(state, PostPlan(brief="b", sub_mode="FROM_TEXT", source_text="My launch went well.",
                                          count=1))
    ctx = FakeCtx(state, responses=[json.dumps({"text": "My launch went well.", "parts": None,
                                                "facts_question": QUESTION})])
    result = await run_one_post(ctx, WRITER_SLUG, "BRIEF", norm, 0)
    assert result["success"] is True and "facts_question" not in result


async def test_the_turn_saves_the_draft_and_asks_after_it():
    state = _state(studio_source="assist", _turn_message="write a post about my coffee grinder launch for X")
    summary = _summary(await _run(FakeCtx(state, responses=[DRAFT_WITH_GAP]), dict(PLAN)))
    assert summary["created"] == 1 and summary["facts_question"] == QUESTION
    assert "The brief names no launch date." not in summary["notes"]  # the question asks for that gap
    message = (await create_finalize_node(FakeCtx(state), summary)).message.parts[0].text
    assert message.endswith(f"\n\n{QUESTION}")  # one question, after the draft's line
    assert message.count("?") == QUESTION.count("?")
    assert not state.get("_noop")  # billed as a created post


async def test_the_planners_question_wins_over_the_writers():
    state = _state(studio_source="assist", _turn_message="write a post about my coffee grinder launch for X")
    summary = _summary(await _run(FakeCtx(state, responses=[DRAFT]),
                                  {**PLAN, "facts_question": "When does it launch?"}))
    assert summary["facts_question"] == "When does it launch?"


async def test_a_post_with_no_question_asks_nothing():
    state = _state(studio_source="assist", _turn_message="a post about morning routines")
    reply = json.dumps({"text": "Mornings set the day.", "parts": None, "facts_question": ""})
    summary = _summary(await _run(FakeCtx(state, responses=[reply]),
                                  {"brief": "morning routines", "count": 1, "count_explicit": True}))
    assert summary["created"] == 1 and not summary.get("facts_question")


@pytest.mark.parametrize("key, value", [("_web_search_result", "facts"),
                                        ("_parsed_fresh", True)])
async def test_a_read_source_drops_the_writers_question(key, value):
    state = _state(studio_source="assist", _turn_message="a post about the launch", **{key: value},
                   _parsed_content="the page")
    summary = _summary(await _run(FakeCtx(state, responses=[DRAFT]), dict(PLAN)))
    assert summary["created"] == 1 and not summary.get("facts_question")


async def test_writers_that_write_nothing_twice_still_ask_free(monkeypatch):
    async def _writer(ctx, slug, brief, norm, index, guard):
        return {"success": False, "missing_facts": True, "reason": "no facts", "facts_question": QUESTION}

    monkeypatch.setattr(dispatch, "run_one_post", _writer)
    state = _state(studio_source="assist", _turn_message="write a post about my coffee grinder launch for X")
    summary = _summary(await _run(FakeCtx(state), dict(PLAN)))
    assert summary["created"] == 0 and summary["error"] == QUESTION


@pytest.mark.parametrize("v2, asks", [(True, True), (False, False)])
async def test_a_chat_v2_brief_keeps_the_writers_question(v2, asks):
    """Every chat v2 create sets the handoff brief, which a consultant's handoff
    (it asked already) uses to skip the question — so no v2 turn ever asked. A v2 action (``NO_REPLAN_KEY``) asks."""
    from app.agents.shared.constants import NO_REPLAN_KEY
    from app.agents.tools.handoff import HANDOFF_BRIEF_KEY

    state = _state(_turn_message="write a post about my coffee grinder launch for X",
                   **{HANDOFF_BRIEF_KEY: "a post about the user's coffee grinder launch", NO_REPLAN_KEY: v2})
    summary = _summary(await _run(FakeCtx(state, responses=[DRAFT]), dict(PLAN)))
    assert summary["created"] == 1
    assert (summary.get("facts_question") == QUESTION) is asks
