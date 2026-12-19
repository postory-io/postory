"""Three thread-edit defects.

1. Two edit (or remove) ops of one part: the second replaced the first and an item was lost
   under "Updated!". Now re-planned once with the part named; a
   plan that still changes a part twice is not applied, and the reply says so.
2. A plan with no operations replied "There is no thread post to edit in this chat." over a
   thread on the board. Now: nothing changed, rephrase — "no thread" only without one.
3. "remove part 4" on a numbered thread left 1, 2, 4. Round 1's planner flag
   (``numbered_parts``) and its renumbering edits failed QA (a missed flag; a swap undone by
   edits written in post-reorder positions; other words disturbed), so they are gone: after
   the structural ops applied, one renumber call reads the thread as it stands, and code
   keeps a part's new text only when nothing but its numbers changed.
"""

from __future__ import annotations

from app.agents.graph.pipeline.thread_edits import thread_apply_node
from app.agents.graph.pipeline.thread_kept_words import kept_words_feedback
from app.agents.graph.pipeline.thread_numbering import (
    RenumberedPart, ThreadRenumber, match_parts, only_numbers_changed,
)
from app.agents.graph.pipeline.thread_one_op import DOUBLED_PART, doubled_parts, doubled_reply
from app.agents.graph.pipeline.thread_planner_prompt import _THREAD_PLANNER_INSTRUCTION
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan, ThreadOperation as Op
from app.agents.graph.pipeline.thread_turn_outcome import NO_THREAD, NOTHING_CHANGED

from tests.support.fakes.graph import FakeCtx

LIST = ["Five tools I use every day 🧵", "1. Notion for notes", "2. Linear for tasks",
        "3. Slack for chat", "4. Loom for video"]


def _ctx(parts=LIST, responses=None, **extra):
    state = {"posts": [{"id": "t1", "post": parts[0], "parts": list(parts), "is_thread": True}],
             "archived_posts": [], "selected_post_id": "t1", "_turn_message": "edit it", **extra}
    return FakeCtx(state, responses=responses) if responses else FakeCtx(state)


def _edit(index, content):
    return Op(action="edit", post_id="t1", index=index, content=content)


def _plan(ops, rewrites=True):
    return ThreadEditPlan(operations=ops, rewrites_wording=rewrites)


# --- 1. two ops of one part --------------------------------------------------------------

async def test_two_edits_of_one_part_are_replanned_with_the_part_named():
    both = f"{LIST[2]}\nlinear.app"
    ctx = _ctx(responses=[_plan([_edit(3, both)])])
    out = (await thread_apply_node(ctx, _plan([_edit(3, f"{LIST[2]}\nlinear.app"),
                                               _edit(3, "2. Linear for tasks!")]))).output
    assert out["updated"] == 1 and out["failed"] == 0
    assert ctx.state["posts"][0]["parts"][2] == both
    (call,) = ctx.run_calls
    assert call["run_id"] == "thread-plan-one-op" and "post t1 part 3" in call["node_input"]


async def test_a_replan_that_still_changes_a_part_twice_applies_nothing():
    doubled = _plan([_edit(3, "2. Linear for tasks\nlinear.app"), _edit(3, "2. Linear!")])
    ctx = _ctx(responses=[doubled])
    out = (await thread_apply_node(ctx, doubled)).output
    assert out == {"updated": 0, "failed": 0, "error": DOUBLED_PART.format(parts="part 3")}
    assert ctx.state["posts"][0]["parts"] == LIST
    assert ctx.state["archived_posts"] == []  # no version, no "Updated!"


async def test_a_failed_replan_applies_nothing():
    doubled = _plan([_edit(2, "1. Notion\nnotion.so"), _edit(2, "1. Notion!")])
    ctx = _ctx(responses=[RuntimeError("planner down")])
    out = (await thread_apply_node(ctx, doubled)).output
    assert out["updated"] == 0 and "part 2" in out["error"]
    assert ctx.state["posts"][0]["parts"] == LIST


async def test_an_exact_repeat_loses_nothing_and_applies_once():
    # No responses scripted: a re-plan would fail the test.
    ctx = _ctx()
    out = (await thread_apply_node(ctx, _plan([_edit(2, "1. Notion\nnotion.so")] * 2))).output
    assert out["updated"] == 1
    assert ctx.state["posts"][0]["parts"] == [LIST[0], "1. Notion\nnotion.so", *LIST[2:]]

    # The same remove twice removed the part that slid into its place.
    ctx = _ctx()
    remove = Op(action="remove", post_id="t1", index=4)
    out = (await thread_apply_node(ctx, _plan([remove, remove], rewrites=False))).output
    assert out["updated"] == 1
    assert ctx.state["posts"][0]["parts"] == [*LIST[:3], LIST[4]]


