"""The chat's typed redo of named posts (dev chats of the QA).

1. A typed new version's writer reads code's task and the message, never the planner's brief —
   it brought back a fact an edit had corrected; a repeated message takes one corrections slot.
2. With a post selected, "Recreate posts 6 and 7: …" replaces posts 6 and 7, never two new posts
   beside them — the selection drops; never broadened to the batch without a quoted number.
3. "Recreate posts 1 and 3": each new post in its own target's slot; old post 2 stays post 2.
4. The faithful option of "Turn this into 3 posts" carries the whole text.
5. A model's 9999-12-31T23:59 in a zone behind UTC is "which time?", never a crash.
"""

from app.agents.graph.pipeline.briefs import build_brief
from app.agents.graph.pipeline.planner import NAMED_RECREATE_REQUEST, NEW_VERSION_REQUEST, normalize_plan
from app.agents.graph.pipeline.regeneration import (
    MAX_CORRECTIONS, REGENERATE_IDS_KEY, router_regeneration_ids, settle_regeneration, with_correction,
)
from app.agents.graph.pipeline.schedule_ops import resolve_time
from app.agents.graph.pipeline.schedule_schemas import ScheduleOp
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.graph.routing import route_mapper
from app.agents.tools.post_core_manage import restore_last_archived_core
from app.agents.tools.post_order import SLOT_KEYS, place_pending_posts
from tests.support.fakes.graph import FakeCtx
from tests.test_typed_regeneration import SOURCE, state_with_batch


# -- 1 ------------------------------------------------------------------------------------------

def test_a_typed_new_version_reads_codes_task_and_the_message_never_the_planners_brief():
    stale = "I built it over 7 weekends"  # the planner's reading of the original; an edit made it 9
    for selected in (None, "p1"):
        state = state_with_batch(_turn_message="Give me a new version of post 2", selected_post_id=selected)
        state["posts"][1]["post"] = "I built it over 9 weekends."
        state[REGENERATE_IDS_KEY] = ["p1"]
        norm = normalize_plan(state, PostPlan(brief=f"A new version of post 2: {stale}", sub_mode="FROM_TEXT",
                                              source_text=SOURCE, redo_kind="new_versions"))
        assert norm.recreate_source_text == "I built it over 9 weekends." and not norm.plan.source_text
        assert norm.recreate_request.startswith(NEW_VERSION_REQUEST)
        brief = build_brief(state, norm, 0, 1, "English", "", "", "", "")
        assert stale not in brief and SOURCE not in brief
        assert "<user_message>\nGive me a new version of post 2\n</user_message>" in brief


def test_several_named_posts_each_get_codes_task_with_the_message():
    state = state_with_batch(_turn_message="Recreate posts 1 and 2")
    state[REGENERATE_IDS_KEY] = ["p0", "p1"]
    norm = normalize_plan(state, PostPlan(brief="new versions, 7 weekends", sub_mode="FROM_TEXT"))
    for item in norm.board_recreate:
        assert item.recreate_request.startswith(NAMED_RECREATE_REQUEST) and "Recreate posts 1 and 2" in item.recreate_request


def test_a_shared_plan_of_new_versions_drops_the_planners_brief():
    state = state_with_batch(_turn_message="Recreate posts 1 and 2 as 4 posts")
    state[REGENERATE_IDS_KEY] = ["p0", "p1"]
    norm = normalize_plan(state, PostPlan(brief="four posts on 7 weekends", sub_mode="FROM_TEXT", count=4,
                                          count_explicit=True, count_quote="4 posts", redo_kind="new_versions"))
    assert not norm.board_recreate and "7 weekends" not in norm.plan.brief
    assert "Recreate posts 1 and 2 as 4 posts" in norm.plan.brief


def test_a_button_recreate_and_an_add_keep_their_own_ask():
    state = state_with_batch(_turn_message="add the GitHub link", selected_post_id="p1")
    norm = normalize_plan(state, PostPlan(brief="add the GitHub link", sub_mode="FROM_TEXT", adds_details=True,
                                          archive_first="selected"))
    assert norm.adds_to_post and norm.recreate_request == "add the GitHub link"


def test_a_repeated_message_takes_one_corrections_slot_and_real_ones_stay():
    fixes = [f"fix {n}" for n in range(MAX_CORRECTIONS - 1)]
    closer = "Make post 2 closer to my original"
    once = with_correction(fixes, closer)
    twice = with_correction(once, "  make post 2 closer to my  original ")
    assert len(twice) == MAX_CORRECTIONS and twice[0] == "fix 0" and twice[-1].strip().startswith("make")
    assert sum(1 for c in twice if "closer" in c) == 1
    assert MAX_CORRECTIONS > 8


# -- 2 ------------------------------------------------------------------------------------------

def _board(n: int, **extra) -> dict:
    state = state_with_batch(**extra)
    state["posts"] = [{"id": f"b{i}", "post": f"post {i}", "language": "English"} for i in range(1, n + 1)]
    return state


