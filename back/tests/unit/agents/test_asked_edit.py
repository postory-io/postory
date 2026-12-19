"""The change asked before "which one?" is made when the user picks the post.

"Edit my Friday draft: shorten it to one sentence" with two Friday drafts asks which one;
"The 12:00 one" opened the draft and dropped the change. The router carries the change's
words from the asked request (``edit_quote``), code checks they are that request's
(``turn_quotes``) and the edit planner is told the change. Pinned here, no
model called.
"""

from __future__ import annotations

from datetime import date, timedelta

from app.agents.graph.pipeline import edit_first
from app.agents.graph.pipeline.edit_planner_recovery import edit_planner_payload
from app.agents.shared.turn_quotes import ASKED_REQUEST_KEY, PENDING_REQUEST_KEY

ASKED = "Edit my Friday draft: shorten it to one sentence"
CHANGE = "shorten it to one sentence"


def _state(message: str = "The 12:00 one", **extra) -> dict:
    return {"_turn_message": message, "posts": [{"id": "p1", "post": "A long draft. Two sentences."}],
            "selected_post_id": None, ASKED_REQUEST_KEY: ASKED, **extra}


def _calendar_pick(quote: str = CHANGE) -> dict:
    return {"intent": "SCHEDULE", "edit_requested": True, "edit_quote": quote, "edits_calendar_post": True}


def test_a_pick_carries_the_change_its_asked_request_named():
    state = _state()
    assert edit_first.start(state, "SCHEDULE", _calendar_pick()) is None  # SCHEDULE opens it first
    assert state[edit_first.EDIT_AFTER_KEY] == {"selected": None}
    assert edit_first.asked_change(state) == CHANGE
    assert edit_first.skipped_line(state) == ""


def test_the_edit_planner_is_told_the_change_before_the_pick():
    state = _state()
    edit_first.start(state, "SCHEDULE", _calendar_pick())
    payload = edit_planner_payload(state)
    assert f"THE CHANGE TO MAKE — the user's request the last reply asked about: “{CHANGE}”" in payload
    assert payload.index("THE CHANGE TO MAKE") < payload.index("User message:\nThe 12:00 one")


def test_a_change_in_neither_the_pick_nor_the_asked_request_is_refused():
    state = _state()
    assert edit_first.start(state, "SCHEDULE", _calendar_pick("rewrite it as a poem")) is None
    assert state[edit_first.EDIT_AFTER_KEY] is None and edit_first.asked_change(state) == ""
    assert edit_first.skipped_line(state).startswith("I didn't change the text this time")


def test_a_pick_for_a_plain_move_changes_no_text():
    state = _state(**{ASKED_REQUEST_KEY: "move my Friday draft to 10"})
    assert edit_first.start(state, "SCHEDULE", _calendar_pick()) is None
    assert state[edit_first.EDIT_AFTER_KEY] is None and edit_first.edit_planner_line(state) == ""
    assert edit_first.start(state, "SCHEDULE", {"intent": "SCHEDULE"}) is None
    assert edit_first.skipped_line(state) == ""


def test_a_change_in_this_turns_words_needs_no_line():
    state = _state(ASKED, **{ASKED_REQUEST_KEY: ""})
    edit_first.start(state, "SCHEDULE", _calendar_pick())
    assert state[edit_first.EDIT_AFTER_KEY] == {"selected": None}
    assert edit_first.asked_change(state) == "" and edit_first.edit_planner_line(state) == ""


def test_a_board_pick_runs_the_asked_change_before_the_schedule():
    state = _state("post 1", **{ASKED_REQUEST_KEY: "shorten it to one sentence and schedule it for Fri 9"})
    decision = {"intent": "SCHEDULE", "edit_requested": True, "edit_quote": CHANGE}
    assert edit_first.start(state, "SCHEDULE", decision) == "EDIT"
    assert edit_first.then_branch(state) == "SCHEDULE" and edit_first.asked_change(state) == CHANGE


