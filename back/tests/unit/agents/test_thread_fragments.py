"""A thread's parts first-class in the chat — a piece of a part changed in place (``fragment``), the
kept-words check at validate time (``words_changed``, never a dead end at apply), and part ops that keep every word.

The prod case (paraphrased): a 2-part thread, part 2 holding numbered points; "in part 2 rewrite
point 1" came as a whole-part edit with rewrite=false and was refused at apply (KEPT_AS_WRITTEN). No model call.
"""

from __future__ import annotations

import pytest

from app.agents.graph.agent_v2.actions import Batch, PartOp
from app.agents.graph.agent_v2.edit_adapters import PartsError, _splice, part_ops, thread_plan
from app.agents.graph.agent_v2.validate import check_batch

pytestmark = pytest.mark.unit

PART_1 = "Three habits that changed my mornings."
PART_2 = "1. Wake up at six and drink water.\n2. Walk for ten minutes outside.\n3. Write one page before email."


def _state(message: str, parts: list[str] | None = None) -> dict:
    parts = parts or [PART_1, PART_2]
    return {"_turn_message": message, "posts": [{"id": "p1", "post": parts[0], "parts": parts}]}


def _errors(state: dict, action: dict) -> list[dict]:
    return check_batch(state, Batch.model_validate({"actions": [action]}).actions, [])


def test_a_fragment_edit_changes_only_its_piece_byte_for_byte():
    ops = [PartOp(op="edit", part=2, fragment="Wake up at six and drink water.",
                  text="Start the day with a glass of water at six.")]
    planned, fixed = part_ops(ops, 2, [PART_1, PART_2])
    assert planned == [{"action": "edit", "index": 2, "content": PART_2.replace(
        "Wake up at six and drink water.", "Start the day with a glass of water at six.")}]
    assert fixed == [2]


def test_the_prod_ask_as_a_fragment_passes_validate_and_the_whole_part_copy_is_refused_with_the_way_out():
    state = _state("in 2 part rewrite 1 part")
    fragment = {"kind": "thread", "target": "1", "ops": [
        {"op": "edit", "part": 2, "fragment": "Wake up at six and drink water.",
         "text": "Start the day with a glass of water at six."}]}
    assert _errors(state, fragment) == []
    # What prod sent: the whole part with point 1 reworded, rewrite false — refused now at validate, with its parts.
    whole = {"kind": "thread", "target": "1", "rewrite": False, "ops": [
        {"op": "edit", "part": 2, "text": PART_2.replace("Wake up at six and drink water.",
                                                         "Start the day with a glass of water at six.")}]}
    errors = _errors(state, whole)
    assert [e["code"] for e in errors] == ["words_changed"]
    assert errors[0]["parts"] == [2] and set(errors[0]["words"]) <= {"wake", "up", "and", "drink", "water."}
    assert "fragment" in errors[0]["hint"] and "rewrite true" in errors[0]["hint"]


def test_holds_a_link_added_to_each_part_never_fixes_the_users_typos():
    parts = ["Try the plugn for docs.", "It works in the browsr."]
    state = _state("add the github link to each part", parts)
    fixed_typos = {"kind": "thread", "target": "1", "ops": [
        {"op": "edit", "part": 1, "text": "Try the plugin for docs. github.com/a"},
        {"op": "edit", "part": 2, "text": "It works in the browser. github.com/b"}]}
    assert [e["code"] for e in _errors(state, fixed_typos)] == ["words_changed"]
    kept = {"kind": "thread", "target": "1", "ops": [
        {"op": "edit", "part": 1, "text": "Try the plugn for docs. github.com/a"},
        {"op": "edit", "part": 2, "text": "It works in the browsr. github.com/b"}]}
    assert _errors(state, kept) == []
    # A whole-part reword the user asked for passes with rewrite true.
    assert _errors(state, {**fixed_typos, "rewrite": True}) == []


def test_a_fragment_the_part_does_not_hold_is_refused():
    state = _state("in part 2 rewrite point 1")
    retyped = {"kind": "thread", "target": "1", "ops": [
        {"op": "edit", "part": 2, "fragment": "Wake at six and drink water.", "text": "New."}]}
    assert [e["code"] for e in _errors(state, retyped)] == ["fragment_not_found"]
    # Numbered as the ops before left it: after removing part 1, "part 1" is the old part 2.
    ok = {"kind": "thread", "target": "1", "ops": [
        {"op": "remove", "part": 1},
        {"op": "edit", "part": 1, "fragment": "Walk for ten minutes outside.", "text": "Walk outside."}]}
    assert _errors(_state("x", [PART_1, PART_2, "Done."]), ok) == []
    with pytest.raises(PartsError) as exc:
        part_ops([PartOp(op="edit", part=1, fragment="Walk", text="Run")], 2, [PART_1, PART_2])
    assert exc.value.code == "fragment_not_found"


def test_a_fragment_removed_takes_its_line_and_a_mid_line_piece_leaves_one_space():
    assert _splice(PART_2, "2. Walk for ten minutes outside.", "") == \
        "1. Wake up at six and drink water.\n3. Write one page before email."
    assert _splice("One two three four.", "two three", "") == "One four."
    # Whitespace-tolerant when the copy's spacing differs; the rest stays exactly.
    assert _splice("Line  one\nnext", "Line one", "First") == "First\nnext"
    assert _splice("abc", "zzz", "y") is None


def test_merge_split_move_add_before_and_delete_keep_every_word():
    parts = ["Alpha one.", "Beta two.", "Gamma three."]
    state = _state("merge parts 1 and 2", parts)
    merge = {"kind": "thread", "target": "1", "ops": [
        {"op": "edit", "part": 1, "text": "Alpha one. Beta two."}, {"op": "remove", "part": 2}]}
    assert _errors(state, merge) == []
    split = {"kind": "thread", "target": "1", "ops": [
        {"op": "edit", "part": 3, "text": "Gamma"}, {"op": "add", "at": 4, "text": "three."}]}
    assert _errors(state, split) == []
    move = {"kind": "thread", "target": "1", "ops": [{"op": "reorder", "order": [3, 1, 2]}]}
    assert _errors(state, move) == []
    before = {"kind": "thread", "target": "1", "ops": [{"op": "add", "at": 2, "text": "New middle."}]}
    assert _errors(state, before) == []
    delete = {"kind": "thread", "target": "1", "ops": [{"op": "remove", "part": 2}]}
    assert _errors(state, delete) == []


def test_a_fragment_part_never_goes_to_the_edit_writer():
    from app.agents.graph.pipeline.thread_kept_words import THEIR_PARTS_KEY
    from app.agents.graph.pipeline.thread_rewrites import rewrite_targets
    from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan
    from app.agents.graph.agent_v2.actions import ThreadAction

    parts = [PART_1, PART_2, "Closing thought."]
    state = _state("rewrite part 1 and in part 2 change point 3", parts)
    action = ThreadAction(kind="thread", target="1", rewrite=True, ops=[
        PartOp(op="edit", part=1), PartOp(op="edit", part=2, fragment="Write one page before email.",
                                         text="Journal one page first.")])
    plan, fixed = thread_plan(action, "p1", parts)
    assert fixed == [2]
    plan = ThreadEditPlan.model_validate(plan)
    assert rewrite_targets(state, plan) == {"p1": [1, 2]}
    assert rewrite_targets({**state, THEIR_PARTS_KEY: {"p1": fixed}}, plan) == {"p1": [1]}