def test_doubled_parts_reads_ops_never_text():
    plan = _plan([_edit(2, "a"), _edit(2, "b"), Op(action="remove", post_id="t1", index=4),
                  Op(action="remove", post_id="t1", index=4), Op(action="add", post_id="t1", content="x"),
                  Op(action="add", post_id="t1", content="y"), _edit(5, "c")])
    assert doubled_parts(plan) == [("t1", 2), ("t1", 4)]
    assert doubled_reply(doubled_parts(plan)) == DOUBLED_PART.format(parts="parts 2 and 4")


# --- 2. a plan with nothing to apply ----------------------------------------------------

async def test_no_operations_with_a_thread_says_nothing_changed():
    ctx = _ctx()
    out = (await thread_apply_node(ctx, ThreadEditPlan())).output
    assert out == {"updated": 0, "failed": 0, "error": NOTHING_CHANGED}
    assert ctx.state["posts"][0]["parts"] == LIST


async def test_no_operations_without_a_thread_keeps_the_no_thread_reply():
    single = FakeCtx({"posts": [{"id": "p1", "post": "One post", "parts": None}],
                      "archived_posts": [], "_turn_message": "edit it"})
    assert (await thread_apply_node(single, ThreadEditPlan())).output["error"] == NO_THREAD
    empty = FakeCtx({"posts": [], "archived_posts": [], "_turn_message": "edit it"})
    assert (await thread_apply_node(empty, ThreadEditPlan())).output["error"] == NO_THREAD
    # A single post selected beside a thread: the selection is the target, and it is no thread.
    mixed = _ctx()
    mixed.state["posts"].append({"id": "p1", "post": "One post", "parts": None})
    mixed.state["selected_post_id"] = "p1"
    assert (await thread_apply_node(mixed, ThreadEditPlan())).output["error"] == NO_THREAD


# --- 3. a numbered thread stays numbered -------------------------------------------------

def _renumber(**texts):
    """A renumber reply: part index (p2=...) -> its new text."""
    return ThreadRenumber(parts=[RenumberedPart(index=int(k[1:]), content=v) for k, v in texts.items()])


def _renumber_call(ctx):
    (call,) = [c for c in ctx.run_calls if c["run_id"] == "thread-renumber"]
    return call["node_input"]


def test_the_planner_no_longer_renumbers_and_edits_a_part_once():
    assert "numbered_parts" not in ThreadEditPlan.model_fields
    assert "code renumbers the thread" in _THREAD_PLANNER_INSTRUCTION
    assert "At most ONE operation per part" in _THREAD_PLANNER_INSTRUCTION
    assert "list number it shifts" not in kept_words_feedback({"t1": ["browsr"]})


async def test_remove_renumbers_the_thread_as_it_stands_in_one_undo():
    ctx = _ctx(responses=[_renumber(p4="3. Loom for video")])
    out = (await thread_apply_node(ctx, _plan([Op(action="remove", post_id="t1", index=4)],
                                              rewrites=False))).output
    assert out["updated"] == 1 and out["failed"] == 0
    assert ctx.state["posts"][0]["parts"] == [*LIST[:3], "3. Loom for video"]
    shown = _renumber_call(ctx)
    assert "(4 parts)" in shown and "4. Loom for video" in shown and "3. Slack" not in shown
    archived = ctx.state["archived_posts"]
    assert len(archived) == 1 and archived[0]["parts"] == LIST  # one snapshot: undo takes the turn back


async def test_add_renumbers_the_parts_after_the_new_one():
    zoom = "3. Zoom for calls"
    ctx = _ctx(responses=[_renumber(p5="4. Slack for chat", p6="5. Loom for video")])
    out = (await thread_apply_node(ctx, _plan([Op(action="add", post_id="t1", position=4, content=zoom)],
                                              rewrites=False))).output
    assert out["updated"] == 1 and out["failed"] == 0
    assert ctx.state["posts"][0]["parts"] == [*LIST[:3], zoom, "4. Slack for chat", "5. Loom for video"]
    shown = _renumber_call(ctx)
    assert shown.index(zoom) < shown.index("3. Slack for chat") and "(6 parts)" in shown


async def test_a_swap_renumbers_after_the_reorder_and_keeps_it():
    """QA's swap of parts 4 and 5: renumbering runs on the swapped thread, never before it."""
    ctx = _ctx(responses=[_renumber(p4="3. Loom for video", p5="4. Slack for chat")])
    out = (await thread_apply_node(ctx, _plan([Op(action="reorder", post_id="t1", order=[1, 2, 3, 5, 4])],
                                              rewrites=False))).output
    assert out["updated"] == 1 and out["failed"] == 0
    assert ctx.state["posts"][0]["parts"] == [*LIST[:3], "3. Loom for video", "4. Slack for chat"]
    shown = _renumber_call(ctx)
    assert shown.index("4. Loom for video") < shown.index("3. Slack for chat")