async def test_the_edit_after_the_open_is_never_made_again_by_the_next_pick():
    state = _state(_noop=True)
    edit_first.start(state, "SCHEDULE", _calendar_pick())
    assert await edit_first.after_open(state, [{"op": "open", "code": "opened", "session_post_id": "p1"}], "Opened.")
    edit_first.edit_reply(state, "Updated post 1: one sentence.", True)
    assert state[edit_first.EDITED_FOR_KEY] == ["The 12:00 one", ASKED]
    edit_first.start_turn(state)
    state["_turn_message"] = "the X one"
    assert edit_first.start(state, "SCHEDULE", _calendar_pick()) is None
    assert state[edit_first.EDIT_AFTER_KEY] is None and edit_first.skipped_line(state) == ""


def test_an_edit_that_asks_which_post_keeps_its_request_for_the_pick():
    for first in ("SCHEDULE", None):  # an edit before a schedule, or a plain board edit
        state = _state("shorten it and schedule it for Fri 9", **{edit_first.EDIT_FIRST_KEY: first})
        edit_first.remember_post_question(state)
        assert state[PENDING_REQUEST_KEY] == "shorten it and schedule it for Fri 9"
    state = _state("shorten it", **{edit_first.EDIT_FIRST_KEY: "CREATE"})
    edit_first.remember_post_question(state)  # one before a new post keeps nothing
    assert not state.get(PENDING_REQUEST_KEY)


def _next_turn(state: dict, message: str) -> None:
    """The graph's turn entry: this turn's marks cleared, the asked request rotated."""
    from app.agents.shared.turn_quotes import start_turn_request

    edit_first.start_turn(state)
    start_turn_request(state)
    state["_turn_message"] = message


def test_a_second_which_one_keeps_the_change():
    # "Edit my Friday draft: shorten it" → "which one?" → "the Friday one" → "which one?" → "The 12:00 one".
    state = _state(ASKED, **{ASKED_REQUEST_KEY: ""})
    edit_first.start(state, "SCHEDULE", _calendar_pick())
    edit_first.remember_post_question(state)  # the open asked which one
    _next_turn(state, "the Friday one")
    assert edit_first.start(state, "SCHEDULE", _calendar_pick()) is None
    assert edit_first.asked_change(state) == CHANGE
    from app.agents.shared.turn_quotes import remember_asked_request

    remember_asked_request(state)  # asked again
    assert state[PENDING_REQUEST_KEY] == f"{ASKED}\nthe Friday one"
    _next_turn(state, "The 12:00 one")
    assert edit_first.start(state, "SCHEDULE", _calendar_pick()) is None
    assert state[edit_first.EDIT_AFTER_KEY] == {"selected": None}
    assert edit_first.asked_change(state) == CHANGE and edit_first.skipped_line(state) == ""


def test_a_pick_carrying_no_change_keeps_no_earlier_request():
    state = _state("schedule it", **{ASKED_REQUEST_KEY: "move my Friday draft to 10"})
    edit_first.start(state, "SCHEDULE", {"intent": "SCHEDULE"})
    from app.agents.shared.turn_quotes import remember_asked_request

    remember_asked_request(state)
    assert state[PENDING_REQUEST_KEY] == "schedule it"


