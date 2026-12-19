"""Several posts selected in a chat (``agents/shared/selection``).

The selection's store and its cleanups, the code scope of a plan touching posts outside it (v1 ``scope_to_selection``,
v2 ``edit_adapters.selection_scope``, manage, the regeneration router ids), the Translate quick action, the Recreate
wipe, the v2 prompt's marks and the executor's single-replacement rule. No model call.
"""

from __future__ import annotations

import pytest

from app.agents.shared import selection
from app.agents.shared.constants import RECREATE_INTENT, TRANSLATE_INTENT, TURN_INTENT_KEY, TURN_TRANSLATE_LANGUAGES_KEY

pytestmark = pytest.mark.unit


def _board(*ids: str) -> list[dict]:
    return [{"id": i, "post": f"text of {i}"} for i in ids]


# --- the store ------------------------------------------------------------------------------- #
def test_one_post_is_the_single_key_and_several_the_list_each_write_clearing_the_other():
    assert selection.selection_delta(["a"]) == {"selected_post_id": "a", "selected_post_ids": []}
    assert selection.selection_delta(["c", "a", "c"]) == {"selected_post_id": None, "selected_post_ids": ["c", "a"]}
    assert selection.selection_delta([]) == {"selected_post_id": None, "selected_post_ids": []}


def test_selected_ids_are_the_live_ones_in_board_order_and_a_set_single_key_wins():
    state = {"posts": _board("a", "b", "c"), "selected_post_ids": ["c", "gone", "a"]}
    assert selection.selected_ids(state) == ["a", "c"]
    # A writer naming one post (an open by the chat's words) selects it alone, whatever the list held.
    assert selection.selected_ids({**state, "selected_post_id": "b"}) == ["b"]


def test_a_post_leaving_the_board_leaves_the_selection_and_one_left_is_the_single_key_again():
    state = {"posts": _board("a", "b", "c"), "selected_post_id": None, "selected_post_ids": ["a", "c"]}
    assert selection.drop_from_selection(state, ["a"]) is True
    assert state["selected_post_id"] == "c" and state["selected_post_ids"] == []
    assert "_selection_replace_pending" not in state  # one of several is never "replaced"
    assert selection.drop_from_selection(state, ["b"]) is False
    # The one selected post going asks for its single replacement, unless the caller says it replaces nothing.
    assert selection.drop_from_selection(state, ["c"]) is True
    assert state["selected_post_id"] is None and state["_selection_replace_pending"] is True
    quiet = {"selected_post_id": "a"}
    selection.drop_from_selection(quiet, ["a"], replace=False)
    assert quiet["selected_post_id"] is None and "_selection_replace_pending" not in quiet


def test_a_one_post_boards_hidden_selection_goes_when_the_board_grows_unless_the_change_brought_it():
    state = {"selected_post_id": "a"}
    assert selection.growth_reset_delta(state, _board("a"), _board("a", "b")) == {
        "selected_post_id": None, "selected_post_ids": []}
    assert selection.growth_reset_delta(state, _board("a", "b"), _board("a", "b", "c")) == {}  # it was visible
    assert selection.growth_reset_delta(state, _board("a"), _board("a")) == {}
    # The post the chat's words opened onto the board is the user's pick.
    assert selection.growth_reset_delta({"selected_post_id": "b"}, _board("a"), _board("a", "b")) == {}


# --- the code scope ---------------------------------------------------------------------------- #
def _several(message: str = "make it shorter") -> dict:
    return {"posts": _board("p1", "p2", "p3"), "selected_post_id": None, "selected_post_ids": ["p1", "p3"],
            "_turn_message": message}


def test_a_plan_on_an_unselected_post_named_nowhere_is_narrowed_to_the_selected_ones():
    from app.agents.graph.pipeline.authorization import scope_to_selection

    ops = ["p1", "p2", "p3"]
    assert scope_to_selection(_several(), ops, lambda op: op, branch="t") == ["p1", "p3"]
    # The user's words naming post 2 this turn keep it.
    named = _several("make it shorter and post 2")
    assert scope_to_selection(named, ops, lambda op: op, branch="t", target_quote="and post 2") == ops
    # A plan naming only another post is the user naming it ("make post 2 shorter").
    assert scope_to_selection(_several(), ["p2"], lambda op: op, branch="t") == ["p2"]