async def test_a_renumber_that_changes_words_is_rejected_for_that_part_only():
    typo = [*LIST[:3], "3. Slakc for chat", "4. Lomo for video"]
    ctx = _ctx(parts=typo, responses=[_renumber(p2="1. Notion for notes ✨", p4="3. Lomo for video")])
    await thread_apply_node(ctx, _plan([Op(action="remove", post_id="t1", index=4)], rewrites=False))
    assert ctx.state["posts"][0]["parts"] == [*LIST[:3], "3. Lomo for video"]
    ctx = _ctx(parts=typo, responses=[_renumber(p4="3. Loom for video")])  # its typo fixed
    await thread_apply_node(ctx, _plan([Op(action="remove", post_id="t1", index=4)], rewrites=False))
    assert ctx.state["posts"][0]["parts"] == [*LIST[:3], "4. Lomo for video"]


async def test_counters_renumber_with_typos_kept():
    counted = ["Tools I use 1/4", "Notoin for notes 2/4", "Linear for taks 3/4", "Loom for video 4/4"]
    ctx = _ctx(parts=counted, responses=[_renumber(p1="Tools I use 1/3", p2="Notoin for notes 2/3",
                                                   p3="Loom for video 3/3")])
    await thread_apply_node(ctx, _plan([Op(action="remove", post_id="t1", index=3)], rewrites=False))
    assert ctx.state["posts"][0]["parts"] == ["Tools I use 1/3", "Notoin for notes 2/3", "Loom for video 3/3"]


async def test_a_failed_renumber_keeps_the_structural_result():
    for reply in (RuntimeError("model down"), "not json"):
        ctx = _ctx(responses=[reply])
        out = (await thread_apply_node(ctx, _plan([Op(action="remove", post_id="t1", index=4)],
                                                  rewrites=False))).output
        assert out["updated"] == 1 and out["failed"] == 0
        assert ctx.state["posts"][0]["parts"] == [*LIST[:3], LIST[4]]


async def test_an_edit_only_plan_never_renumbers():
    ctx = _ctx()  # no responses scripted: any model call fails the test
    out = (await thread_apply_node(ctx, _plan([_edit(2, "1. Notion for notes and docs")]))).output
    assert out["updated"] == 1 and not ctx.run_calls


def test_only_numbers_changed_compares_text_never_reads_numbers():
    assert only_numbers_changed("4. Loom for video", "3. Loom for video")
    assert only_numbers_changed("Tools 1/4 🧵", "Tools 1/3 🧵")
    assert not only_numbers_changed("4. Loom", "4. Loom")  # unchanged
    assert not only_numbers_changed("4. Loom", "4) Loom")  # punctuation is the user's
    assert not only_numbers_changed("4. Lomo", "3. Loom")  # a word changed
    assert not only_numbers_changed("Web3 tools 4/5", "Web2 tools 4/4")  # a word's digit
    assert not only_numbers_changed("4. Loom", "3. Loom\nloom.com")  # a word added
    assert not only_numbers_changed("4. Loom", "  ")


# --- round 3: the model's index is not trusted --------------------------------------------

async def test_a_text_goes_to_the_part_it_matches_not_the_index_the_model_gave():
    """"remove part 4" got index 3 with "3. Loom" (the list number,
    the hook being part 1); Loom is part 4, so part 4 becomes "3. Loom"."""
    ctx = _ctx(responses=[_renumber(p3="3. Loom for video")])
    out = (await thread_apply_node(ctx, _plan([Op(action="remove", post_id="t1", index=4)],
                                              rewrites=False))).output
    assert out["updated"] == 1 and out["failed"] == 0
    assert ctx.state["posts"][0]["parts"] == [*LIST[:3], "3. Loom for video"]
    assert len(ctx.state["archived_posts"]) == 1  # still one undo for the turn


def test_a_text_matching_two_parts_takes_the_index():
    tips = ["Tips 🧵", "Tip 1/4", "Tip 2/4", "Tip 3/4"]
    assert match_parts(tips, _renumber(p3="Tip 2/3").parts) == {3: "Tip 2/3"}
    assert match_parts(tips, _renumber(p2="Tip 1/3", p3="Tip 2/3", p4="Tip 3/3").parts) == {
        2: "Tip 1/3", 3: "Tip 2/3", 4: "Tip 3/3"}
    assert match_parts(tips, _renumber(p1="Tip 2/3").parts) == {}  # several match, index none of them


def test_a_text_matching_no_part_or_a_taken_part_is_dropped():
    parts = [*LIST[:3], "4. Loom for video"]
    assert match_parts(parts, _renumber(p4="3. Loom for videos").parts) == {}  # a word changed
    assert match_parts(parts, _renumber(p4="4. Loom for video").parts) == {}  # nothing changed
    both = ThreadRenumber(parts=[RenumberedPart(index=3, content="3. Loom for video"),
                                 RenumberedPart(index=4, content="5. Loom for video")])
    assert match_parts(parts, both.parts) == {4: "3. Loom for video"}  # the second claims a taken part