async def test_a_change_made_is_known_through_a_chain_of_questions_only():
    state = _state(_noop=True)
    edit_first.start(state, "SCHEDULE", _calendar_pick())
    assert await edit_first.after_open(state, [{"op": "open", "code": "opened", "session_post_id": "p1"}], "Opened.")
    edit_first.edit_reply(state, "Updated post 1: one sentence.", True)
    from app.agents.shared.turn_quotes import remember_asked_request

    remember_asked_request(state)  # then asked which account
    for answer in ("the X one", "@my_x"):  # asked again: still made, never redone nor said undone
        _next_turn(state, answer)
        assert edit_first.start(state, "SCHEDULE", _calendar_pick()) is None
        assert state[edit_first.EDIT_AFTER_KEY] is None and edit_first.skipped_line(state) == ""
        remember_asked_request(state)
    _next_turn(state, "done")
    edit_first.start(state, "SCHEDULE", {"intent": "SCHEDULE"})  # the chain ends: no question
    # Later the same words are a new request: asked which one, the pick makes the change.
    _next_turn(state, ASKED)
    edit_first.start(state, "SCHEDULE", _calendar_pick())
    edit_first.remember_post_question(state)
    _next_turn(state, "the 16:00 one")
    assert edit_first.start(state, "SCHEDULE", _calendar_pick()) is None
    assert state[edit_first.EDIT_AFTER_KEY] == {"selected": None} and edit_first.asked_change(state) == CHANGE


def test_a_plain_board_edit_picked_after_which_one_carries_the_change():
    plain = "add a question at the end of post 7"
    state = _state("post 1", **{ASKED_REQUEST_KEY: plain})
    decision = {"intent": "EDIT", "edit_requested": True, "edit_quote": "add a question at the end"}
    assert edit_first.start(state, "EDIT", decision) is None  # the plain EDIT branch runs
    assert edit_first.then_branch(state) is None
    assert edit_first.asked_change(state) == "add a question at the end"
    assert "THE CHANGE TO MAKE" in edit_planner_payload(state)
    # Words in neither text, or no edit_requested, carry nothing.
    for bad in ({**decision, "edit_quote": "rewrite it as a poem"}, {"intent": "EDIT"}):
        state = _state("post 1", **{ASKED_REQUEST_KEY: plain})
        edit_first.start(state, "EDIT", bad)
        assert edit_first.asked_change(state) == ""
    # A create never carries an asked change.
    state = _state("post 1", **{ASKED_REQUEST_KEY: plain})
    edit_first.start(state, "CREATE", decision)
    assert edit_first.asked_change(state) == ""


def test_a_new_turn_clears_the_asked_change():
    state = _state(**{edit_first.ASKED_EDIT_KEY: CHANGE})
    edit_first.start_turn(state)
    assert edit_first.asked_change(state) == ""


def test_the_open_reply_is_told_the_change_comes_next():
    from app.agents.graph.schedule_reply import schedule_facts

    opened = [{"op": "open", "ok": True, "code": "opened", "session_post_id": "p1", "board_n": 1}]
    state = _state(**{edit_first.EDIT_AFTER_KEY: {"selected": None}})
    said = schedule_facts(state, opened, {})["text_change"]
    # an instruction, never a fact to restate ("the change will be made after this reply")
    assert "after this reply" not in said and said.startswith("say only what")
    assert "text_change" not in schedule_facts(_state(), opened, {})  # a plain open: no edit follows


# --- qa round 2: what the next turn carries follows code's facts about this turn's ending ---


async def test_a_time_answer_after_the_change_was_made_says_nothing_about_the_text():
    # "Make post 1 shorter and schedule it for <yesterday> 15:00": edited, then "that time has passed" —
    # whatever was kept as asked, "tomorrow at 15:00" schedules it with no "I didn't change the text" line.
    request = "Make post 1 shorter and schedule it for November 25 at 15:00"
    state = _state(request, **{ASKED_REQUEST_KEY: "", edit_first.EDIT_FIRST_KEY: "SCHEDULE"})
    await edit_first.hand_on(state, "Updated post 1.", True)
    for kept in (True, False):  # the in_past reply kept the request, or (before) nothing
        turn = dict(state)
        if kept:
            from app.agents.graph.pipeline.schedule import remember_proposal

            remember_proposal(turn, [{"op": "schedule", "code": "in_past", "at": "2026-11-25T14:00:00+00:00"}])
            assert turn[PENDING_REQUEST_KEY].startswith(request)
        _next_turn(turn, "tomorrow at 15:00")
        decision = {"intent": "SCHEDULE", "edit_requested": True, "edit_quote": "Make post 1 shorter"}
        assert edit_first.start(turn, "SCHEDULE", decision) is None
        assert edit_first.then_branch(turn) is None and edit_first.skipped_line(turn) == ""
    # The same words sent as a new message are a new change: made again.
    _next_turn(state, "Make post 1 shorter")
    assert edit_first.start(state, "SCHEDULE", {"intent": "SCHEDULE", "edit_requested": True,
                                                "edit_quote": "Make post 1 shorter"}) == "EDIT"