def test_the_translate_quick_action_translates_only_the_selected_originals():
    from app.agents.graph.pipeline.edit_planner_recovery import _quick_translation_operations

    state = {**_several(), TURN_INTENT_KEY: TRANSLATE_INTENT, TURN_TRANSLATE_LANGUAGES_KEY: ["German"]}
    assert [op.post_id for op in _quick_translation_operations(state)] == ["p1", "p3"]
    none = {**state, "selected_post_ids": []}
    assert [op.post_id for op in _quick_translation_operations(none)] == ["p1", "p2", "p3"]


def test_a_manage_save_keeps_the_selected_posts_and_the_agents_targets_stand():
    from app.agents.graph.pipeline.authorization import scope_to_selection
    from app.agents.shared.turn_quotes import AGENT_READ

    state = _several("archive them")
    assert scope_to_selection(state, ["p1", "p3"], lambda op: op, branch="manage") == ["p1", "p3"]
    assert scope_to_selection(state, ["p1", "p2"], lambda op: op, branch="manage") == ["p1"]
    assert scope_to_selection(state, ["p1", "p2"], lambda op: op, branch="manage", target_quote=AGENT_READ) == ["p1", "p2"]


def test_a_regeneration_of_the_selected_posts_keeps_the_selection_and_one_of_others_drops_it():
    from app.agents.graph.pipeline.regeneration import drop_selection, router_regeneration_ids

    state = _several("recreate them")
    assert router_regeneration_ids(state, {"regenerate_post_ids": ["p1", "p3"]}) == ["p1", "p3"]
    assert drop_selection(state, ["p1", "p3"]) is False
    assert router_regeneration_ids(state, {"regenerate_post_ids": ["p2"]}) == []  # not named in words
    named = _several("recreate post 2")
    assert router_regeneration_ids(named, {"regenerate_post_ids": ["p2"], "regenerate_quote": "post 2"}) == ["p2"]
    assert drop_selection(named, ["p2"]) is True
    assert named["selected_post_ids"] == [] and named["selected_post_id"] is None


def test_the_recreate_button_never_wipes_the_board_with_several_selected():
    from app.agents.graph.pipeline.authorization import wipe_authorized

    assert wipe_authorized({**_several(), TURN_INTENT_KEY: RECREATE_INTENT}) is False
    assert wipe_authorized({"posts": _board("p1", "p2"), TURN_INTENT_KEY: RECREATE_INTENT}) is True


def test_an_image_with_several_selected_goes_to_the_chat():
    from app.agents.graph.pipeline.image_offer_card import default_post

    assert default_post(_several()) is None
    assert default_post({**_several(), "selected_post_id": "p3"})["id"] == "p3"


def _image(targets: list[str], **extra):
    from app.agents.graph.agent_v2.actions import ImageAction

    return ImageAction.model_validate({"kind": "image", "targets": targets, "prompt": "A blue circle.",
                                       "quote": "Draw a blue circle", **extra})


def test_a_v2_image_replacing_one_ticked_posts_image_keeps_its_target():
    from app.agents.graph.agent_v2.validate import check_image

    action = _image(["1"], replace=1)
    check_image(_several("Draw a blue circle"), 1, action, [action])
    assert action.targets == ["1"]


# --- the older graph's thread edit ------------------------------------------------------------------ #
T1 = ["Part one of the first thread, long enough to be shortened by the writer.", "Its second part, also long."]
T2 = ["Part one of the second thread, long enough to be shortened as well.", "Its second part, long too."]


def _threads(**extra) -> dict:
    posts = [{"id": "t1", "post": T1[0], "parts": list(T1), "is_thread": True},
             {"id": "p2", "post": "A single post."},
             {"id": "t3", "post": T2[0], "parts": list(T2), "is_thread": True}]
    return {"posts": posts, "archived_posts": [], "selected_post_id": None, "selected_post_ids": ["t1", "t3"],
            "_turn_message": "make it shorter", **extra}


