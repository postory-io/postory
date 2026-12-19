"""A merge written by the thread planner with two spaces at the join is saved
with one; the user's own spacing, newlines and untouched parts stay as written."""

from __future__ import annotations

from app.agents.graph.pipeline.thread_edits import thread_apply_node
from app.agents.graph.pipeline.thread_spacing import single_spaced
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan, ThreadOperation as Op

from tests.support.fakes.graph import FakeCtx

PARTS = ["Hook  with my own double space", "Part two.", "Part three.",
         "How do you like to manage your schedule?", "I'm curious: week or month?"]


def _ctx(parts=PARTS):
    state = {"posts": [{"id": "t1", "post": parts[0], "parts": list(parts), "is_thread": True}],
             "archived_posts": [], "selected_post_id": "t1", "_turn_message": "merge parts 4 and 5"}
    # The renumber call after the remove returns no parts (the thread has no numbering).
    return FakeCtx(state, responses=[{"parts": []}])


def test_join_run_is_one_space_and_the_users_own_run_stays():
    assert single_spaced("schedule?  I'm curious", PARTS) == "schedule? I'm curious"
    assert single_spaced("a   b", PARTS) == "a b"
    assert single_spaced("Hook  with my own double space", PARTS, PARTS[0]) == PARTS[0]


def test_newlines_tabs_and_leading_spaces():
    assert single_spaced("one.\n\n  two", PARTS) == "one.\n\n  two"  # an indent after a newline stays
    assert single_spaced("a\t\tb", PARTS) == "a\t\tb"
    assert single_spaced("  added part", PARTS) == "added part"
    assert single_spaced("  kept", ["  kept"], "  kept") == "  kept"


async def test_merge_with_a_double_space_saves_one_and_keeps_the_other_parts():
    ctx = _ctx()
    merged = f"{PARTS[3]}  {PARTS[4]}"
    plan = ThreadEditPlan(operations=[Op(action="edit", post_id="t1", index=4, content=merged),
                                      Op(action="remove", post_id="t1", index=5)])
    out = (await thread_apply_node(ctx, plan)).output
    assert out["updated"] == 2 and out["failed"] == 0
    parts = ctx.state["posts"][0]["parts"]
    assert parts == [*PARTS[:3], f"{PARTS[3]} {PARTS[4]}"]


async def test_an_add_keeps_every_user_part_byte_identical():
    ctx = _ctx()
    plan = ThreadEditPlan(operations=[Op(action="add", post_id="t1", position=0,
                                         content="  Thanks  for reading.")])
    out = (await thread_apply_node(ctx, plan)).output
    assert out["updated"] == 1
    assert ctx.state["posts"][0]["parts"] == [*PARTS, "Thanks for reading."]