def _plan(**fields):
    from app.agents.graph.pipeline.schedule_schemas import SchedulePlan

    return SchedulePlan(**fields)


def _listing(*items):
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY

    return {SCHEDULE_LIST_KEY: [dict(i) for i in items]}


# The posts' days, from the next Friday after today (the calendar list's window starts today: a fixed date
# rots once it passes).
_FRI = date.today() + timedelta(days=(4 - date.today().weekday()) % 7 or 7)


def _day(offset: int) -> str:
    return (_FRI + timedelta(days=offset)).isoformat()


def _label(offset: int) -> str:
    day = _FRI + timedelta(days=offset)
    return f"{day:%a %b} {day.day}"


FRIDAY = [{"kind": "draft", "post_id": "d9", "at": f"{_day(0)}T08:00:00+00:00", "preview": "Nine"},
          {"kind": "draft", "post_id": "d16", "at": f"{_day(0)}T15:00:00+00:00", "preview": "Sixteen"},
          {"kind": "draft", "post_id": "blank", "at": f"{_day(0)}T16:00:00+00:00", "blank": True},
          {"kind": "scheduled", "post_id": "s1", "at": f"{_day(1)}T08:00:00+00:00", "status": "failed"}]


def test_an_empty_plan_for_a_calendar_edit_is_codes_which_one():
    from app.agents.graph.pipeline.schedule_which_post import edit_asked, keeps_edit_request

    state = _state(ASKED, **_listing(*FRIDAY), **{edit_first.EDIT_AFTER_KEY: {"selected": None}})
    asked = edit_asked(state, _plan())
    assert asked.error_code == "needs_post" and asked.calendar_candidates == [1, 2]
    assert keeps_edit_request(state)  # whatever the no-op reply says: a model-written one may ask
    # One post it can be: opened. A planner question, a plan, or no calendar edit: left as it is.
    one = edit_asked(_state(ASKED, **_listing(FRIDAY[0]), **{edit_first.EDIT_AFTER_KEY: {"selected": None}}), _plan())
    assert [(o.action, o.list, o.position) for o in one.operations] == [("open", "calendar", 1)]
    assert edit_asked(state, _plan(error_code="other", error="Which Friday?")).error == "Which Friday?"
    assert edit_asked(_state(ASKED, **_listing(*FRIDAY)), _plan()).error_code == ""
    assert not keeps_edit_request(_state(ASKED))