def _no_op_plan(**extra):
    from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan

    return ThreadEditPlan(operations=[], **{"rewrites_wording": True, "covers_every_part": True, **extra})


def test_a_whole_thread_wording_plan_with_no_op_rewrites_every_selected_thread():
    """qa FIX 2: the planner flagged the whole thread and emitted no op -> every ticked thread to the writer."""
    from app.agents.graph.pipeline.thread_rewrites import rewrite_targets

    assert rewrite_targets(_threads(), _no_op_plan()) == {"t1": None, "t3": None}
    one = _threads(selected_post_id="t3", selected_post_ids=[])
    assert rewrite_targets(one, _no_op_plan()) == {"t3": None}
    sole = {"posts": [_threads()["posts"][0]], "_turn_message": "make it shorter"}
    assert rewrite_targets(sole, _no_op_plan()) == {"t1": None}
    # No whole-thread flag, no wording change, no selection on a larger board: still nothing to rewrite.
    assert rewrite_targets(_threads(), _no_op_plan(covers_every_part=False)) == {}
    assert rewrite_targets(_threads(), _no_op_plan(rewrites_wording=False)) == {}
    assert rewrite_targets(_threads(selected_post_ids=[]), _no_op_plan()) == {}
    # A ticked single post is no thread to rewrite part by part.
    assert rewrite_targets(_threads(selected_post_ids=["t1", "p2"]), _no_op_plan()) == {"t1": None}


# --- the prompts ------------------------------------------------------------------------------- #
def test_the_v2_board_marks_every_selected_post_and_says_the_rule_for_several():
    from app.agents.graph.agent_v2.prompt import SEVERAL_RULE, board_block

    block = board_block(_several())
    assert f"Selected: [1], [3] — {SEVERAL_RULE}" in block
    lines = {line.split(" ", 1)[0]: line for line in block.splitlines() if line.startswith("[")}
    assert "[selected]" in lines["[1]"] and "[selected]" in lines["[3]"] and "[selected]" not in lines["[2]"]


def test_a_long_v2_board_lists_each_selected_post_whole():
    from app.agents.graph.agent_v2.prompt import BOARD_FULL_CHARS, board_block

    long = "word " * (BOARD_FULL_CHARS // 3)
    state = {**_several(), "posts": [{"id": i, "post": f"{i} {long}"} for i in ("p1", "p2", "p3")]}
    block = board_block(state)
    assert "The selected post [1] in full:" in block and "The selected post [3] in full:" in block
    assert "The selected post [2] in full:" not in block


def test_the_older_graphs_summary_marks_every_selected_post():
    from app.agents.graph.summaries import build_posts_summary

    text = build_posts_summary(_several(), structure_only=True)
    assert "Selected posts: p1, p3" in text
    assert text.count("[SELECTED]") == 2


# --- the replacement ------------------------------------------------------------------------- #
@pytest.mark.parametrize("pending,selected", [(["n1"], "n1"), (["n1", "n2"], None)])
def test_the_v2_barrier_moves_the_selection_only_onto_a_single_replacement(pending, selected):
    from app.agents.graph.agent_v2.executor import barrier

    state = {"posts": [], "_selection_replace_pending": True,
             **{f"_pending_post:{i}": {"id": i, "post": i} for i in pending}}
    barrier(state)
    assert state.get("selected_post_id") == selected
    assert state["_selection_replace_pending"] is False


def test_archiving_one_of_several_selected_keeps_the_others():
    from app.agents.tools.post_core import archive_post_core

    state = {"_session_id": None, "posts": _board("p1", "p2", "p3"), "archived_posts": [],
             "selected_post_id": None, "selected_post_ids": ["p1", "p3"]}
    archive_post_core(state, "p1")
    assert state["selected_post_id"] == "p3" and state["selected_post_ids"] == []
    assert not state.get("_selection_replace_pending")
