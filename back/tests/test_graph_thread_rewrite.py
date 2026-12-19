"""A whole-thread wording rewrite is written by the edit writer.

The thread planner wrote "shorten every part" / "make it punchier" as near-copies (under
6% shorter). A plan flagged ``rewrites_wording`` whose edit ops cover every part
of each thread it targets now goes to the account's writer model whole (the single-post
rewrite path), and the writer's parts are applied as the plan's edit ops. The decision
reads the structured plan only; every other plan keeps the planner's texts.
"""

import asyncio
import json

import pytest

from app.agents.graph.pipeline.edits import _run_edit_op
from app.agents.graph.pipeline.schemas import EditOperation
from app.agents.graph.pipeline.thread_edits import thread_apply_node
from app.agents.graph.pipeline.thread_rewrites import rewrite_targets
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan, ThreadOperation
from tests.support.fakes.graph import FakeCtx
from tests.test_graph_edit_loop import WRITER_SLUG, _pinned_model_config  # noqa: F401 — autouse

PART_1 = "5 plugins that chnage how you work with Claude Code, and honestly all of them are really great.\n\n1. Graphify - a knowlege graph of your repo"
PART_2 = "2. Impeccable - one skill aginst AI-slop UI that you basically really need"
SHORT = ["5 plugins that change how you work.\n\n1. Graphify - a repo knowledge graph",
         "2. Impeccable - one skill against AI-slop UI"]


def _thread(post_id="t1", parts=(PART_1, PART_2)):
    return {"id": post_id, "post": parts[0], "parts": list(parts), "is_thread": True, "model": WRITER_SLUG}


def _state(*posts, **extra):
    state = {"posts": list(posts) or [_thread()], "archived_posts": [],
             "_turn_message": "Shorten every part"}
    state.update(extra)
    return state


def _edit(index, content="near-copy", post_id="t1"):
    return ThreadOperation(action="edit", post_id=post_id, index=index, content=content)


def _plan(ops, **extra):
    return ThreadEditPlan(operations=ops, **{"rewrites_wording": True, **extra})


def _reply(parts):
    return json.dumps({"text": parts[0], "parts": parts})


# --- the decision: structured plan in, which path out ----------------------------

def test_a_wording_rewrite_of_every_part_goes_to_the_writer():
    assert rewrite_targets(_state(), _plan([_edit(1), _edit(2)])) == {"t1": None}


def test_a_whole_thread_ask_the_planner_edited_partly_still_goes_to_the_writer():
    # The planner's flag, not its op coverage: it once emitted only part 1 for "Shorten every part".
    assert rewrite_targets(_state(), _plan([_edit(1)], covers_every_part=True)) == {"t1": None}
    assert rewrite_targets(_state(), _plan([_edit(1)], covers_every_part=True,
                                           rewrites_wording=False)) == {}


@pytest.mark.parametrize("plan", [
    _plan([_edit(1), _edit(2)], rewrites_wording=False),              # add-only: words kept
    _plan([_edit(1), _edit(2), ThreadOperation(action="add", post_id="t1", content="x")]),
    _plan([_edit(1), ThreadOperation(action="remove", post_id="t1", index=2)]),
    _plan([_edit(1), _edit(2)], char_limit=200, char_limit_quote="under 200"),
    _plan([_edit(2)], char_limit=150, char_limit_parts=[2]),
    _plan([_edit(1), _edit(2)], error="No such part.", error_code="out_of_range"),
    _plan([_edit(1), _edit(2)], shortfall="The video names only 2 plugins."),
    _plan([]),
], ids=["no-rewrite", "add", "remove", "char-cap", "named-part-cap",
        "error", "shortfall", "no-ops"])
def test_every_other_plan_keeps_the_planners_texts(plan):
    assert rewrite_targets(_state(), plan) == {}


def test_a_thread_only_partly_covered_takes_only_its_named_parts():
    # A partly covered thread is a named-part rewrite, no longer the planner's alone.
    state = _state(_thread("t1"), _thread("t2"))
    plan = _plan([_edit(1), _edit(2), _edit(1, post_id="t2")])
    assert rewrite_targets(state, plan) == {"t1": None, "t2": [1]}
    full = _plan([_edit(1), _edit(2), _edit(1, post_id="t2"), _edit(2, post_id="t2")])
    assert rewrite_targets(state, full) == {"t1": None, "t2": None}


