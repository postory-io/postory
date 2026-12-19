"""A SCHEDULE "which post?" lists board and calendar posts alike; a post named by its kind alone is asked.

/qa4 on the real model: board post 1 of this chat and another chat's post both scheduled, "cancel my
scheduled post" — the planner asked with candidates=[1] + calendar_candidates=[n] and the reply said "Pick one
below." over nothing; on 1 of 4 sends it cancelled board post 1 itself. The plan is the seam: each test hands
the new module the plan a model returns. No model is called.
"""

from __future__ import annotations

from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY
from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
from app.agents.graph.pipeline.schedule_which_post import choices, guessed, widened
from app.agents.graph.schedule_refusals import _nothing_line, asks_user
from app.agents.graph.reply_language import unmark  # code's quote marks


def _state(*, other: bool = True) -> dict:
    """Board post 1 (saved as draft d1) scheduled Sat 09:00; another chat's post d2 scheduled Fri 10:00."""
    listing = [{"kind": "scheduled", "post_id": "d1", "at": "2026-11-28T09:00:00+00:00", "connection_ids": ["c1"],
                "preview": "When the recipe says to shape"}]
    if other:
        listing.insert(0, {"kind": "scheduled", "post_id": "d2", "at": "2026-11-27T10:00:00+00:00",
                           "connection_ids": ["c1"], "preview": "If your green tea tastes bitter"})
    return {"_timezone": "UTC", "posts": [{"id": "p1", "post": "When the recipe says to shape", "saved_draft_id": "d1"},
                                          {"id": "p2", "post": "An unsaved post"}],
            SCHEDULE_LIST_KEY: listing, "_schedule_accounts": {"c1": "bluesky"}}


def _plan(**fields) -> SchedulePlan:
    return SchedulePlan.model_validate(fields)


def _guess(**op) -> SchedulePlan:
    return _plan(operations=[{"action": "cancel", "list": "board", "position": 1, **op}])


def test_board_and_calendar_candidates_are_one_list():
    state = _state()
    plan = _plan(error_code="needs_post", needs_post_action="cancel", candidates=[1], calendar_candidates=[1])
    board, lines = choices(state, plan)
    assert board == [] and len(lines) == 2
    assert lines[0].startswith("Post 1 in this chat: ") and "When the recipe" in lines[0]
    assert "green tea" in lines[1] and "in this chat" not in lines[1]
    summary = {"error_code": "needs_post", "candidates": board, "choices": lines}
    assert asks_user(summary)
    reply = _nothing_line(summary, False)
    assert "Post 1 in this chat" in reply and "green tea" in reply


def test_calendar_line_of_the_board_post_is_one_post():
    state = _state()
    # The planner named the board post twice (board 1 and its calendar line [2]) plus the other post [1].
    board, lines = choices(state, _plan(error_code="needs_post", candidates=[1], calendar_candidates=[2, 1]))
    assert board == [] and len(lines) == 2


def test_board_candidates_alone_keep_post_numbers():
    state = _state()
    assert choices(state, _plan(error_code="needs_post", candidates=[1, 2])) == ([1, 2], [])
    assert choices(state, _plan(error_code="needs_post", candidates=[1], calendar_candidates=[2])) == ([1], [])


def test_unsaved_board_post_is_listed_by_its_text():
    state = _state()
    board, lines = choices(state, _plan(error_code="needs_post", candidates=[2], calendar_candidates=[1]))
    assert board == [] and unmark(lines[0]) == "Post 2 in this chat: “An unsaved post”" and "green tea" in lines[1]


def test_one_candidate_cancel_ask_lists_every_scheduled_post():
    state = _state()
    asked = widened(state, _plan(error_code="needs_post", needs_post_action="cancel", candidates=[1]))
    assert asked.calendar_candidates == [1, 2] and asked.candidates == [] and not asked.operations
    _board, lines = choices(state, asked)
    assert len(lines) == 2 and lines[1].startswith("Post 1 in this chat: ")
    # A restore's ask is restore_target's; one scheduled post leaves the ask as it was.
    restore = _plan(error_code="needs_post", needs_post_action="restore", candidates=[1])
    assert widened(state, restore) is restore
    alone = _plan(error_code="needs_post", needs_post_action="cancel", candidates=[1])
    assert widened(_state(other=False), alone) is alone


def test_kind_alone_with_two_scheduled_is_asked():
    state = _state()
    asked = guessed(state, _guess(named_by="kind"))
    assert asked is not None and not asked.operations and asked.error_code == "needs_post"
    assert asked.needs_post_action == "cancel" and asked.calendar_candidates == [1, 2]


def test_named_post_or_one_scheduled_acts():
    state = _state()
    for named_by in ("number", "it", "words", "answer", ""):
        assert guessed(state, _guess(named_by=named_by)) is None, named_by
    assert guessed(state, _guess(named_by="kind", post_id="d1")) is None
    assert guessed(_state(other=False), _guess(named_by="kind")) is None  # one scheduled post: cancel it now
    two = _plan(operations=[{"action": "cancel", "position": 1, "named_by": "kind"},
                            {"action": "cancel", "list": "calendar", "position": 1, "named_by": "kind"}])
    assert guessed(state, two) is None  # "cancel both"
    assert guessed(state, _plan(operations=[{"action": "publish_now", "position": 1, "named_by": "kind"}])) is None


def test_kind_on_named_account_counts_that_account():
    state = _state()
    state[SCHEDULE_LIST_KEY][0]["connection_ids"] = ["c2"]
    assert guessed(state, _guess(named_by="kind", connection_ids=["c1"])) is None


def test_named_by_normalizes():
    assert _guess(named_by=" Kind ").operations[0].named_by == "kind"
    assert _guess(named_by="bogus").operations[0].named_by == ""