def test_a_selection_drops_when_the_message_names_other_posts_by_number():
    state = _board(7, selected_post_id="b5", _turn_message="Recreate posts 6 and 7: it was Saturday")
    decision = {"regenerate_post_ids": ["b6", "b7"], "regenerate_quote": "posts 6 and 7"}
    assert router_regeneration_ids(state, decision) == ["b6", "b7"]
    route_mapper(FakeCtx(state), {"intent": "CREATE", **decision})
    assert state[REGENERATE_IDS_KEY] == ["b6", "b7"] and state["selected_post_id"] is None
    norm = normalize_plan(state, PostPlan(brief="fix", sub_mode="FROM_TEXT", redo_kind="correction"))
    assert norm.regeneration_ids == ["b6", "b7"] and norm.total_posts == 2


def test_a_selection_is_never_broadened_without_a_number_the_message_holds():
    """The guard: the router's batch ids, a quote with no number, or a number the message does
    not hold leave the selected post alone."""
    for message, decision in (
            ("Lead with what I built", {"regenerate_post_ids": ["b1", "b2", "b3"]}),
            ("Lead with what I built", {"regenerate_post_ids": ["b1", "b2"], "regenerate_quote": "them"}),
            ("Recreate it", {"regenerate_post_ids": ["b1", "b3"], "regenerate_quote": "posts 1 and 3"}),
            ("Recreate post 2", {"regenerate_post_ids": ["b2"], "regenerate_quote": "post 2"})):
        state = _board(3, selected_post_id="b2", _turn_message=message)
        expected = ["b2"] if decision["regenerate_post_ids"] == ["b2"] else []
        assert router_regeneration_ids(state, decision) == expected
        route_mapper(FakeCtx(state), {"intent": "CREATE", **decision})
        assert state["selected_post_id"] == "b2"
    # Only the posts both reads name: a batch id beside the named one is dropped.
    state = _board(3, selected_post_id="b2", _turn_message="Redo post 3")
    assert router_regeneration_ids(state, {"regenerate_post_ids": ["b1", "b3"], "regenerate_quote": "post 3"}) == ["b3"]


# -- 3 ------------------------------------------------------------------------------------------

def _settle(board_ids, ids, new_ids):
    state = {"posts": [{"id": i, "post": i} for i in board_ids], "_turn_archived_count": 0,
             **{f"_pending_post:{n}": {"id": n, "post": n, "planned_ordinal": k} for k, n in enumerate(new_ids)}}
    settle_regeneration(state, ids, [{"success": True, "post_id": n} for n in new_ids], len(new_ids))
    pending = [state.pop(f"_pending_post:{n}") for n in new_ids]
    return state, place_pending_posts(state["posts"], pending)


def test_each_replacement_takes_its_own_targets_slot():
    _state, board = _settle(["p1", "p2", "p3"], ["p1", "p3"], ["n1", "n3"])
    assert [p["id"] for p in board] == ["n1", "p2", "n3"]
    assert not any(k in p for p in board for k in SLOT_KEYS)
    # Named out of board order, and side by side.
    assert [p["id"] for p in _settle(["p1", "p2", "p3"], ["p3", "p1"], ["n3", "n1"])[1]] == ["n1", "p2", "n3"]
    assert [p["id"] for p in _settle(["p1", "p2", "p3", "p4"], ["p3", "p2"], ["n3", "n2"])[1]] == [
        "p1", "n2", "n3", "p4"]
    # Fewer new posts than targets (three made one) share the first slot, as before.
    assert [p["id"] for p in _settle(["p1", "p2", "p3", "p4"], ["p1", "p2", "p3"], ["n"])[1]] == ["n", "p4"]
    # One redo of one post: its slot.
    assert [p["id"] for p in _settle(["p1", "p2", "p3"], ["p2"], ["n2"])[1]] == ["p1", "n2", "p3"]


def test_restore_puts_each_replaced_post_back_before_its_own_replacement():
    """"Recreate posts 1 and 3", then "restore" (both at once, one batch) put the old posts at
    the end, as posts 4 and 5: the group restore appended and ignored each one's anchor."""
    state, board = _settle(["p1", "p2", "p3"], ["p1", "p3"], ["n1", "n3"])
    state["posts"] = board
    assert restore_last_archived_core(state)["restored_count"] == 2
    assert [p["id"] for p in state["posts"]] == ["p1", "n1", "p2", "p3", "n3"]
    assert not any(k in p for p in state["posts"] for k in ("restore_before_id", "restore_index"))
    # Out of board order and side by side, as undo's exact ids too.
    state, board = _settle(["p1", "p2", "p3", "p4"], ["p3", "p2"], ["n3", "n2"])
    state["posts"] = board
    assert restore_last_archived_core(state, ["p3", "p2"])["restored_count"] == 2
    assert [p["id"] for p in state["posts"]] == ["p1", "p2", "n2", "p3", "n3", "p4"]