def test_a_single_post_is_no_whole_thread_rewrite():
    single = {"id": "s1", "post": "One post", "model": WRITER_SLUG}
    assert rewrite_targets(_state(single), _plan([_edit(1, post_id="s1")])) == {}


# --- the writer, without staging an update -------------------------------------

async def test_the_writer_hands_back_its_parts_without_staging_an_update():
    ctx = FakeCtx(_state(), responses=[_reply(SHORT)])
    op = EditOperation(post_id="t1", op="rewrite", instruction="Shorten every part")
    result = await _run_edit_op(ctx, op, 0, persist=False)
    assert result == {"success": True, "kind": "written", "post_id": "t1", "parts": SHORT}
    assert "_pending_update:t1" not in ctx.state and not ctx.state.get("_has_pending_update")


# --- the thread path applies the writer's parts ---------------------------------

def _apply(state, plan, **ctx_kw):
    ctx = FakeCtx(state, **ctx_kw)
    return asyncio.run(thread_apply_node(ctx, plan)).output, ctx


def test_a_shorten_of_every_part_applies_the_writers_parts():
    state = _state()
    summary, ctx = _apply(state, _plan([_edit(1), _edit(2)]), responses=[_reply(SHORT)])
    assert summary["updated"] == 2 and summary["failed"] == 0
    assert state["posts"][0]["parts"] == SHORT and state["posts"][0]["post"] == SHORT[0]
    # The pre-turn thread is archived once, as any thread edit does.
    assert [p["parts"] for p in state["archived_posts"]] == [[PART_1, PART_2]]
    assert "_pending_update:t1" not in state
    (call,) = ctx.run_calls
    assert call["run_id"] == "edit0-try1"
    assert "Apply the instruction to the WHOLE thread" in call["node_input"]
    assert "Shorten every part" in call["node_input"]
    # Each part's length and its about-two-thirds target ride with the request.
    assert f"part 1: {len(PART_1)} -> about {round(len(PART_1) * 2 / 3)} characters" in call["node_input"]


def test_two_ticked_threads_with_no_planned_op_are_each_rewritten_whole():
    """FIX 2: "make it shorter" over two ticked threads, the planner's whole-thread flag and no op:
    each ticked thread gets the writer's parts, the unticked post stays (never "Nothing was changed")."""
    other = {"id": "s1", "post": "A single post.", "model": WRITER_SLUG}
    state = _state(_thread("t1"), other, _thread("t2"), selected_post_id=None, selected_post_ids=["t1", "t2"],
                   _turn_message="make it shorter")
    summary, ctx = _apply(state, _plan([], covers_every_part=True), responses=[_reply(SHORT), _reply(SHORT)])
    assert summary["updated"] == 4 and summary["failed"] == 0 and not summary.get("error")
    by_id = {p["id"]: p for p in state["posts"]}
    assert by_id["t1"]["parts"] == SHORT and by_id["t2"]["parts"] == SHORT
    assert by_id["s1"]["post"] == "A single post."
    assert len(ctx.run_calls) == 2


def test_a_writer_that_fails_leaves_the_planners_parts():
    state = _state()
    summary, ctx = _apply(state, _plan([_edit(1, "P1 planner"), _edit(2, "P2 planner")]),
                          responses=[RuntimeError("provider down")])
    assert summary["updated"] == 2
    assert state["posts"][0]["parts"] == ["P1 planner", "P2 planner"]


def test_a_writer_returning_the_thread_unchanged_leaves_the_planners_parts():
    state = _state()
    summary, _ctx = _apply(state, _plan([_edit(1, "P1 planner"), _edit(2, "P2 planner")]),
                           responses=[_reply([PART_1, PART_2])])
    assert state["posts"][0]["parts"] == ["P1 planner", "P2 planner"]


def test_a_free_x_account_keeps_280_per_part_after_the_writer():
    state = _state(social_connection_platform="x", _social_connection_data={"verified_type": "none"},
                   _turn_message="Make it punchier")
    over = [SHORT[0] + " " + "x" * 290, SHORT[1]]
    summary, ctx = _apply(state, _plan([_edit(1), _edit(2)]), responses=[_reply(over), _reply(SHORT)])
    assert summary["updated"] == 2 and state["posts"][0]["parts"] == SHORT
    assert [c["run_id"] for c in ctx.run_calls] == ["edit0-try1", "edit0-try2"]
    assert "280" in ctx.run_calls[0]["node_input"]
