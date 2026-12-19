"""A thread with a fixed part count that cannot hold every asked item says so.

"Exactly 2 parts listing all 50 states" under X's 280 came back as 2 parts with 8 states and no word
of the other 42. The writer keeps the count and says in ``shortfall`` how many it holds (the prompt
and the thread brief); the board post keeps that line beside the fit facts (``fit_facts.keep_fit``)
so ``generate_post`` / ``POST /api/v1/generations`` say it (``tests/unit/mcp/test_generation_shortfall.py``).
"""

from __future__ import annotations

import json

from app.agents.graph.pipeline.briefs import build_brief
from app.agents.graph.pipeline.dispatch import run_one_post
from app.agents.graph.pipeline.fit_facts import FIT_KEY, keep_fit, text_digest
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.graph.pipeline.writers import SHORTFALL_RULES
from tests.support.fakes.graph import FakeCtx
from tests.unit.agents.test_char_limit_fit import (  # noqa: F401  (its autouse fixtures)
    WRITER_SLUG,
    _norm,
    _offline_batch_guard,
    _pending,
    _pinned_model_config,
    _state,
)

SHORT = "2 parts of 280 characters hold 8 of the 50 states; ask for more parts to fit them all."


def test_a_shortfall_only_result_keeps_its_line_on_the_board_post():
    parts = ["50 states, part one.", "Part two."]
    state = {"_pending_post:p1": {"id": "p1", "post": parts[0], "parts": parts}}
    result = {"success": True, "post_id": "p1", "shortfall": SHORT}
    keep_fit(state, result)
    assert state["_pending_post:p1"][FIT_KEY] == {"digest": text_digest(parts), "shortfall": SHORT}
    assert result["shortfall"] == SHORT  # the chat's reply still reads it (dispatch.shortfall_notes)
    # A blank line is no shortfall: nothing staged.
    other = {"_pending_post:p1": {"id": "p1", "post": "a"}}
    keep_fit(other, {"success": True, "post_id": "p1", "shortfall": "  "})
    assert FIT_KEY not in other["_pending_post:p1"]


async def test_a_written_post_with_a_shortfall_keeps_it_through_run_one_post():
    state = _state()
    reply = json.dumps({"text": "MCP 2.0 fixes one root problem.", "parts": None,
                        "shortfall": "The page names only 3 fixes, so the list has 3."})
    result = await run_one_post(FakeCtx(state, responses=[reply]), WRITER_SLUG, "BASE BRIEF", _norm(state), 0)
    assert result["success"] is True
    [post] = _pending(state)
    assert post[FIT_KEY]["shortfall"] == "The page names only 3 fixes, so the list has 3."
    assert "note" not in post[FIT_KEY] and "cut" not in post[FIT_KEY]


def test_the_writer_and_the_thread_brief_name_the_fixed_count_shortfall():
    # The thread brief names it, only when the count is fixed; the writer's shortfall rule defers to it.
    assert "unless the brief names it so" in SHORTFALL_RULES
    state = _state("a thread of exactly 2 parts listing all 50 US states")
    fixed = build_brief(state, normalize_plan(state, PostPlan(brief="50 states", is_thread=True, thread_parts=2)),
                        0, 1, "English", "", "", "", "")
    assert "EXACTLY 2 parts" in fixed and "When 2 parts within the limit cannot hold them all" in fixed
    free = build_brief(state, normalize_plan(state, PostPlan(brief="50 states", is_thread=True)),
                       0, 1, "English", "", "", "", "")
    assert "cannot hold them all" not in free and "with nothing dropped" in free