def test_a_group_restore_keeps_board_order_and_appends_when_no_anchor_is_left():
    """Posts archived together go back in their own order: one anchored on another restored with
    it follows it; a whole board archived (no anchor left on the board) goes last, as before."""
    from app.agents.tools.post_core import archive_posts_core

    state = {"posts": [{"id": i, "post": i} for i in ("a", "b", "c", "d")]}
    archive_posts_core(state, ["a", "b"])
    state["posts"].append({"id": "n", "post": "n"})
    restore_last_archived_core(state)
    assert [p["id"] for p in state["posts"]] == ["a", "b", "c", "d", "n"]
    state = {"posts": [{"id": i, "post": i} for i in ("a", "b", "c")]}
    archive_posts_core(state, ["a", "b", "c"])
    state["posts"] = [{"id": "n1", "post": "n1"}, {"id": "n2", "post": "n2"}]
    restore_last_archived_core(state)
    assert [p["id"] for p in state["posts"]] == ["n1", "n2", "a", "b", "c"]


def test_a_restored_target_goes_back_before_its_own_replacement():
    state, board = _settle(["p1", "p2", "p3"], ["p1", "p3"], ["n1", "n3"])
    state["posts"] = board
    assert restore_last_archived_core(state, ["p3"])["success"]
    assert [p["id"] for p in state["posts"]] == ["n1", "p2", "p3", "n3"]
    assert restore_last_archived_core(state, ["p1"])["success"]
    assert [p["id"] for p in state["posts"]] == ["p1", "n1", "p2", "p3", "n3"]


# -- 4 ------------------------------------------------------------------------------------------

def test_the_faithful_option_of_several_posts_carries_the_whole_text():
    state = state_with_batch(_turn_message=f"Turn this into 3 posts: {SOURCE}")
    norm = normalize_plan(state, PostPlan(brief="Turn the user's text into 3 posts", sub_mode="FROM_TEXT",
                                          source_text=SOURCE, count=3, count_explicit=True, count_quote="3 posts"))
    brief = build_brief(state, norm, 0, 3, "English", "", "", "", "")
    assert "WHOLE text" in brief and "every sentence of it" in brief
    assert "WHOLE text" not in build_brief(state, norm, 1, 3, "English", "an angle", "", "", "")


# -- 5 ------------------------------------------------------------------------------------------

def test_a_time_past_year_9999_in_utc_is_asked_never_a_crash():
    state = {"_turn_message": "schedule it for 9999-12-31 23:59", "_timezone": "America/New_York"}
    op = ScheduleOp(action="move", list="calendar", position=1, at_local="9999-12-31T23:59",
                    at_quote="9999-12-31 23:59")
    assert resolve_time(state, op) is None
    state["_timezone"] = "Europe/Kyiv"  # ahead of UTC: still a real time
    assert resolve_time(state, op) is not None


# -- 6 ------------------------------------------------------------------------------------------

def test_a_correction_redo_keeps_every_earlier_correction_over_the_faithful_source():
    """Live turn 3 (r2): "Recreate posts 1 and 3: we bake at 6 am, not 5" wrote post 1 back to the
    original's "March" though "April, not March" was listed in its brief: its writer is the faithful
    option, whose mode rule put the source first. The rule and the list now say a listed correction
    wins over the source; the faithful option stays (the post stays close to the original)."""
    from app.agents.graph.pipeline.regeneration import CORRECTIONS_KEY, LATEST_BATCH_KEY
    from app.agents.shared.post_guidelines import WRITER_MODE_RULES

    april, bake = "In post 1 it was April, not March", "Recreate posts 1 and 3: we bake at 6 am, not 5"
    faithful = WRITER_MODE_RULES["FROM_TEXT_FIRST"]
    assert "an earlier one the task lists, is such a change: it wins over the source text at that fact" in faithful
    assert "the opening, order and every other sentence stay the source's" in faithful
    # Posts corrected differently (one per post) and alike (one shared plan): each keeps April.
    for others in ([], [april]):
        state = state_with_batch(_turn_message=bake)
        state[LATEST_BATCH_KEY][CORRECTIONS_KEY] = {"p0": [april], **({"p2": others} if others else {})}
        state[REGENERATE_IDS_KEY] = ["p0", "p2"]
        norm = normalize_plan(state, PostPlan(brief="fix the bake time", sub_mode="FROM_TEXT", source_text=SOURCE,
                                              redo_kind="correction"))
        item = norm.board_recreate[0] if norm.board_recreate else norm
        assert bool(norm.board_recreate) == (not others)
        brief = build_brief(state, item, 0, 1, "English", "", "", "", "")
        assert faithful in brief and SOURCE in brief and f'1. "{april}"' in brief
        assert 'wins over "Source text" wherever the two differ' in brief