def test_a_calendar_edits_which_one_keeps_to_the_day_named():
    from app.agents.graph.pipeline.schedule_which_post import edit_asked

    after = {edit_first.EDIT_AFTER_KEY: {"selected": None}}
    saturday = {"kind": "scheduled", "post_id": "s2", "at": f"{_day(1)}T10:00:00+00:00", "preview": "Sat"}
    # One upcoming post, on another day than the one named: never opened — none on that day, the nearest named.
    other_day = edit_asked(_state(ASKED, **_listing(FRIDAY[0]), **after), _plan(ref_date=_day(1)))
    assert not other_day.operations and other_day.error_code == "post_not_found"
    assert other_day.error == f"There's no post to edit on {_label(1)}. The nearest is {_label(0)}, 08:00."
    # Several upcoming, one on the day named: that one opened; none on it: said so, never a list of other days'
    # posts.
    state = _state(ASKED, **_listing(*FRIDAY, saturday), **after)
    one = edit_asked(state, _plan(ref_date=_day(1)))
    assert [(o.action, o.position) for o in one.operations] == [("open", 5)]
    none = edit_asked(state, _plan(ref_date=_day(3)))
    assert not none.operations and none.error_code == "post_not_found" and none.calendar_candidates == []
    assert none.error == f"There's no post to edit on {_label(3)}. The nearest is {_label(1)}, 10:00."
    # The planner's own question over that empty day, a dead end or a "which one?" alike: the same plain line.
    for plan in (_plan(ref_date=_day(3), error_code="other", error="Which Monday draft do you mean?"),
                 _plan(ref_date=_day(3), error_code="needs_post", needs_post_action="open",
                       calendar_candidates=[5])):
        assert edit_asked(state, plan).error == none.error
    # The list keeps to the day named.
    assert edit_asked(state, _plan(ref_date=_day(0))).calendar_candidates == [1, 2]
    assert edit_asked(state, _plan()).calendar_candidates == [1, 2, 5]


async def test_an_open_of_several_posts_asks_which_and_keeps_the_change():
    from app.agents.shared.turn_quotes import CARRIES_ASKED_KEY

    state = _state(**{CARRIES_ASKED_KEY: True})
    edit_first.start(state, "SCHEDULE", _calendar_pick())
    opened = [{"op": "open", "code": "opened", "session_post_id": f"p{n}", "board_n": n} for n in (2, 3)]
    edit_first.settle_open(state, opened)
    assert edit_first.skipped_line(state) == "Which one should I make the change in: post 2 or post 3?"
    assert state[PENDING_REQUEST_KEY] == f"{ASKED}\nThe 12:00 one"
    assert not edit_first.opens_for_edit(state, opened)
    assert not await edit_first.after_open(state, opened, "Opened.")
    one = _state()
    edit_first.start(one, "SCHEDULE", _calendar_pick())
    edit_first.settle_open(one, opened[:1])
    assert edit_first.skipped_line(one) == "" and edit_first.opens_for_edit(one, opened[:1])


async def test_the_edit_after_an_open_is_told_the_selected_post_is_the_one_named():
    state = _state(posts=[{"id": "b1", "post": "Other."}, {"id": "p1", "post": "A long draft. Two sentences."}])
    edit_first.start(state, "SCHEDULE", _calendar_pick())
    assert await edit_first.after_open(state, [{"op": "open", "code": "opened", "session_post_id": "p1"}], "Opened.")
    payload = edit_planner_payload(state)
    assert "CODE ALREADY OPENED THE POST THE USER MEANS" in payload and "on post 2" in payload
    assert payload.index("CODE ALREADY OPENED") < payload.index("User message:\nThe 12:00 one")
    edit_first.edit_reply(state, "Updated post 2.", True)
    assert edit_first.opened_line(state) == ""  # the edit is over: the selection is put back


def test_an_edit_before_a_schedule_is_told_code_schedules_after_it():
    state = _state("Make post 1 shorter and schedule it for Fri 9", **{ASKED_REQUEST_KEY: ""})
    decision = {"intent": "SCHEDULE", "edit_requested": True, "edit_quote": "Make post 1 shorter"}
    assert edit_first.start(state, "SCHEDULE", decision) == "EDIT"
    assert "THIS MESSAGE ALSO ASKS TO SCHEDULE OR MOVE THE POST" in edit_planner_payload(state)
    state = _state("fix the typo and save to drafts", **{ASKED_REQUEST_KEY: ""})
    edit_first.start(state, "MANAGE", {"intent": "MANAGE", "edit_requested": True, "edit_quote": "fix the typo"})
    assert "SAVE THE POST TO DRAFTS" in edit_planner_payload(state)
    assert "THIS MESSAGE ALSO ASKS TO" not in edit_planner_payload(_state())  # a plain edit
