"""A length in words, or of one piece, is never a character limit on the post.

"make the first line of post 1 one short sentence of at most 5 words": the planner set a
5-character limit (quote "at most 5 words") and the 265-character post became "Walk.". Undo
restored the text but kept the limit, and the next number-less edit cut the post again.
Code applies a length only when the planner says it counts the whole post's characters
(``length_counts``); undo puts the earlier limit back, none too; a stored limit
the text is over no longer holds.
"""

import asyncio

from app.agents.graph.pipeline.edit_plan_resolution import resolve_edit_plan
from app.agents.graph.pipeline.planner import normalize_plan, stored_char_limit
from app.agents.graph.pipeline.schemas import EditPlan, PostPlan
from app.agents.graph.pipeline.thread_caps import requested_scope
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan
from app.agents.tools.post_undo import stage_revert
from tests.support.fakes.graph import FakeCtx

LONG = "Walking every morning changed how I think. " * 6  # 264 characters


def _edit_state(message, **post):
    return {"posts": [{"id": "p1", "post": LONG, **post}], "_turn_message": message,
            "selected_post_id": None}


def _edit_plan(**fields):
    return {"operations": [{"post_id": "p1", "op": "polish", "instruction": "Make the first line short",
                            "shape_scope": "piece"}], **fields}


def _resolved(message, **fields):
    plan, answer = asyncio.run(resolve_edit_plan(FakeCtx(state=_edit_state(message)), _edit_plan(**fields)))
    assert answer is None
    return plan


def test_five_words_is_no_five_character_limit_on_an_edit():
    message = "make the first line of post 1 one short sentence of at most 5 words"
    plan = _resolved(message, user_char_limit=5, char_limit_quote="at most 5 words", length_counts="words")
    assert plan.user_char_limit is None


def test_a_piece_in_characters_is_no_limit_on_the_post():
    message = "make the first line of post 1 under 40 characters"
    plan = _resolved(message, user_char_limit=40, char_limit_quote="under 40 characters",
                     length_counts="piece_characters")
    assert plan.user_char_limit is None


def test_an_unnamed_unit_is_no_limit():
    message = "keep post 1 under 120 characters"
    plan = _resolved(message, user_char_limit=120, char_limit_quote="under 120 characters")
    assert plan.user_char_limit is None


def test_the_whole_posts_characters_hold():
    message = "keep post 1 under 120 characters"
    plan = _resolved(message, user_char_limit=120, char_limit_quote="under 120 characters",
                     length_counts="post_characters", char_limit_is_max=True)
    assert plan.user_char_limit == 120


def test_a_create_in_words_has_no_character_length():
    state = {"mode": {"name": "Auto", "slug": "auto"}, "_turn_message": "write a post of at most 50 words"}
    norm = normalize_plan(state, PostPlan(brief="tea", user_char_limit=50, char_limit_quote="at most 50 words",
                                          user_char_target=50, char_target_quote="at most 50 words",
                                          length_counts="words"))
    assert norm.plan.user_char_limit is None and norm.char_target is None


def test_a_thread_part_in_words_is_no_cap():
    state = {"_turn_message": "make part 1 at most 5 words"}
    words = ThreadEditPlan(char_limit=5, char_limit_quote="at most 5 words", length_counts="words")
    chars = ThreadEditPlan(char_limit=5, char_limit_quote="at most 5 words", length_counts="post_characters")
    assert requested_scope(state, words) is None
    assert requested_scope(state, chars) is not None


def test_unknown_length_counts_is_empty():
    assert EditPlan(length_counts="Characters!").length_counts == ""
    assert EditPlan(length_counts="post_characters").length_counts == "post_characters"


def _undo_state(limit):
    return {"posts": [{"id": "p1", "post": "Walk.", "requested_char_limit": limit}]}


def test_undo_restores_no_limit():
    state = _undo_state(5)
    assert stage_revert(state, "p1", {"id": "v1", "post": LONG, "requested_char_limit": None})
    update = state["_pending_update:p1"]
    assert update["content"] == LONG and "requested_char_limit" in update and update["requested_char_limit"] is None


def test_undo_restores_the_earlier_limit():
    state = _undo_state(5)
    stage_revert(state, "p1", {"id": "v1", "post": LONG, "requested_char_limit": 300})
    assert state["_pending_update:p1"]["requested_char_limit"] == 300


def test_an_old_snapshot_leaves_the_limit_to_the_stale_guard():
    state = _undo_state(5)
    stage_revert(state, "p1", {"id": "v1", "post": LONG})
    assert "requested_char_limit" not in state["_pending_update:p1"]


def test_a_stored_limit_the_text_is_over_no_longer_holds():
    assert stored_char_limit({}, {"post": LONG, "requested_char_limit": 5}) is None
    assert stored_char_limit({}, {"post": LONG, "requested_char_limit": 300}) == 300
    assert stored_char_limit({}, {"post": "x", "parts": ["a" * 100, "b" * 50], "requested_char_limit": 80}) is None
    assert stored_char_limit({}, {"post": LONG}) is None


def test_the_board_recreate_drops_a_stored_limit_the_text_is_over():
    """qa round 1: a hand-edited 270-character post kept 130; Recreate all posts wrote 115 and stored 130."""
    from app.agents.graph.pipeline.planner import _board_recreate_plan

    state = {"posts": [{"id": "p1", "post": LONG, "requested_char_limit": 130},
                       {"id": "p2", "post": "Short and sweet.", "requested_char_limit": 130}],
             "_turn_message": "Recreate all posts"}
    items = _board_recreate_plan(state, PostPlan(brief="Recreate", archive_first="all")).board_recreate
    assert [item.plan.user_char_limit for item in items] == [None, 130]
    assert items[0].char_limit != 130 and items[1].char_limit == 130


def test_the_thread_over_default_note_ignores_a_stale_limit():
    from app.agents.graph.pipeline.planner import DEFAULT_MAX_CHARS
    from app.agents.graph.pipeline.thread_fit import over_default_entries

    long_part = "a" * (DEFAULT_MAX_CHARS + 20)
    post = {"id": "t1", "post": long_part, "parts": [long_part, "b"], "is_thread": True}
    stale = {"posts": [{**post, "requested_char_limit": 50}]}
    kept = {"posts": [{**post, "requested_char_limit": DEFAULT_MAX_CHARS + 100}]}
    assert over_default_entries(stale, "t1", [long_part, "b"], {long_part}) != []
    assert over_default_entries(kept, "t1", [long_part, "b"], {long_part}) == []
