"""Round 3: a restore of "post N" never dead-ends on the live board's post N.

With board post 2 archived and the new post 2 scheduled, the planner saw "= board post 2" beside "(was board post
2)" and now and then planned a restore on the live post or asked "which post?" with one candidate ("I couldn't
identify a single post"). ``settle_restore_target`` settles it from the plan's fields and the listing.
"""

from __future__ import annotations

from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY
from app.agents.graph.pipeline.schedule_restore_target import settle_restore_target
from app.agents.graph.pipeline.schedule_schemas import PostSearch, ScheduleOp, SchedulePlan
from tests.factories.adk_sessions import make_session_post

# The qa state: board of 3, post 2 archived (now [3]), the new post 2 scheduled Friday ([1]).
_LISTING = [
    {"post_id": "d-live2", "kind": "scheduled", "at": "2026-11-27T09:00:00+00:00", "preview": "Green tea"},
    {"post_id": "d-other", "kind": "scheduled", "at": "2026-11-28T09:00:00+00:00", "preview": "Other chat"},
    {"post_id": "d-roses", "kind": "archived", "at": None, "preview": "Roses", "was_board_n": 2},
]


def _state(listing=None) -> dict:
    posts = [make_session_post(id="s1", post="Sourdough"), make_session_post(id="s2", post="Green tea",
                                                                            saved_draft_id="d-live2")]
    return {"posts": posts, SCHEDULE_LIST_KEY: list(_LISTING if listing is None else listing)}


def _ops(plan: SchedulePlan) -> list[tuple]:
    return [(o.action, o.list, o.position) for o in plan.operations]


def test_a_needs_post_on_a_restore_with_one_candidate_restores_it():
    for candidates in ({"calendar_candidates": [3]}, {"calendar_candidates": [1]}, {"candidates": [2]},
                       {"calendar_candidates": [1, 3], "candidates": [2]}):
        plan = SchedulePlan(error_code="needs_post", needs_post_action="restore", **candidates)
        settled = settle_restore_target(_state(), plan)
        assert _ops(settled) == [("restore", "calendar", 3)], candidates
        assert settled.error_code == "" and not settled.calendar_candidates


def test_a_restore_aimed_at_the_live_board_post_goes_to_the_post_that_was_it():
    plan = SchedulePlan(operations=[ScheduleOp(action="restore", list="board", position=2)])
    assert _ops(settle_restore_target(_state(), plan)) == [("restore", "calendar", 3)]
    # The planner's right answer stands.
    plan = SchedulePlan(operations=[ScheduleOp(action="restore", list="calendar", position=3)])
    assert settle_restore_target(_state(), plan) == plan
    # Any other action's "post 2" is the live board post.
    plan = SchedulePlan(operations=[ScheduleOp(action="cancel", list="board", position=2)])
    assert settle_restore_target(_state(), plan) == plan


def test_several_posts_that_were_post_n_are_asked_never_picked():
    listing = [*_LISTING, {"post_id": "d-tulips", "kind": "archived", "at": None, "preview": "Tulips", "was_board_n": 2}]
    for plan in (SchedulePlan(error_code="needs_post", needs_post_action="restore", candidates=[2]),
                 SchedulePlan(operations=[ScheduleOp(action="restore", list="board", position=2)])):
        settled = settle_restore_target(_state(listing), plan)
        assert settled.operations == [] and settled.error_code == "needs_post"
        assert settled.calendar_candidates == [3, 4] and settled.candidates == []


def test_a_needs_post_on_any_other_action_stays_asked_even_with_one_candidate():
    # qa round 3: "cancel my scheduled post" with two scheduled planned needs_post with board post 2 alone;
    # running it cancelled a post the planner doubted. A non-restore "which post?" is never settled in code.
    find = PostSearch(keywords=["tea"])
    for plan in (SchedulePlan(error_code="needs_post", needs_post_action="cancel", calendar_candidates=[2]),
                 SchedulePlan(error_code="needs_post", needs_post_action="cancel", candidates=[1]),
                 SchedulePlan(error_code="needs_post", needs_post_action="move", candidates=[2], calendar_candidates=[1]),
                 SchedulePlan(error_code="needs_post", needs_post_action="move", candidates=[2], find=find),
                 SchedulePlan(error_code="needs_post", needs_post_action="publish_now", candidates=[2]),
                 SchedulePlan(error_code="needs_post", needs_post_action="cancel", candidates=[1, 2]),
                 SchedulePlan(error_code="needs_post", candidates=[2])):
        assert settle_restore_target(_state(), plan) == plan


def test_a_restore_the_planner_picked_among_siblings_with_nothing_naming_it_is_asked():
    listing = [*_LISTING, {"post_id": "d-tulips", "kind": "archived", "at": None, "preview": "Tulips", "was_board_n": 2}]
    settled = settle_restore_target(_state(listing), SchedulePlan(operations=[ScheduleOp(action="restore",
                                                                                         list="calendar", position=4)]))
    assert settled.operations == [] and settled.error_code == "needs_post" and settled.calendar_candidates == [3, 4]
    # Words or an id singling one out: it runs.
    for named in ({"post_id": "d-tulips"}, {"pick_quote": "the tulips one"}, {"at_quote": "yesterday"},
                  {"accounts_quote": "@anna"}, {"ref_date": "2026-11-23"}):
        plan = SchedulePlan(operations=[ScheduleOp(action="restore", list="calendar", position=4, **named)])
        assert settle_restore_target(_state(listing), plan) == plan, named
    # One line that was post 2: it runs.
    plan = SchedulePlan(operations=[ScheduleOp(action="restore", list="calendar", position=3)])
    assert settle_restore_target(_state(), plan) == plan


def test_the_restore_reply_names_the_post_by_the_number_asked():
    from app.agents.graph.schedule_refusals import archive_line

    line = archive_line({}, {"op": "restore", "code": "restored", "board_n": 2,
                             "params": {"preview": "Roses", "was_board_n": 3}})
    assert line.startswith("Post 3 (now post 2) is back")
    line = archive_line({}, {"op": "restore", "code": "restored", "board_n": 2,
                             "params": {"preview": "Roses", "was_board_n": 2}})
    assert line.startswith("Post 2 is back")


def test_the_planner_schema_reads_the_action_of_a_needs_post():
    assert SchedulePlan.model_validate({"error_code": "needs_post", "needs_post_action": "Restore"}).needs_post_action == "restore"
    assert SchedulePlan.model_validate({"needs_post_action": "explode"}).needs_post_action == ""
