"""Round 2: every op on one post acts only on a post this message's words pick (``pick_check``).

"Cancel my Friday post" → "the 09:00 one" (cancelled), then the same request again: the planner can reuse the last
message's pick ("the 09:00 one", ref_time 09:00) and cancel or delete by it — ``day_choices`` skipped board ops and
ops with a time, and took a pick quote from anywhere in the chat. Now a pick stands only when its words are this
message's or the request it answers; else, with a day named and several posts that day, code asks which over the
whole day; one post → it. The new time of a move may still come from earlier words.

From the plan's fields, the calendar rows and the turn's texts only. Pinned here, no model called.
"""

from __future__ import annotations

import pytest
from freezegun import freeze_time

from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY, SCHEDULE_LIST_KEY, TURN_ACTIONS_KEY
from app.agents.graph.pipeline.schedule_schemas import ScheduleOp, SchedulePlan
from app.agents.graph.pipeline.schedule_which_post import pick_check
from app.agents.shared.turn_quotes import ASKED_REQUEST_KEY, CHAT_USER_MESSAGES_KEY, PENDING_REQUEST_KEY, hour_said


@pytest.fixture(autouse=True)
def _today():
    """The day the calendar list's window counts from (``_listed_day``: an empty-day line within it only)."""
    with freeze_time("2026-11-26 12:00:00"):
        yield


REQUEST = "Cancel my Friday post"
FRIDAY, SATURDAY = "2026-11-27", "2026-11-28"
X = "conn-x"
# Friday: the 09:00 post cancelled last turn (a dated draft now, last acted) and two scheduled ones; one on Saturday.
LISTING = [
    {"kind": "draft", "post_id": "p9", "at": "2026-11-27T09:00:00+00:00", "connection_ids": [X], "preview": "Nine",
     "last_acted": True},
    {"kind": "scheduled", "post_id": "p12", "at": "2026-11-27T12:00:00+00:00", "connection_ids": [X],
     "preview": "Noon"},
    {"kind": "scheduled", "post_id": "p16", "at": "2026-11-27T16:00:00+00:00", "connection_ids": [X],
     "preview": "Four"},
    {"kind": "scheduled", "post_id": "s1", "at": "2026-11-28T10:00:00+00:00", "connection_ids": [X], "preview": "Sat"},
]


def _state(message: str = REQUEST, asked: str = "", chat: tuple = ("Cancel my Friday post", "the 09:00 one")) -> dict:
    """A turn with no calendar edit pending; the 09:00 post on the board (opened by the last pick)."""
    return {"_turn_message": message, ASKED_REQUEST_KEY: asked, CHAT_USER_MESSAGES_KEY: list(chat),
            "posts": [{"id": "b1", "post": "Nine", "saved_draft_id": "p9"}], "selected_post_id": None,
            SCHEDULE_LIST_KEY: [dict(i) for i in LISTING], SCHEDULE_ACCOUNTS_KEY: {X: "x @me"}}


def _plan(action: str, **fields) -> SchedulePlan:
    return SchedulePlan(operations=[ScheduleOp(action=action, **fields)])


def _asked(plan: SchedulePlan, action: str, numbers: list[int]) -> bool:
    return (not plan.operations and plan.error_code == "needs_post" and plan.needs_post_action == action
            and plan.calendar_candidates == numbers)


@pytest.mark.parametrize("action", ["cancel", "delete", "move", "publish_now", "duplicate", "open"])
def test_the_last_messages_pick_never_acts_again(action):
    friday = [2, 3] if action == "cancel" else [1, 2, 3]  # a cancel lists the day's scheduled posts
    for fields in ({"list": "calendar", "position": 2, "named_by": "answer", "pick_quote": "the 09:00 one"},
                   {"list": "board", "position": 1, "named_by": "answer", "pick_quote": "the 09:00 one"},
                   {"list": "calendar", "position": 1, "named_by": "time", "ref_time": "09:00"}):
        assert _asked(pick_check(_state(), _plan(action, ref_date=FRIDAY, **fields)), action, friday), fields


def test_a_pick_in_this_message_or_the_request_it_answers_stands():
    answer = _plan("cancel", list="calendar", position=2, named_by="answer", pick_quote="the 12:00 one",
                   ref_date=FRIDAY, ref_time="12:00")
    assert pick_check(_state("the 12:00 one", asked=REQUEST), answer) == answer  # The pick
    move = _plan("move", list="calendar", position=1, named_by="time", pick_quote="my 09:00 Friday post",
                 ref_date=FRIDAY, ref_time="09:00", at_local="2026-11-28T10:00", at_quote="Saturday 10:00")
    assert pick_check(_state("Move my 09:00 Friday post to Saturday 10:00"), move) == move
    # Its time alone, the planner's quote reworded: the hour said picks it.
    timed = move.model_copy(update={"operations": [move.operations[0].model_copy(update={"pick_quote": "the 9am one"})]})
    assert pick_check(_state("Move my 9am Friday post to Saturday 10:00"), timed) == timed
    # By number, by "it", by its words: the day beside them asks nothing.
    for named_by in ("number", "it", "words", "all"):
        op = _plan("delete", list="board", position=1, named_by=named_by, ref_date=FRIDAY)
        assert pick_check(_state("delete post 1"), op) == op


def test_the_new_times_hour_never_picks_the_post():
    # "to Saturday 9:00" names the new time; the 09:00 pick is the last message's.
    stale = _plan("move", list="calendar", position=1, named_by="answer", ref_date=FRIDAY, ref_time="09:00",
                  at_local="2026-11-28T09:00", at_quote="to Saturday 9:00")
    assert _asked(pick_check(_state("Move my Friday post to Saturday 9:00"), stale), "move", [1, 2, 3])
    assert hour_said({"_turn_message": "Move my 9:00 Friday post to Saturday 9:00"}, "09:00", besides="Saturday 9:00")
    assert not hour_said({"_turn_message": "Move my Friday post to Saturday 9:00"}, "09:00", besides="Saturday 9:00")
    assert not hour_said({"_turn_message": "on Sunday at 9 … Saturday 9"}, "09:00", besides="Sunday at 9 … Saturday 9")


def test_a_day_alone_with_several_posts_asks_board_op_too():
    board = _plan("cancel", list="board", position=1, named_by="time", ref_date=FRIDAY)
    assert _asked(pick_check(_state(), board), "cancel", [2, 3])


def test_one_post_on_the_day_is_it_and_none_there_asks():
    stale = _plan("delete", list="board", position=1, named_by="answer", pick_quote="the 09:00 one",
                  ref_date=SATURDAY)
    one = pick_check(_state("Delete my Saturday post"), stale)
    assert [(o.action, o.list, o.position, o.pick_quote, o.ref_date) for o in one.operations] == [
        ("delete", "calendar", 4, "", "")]
    # Nothing on Sunday: asked among the posts it can be, never the 09:00 post acted on again.
    none = pick_check(_state("Delete my Sunday post"), stale.model_copy(update={"operations": [
        stale.operations[0].model_copy(update={"ref_date": "2026-11-29"})]}))
    assert _asked(none, "delete", [2, 3, 4])


def test_a_stale_pick_with_no_day_names_no_post():
    from app.agents.graph.pipeline.schedule_targets import unnamed_post

    stale = _plan("cancel", list="board", position=1, named_by="answer", pick_quote="the 09:00 one")
    unnamed = pick_check(_state("Cancel the post"), stale)
    assert [(o.list, o.position, o.post_id, o.pick_quote) for o in unnamed.operations] == [("calendar", None, "", "")]
    asked = unnamed_post(_state("Cancel the post"), unnamed)
    assert asked.error_code == "needs_post" and asked.calendar_candidates == [2, 3, 4]


def test_a_cancel_by_a_day_alone_counts_only_the_days_scheduled_posts():
    """Live walk: two Friday posts cancelled to drafts, one still scheduled; the planner's "cancel my Friday post" on
    it listed all three. It is the one post a cancel can act on that day: it stands."""
    from app.agents.graph.pipeline.schedule_targets import day_choices

    state = _state()
    state[SCHEDULE_LIST_KEY][1]["kind"] = "draft"
    op = ScheduleOp(action="cancel", list="calendar", position=3, named_by="time", ref_date=FRIDAY)
    assert pick_check(state, SchedulePlan(operations=[op])).operations == [op]
    assert day_choices(state, [op]) == []
    # Two scheduled that day: asked over those two, never the drafts.
    assert len(day_choices(_state(), [op])) == 2
    # A delete counts every post of the day.
    assert len(day_choices(state, [op.model_copy(update={"action": "delete"})])) == 3


def test_ops_on_no_single_post_are_untouched():
    shown = _plan("show_calendar", ref_date=FRIDAY, pick_quote="the 09:00 one")
    assert pick_check(_state(), shown) == shown
    restore = _plan("restore", list="board", position=1, pick_quote="the 09:00 one")
    assert pick_check(_state(), restore) == restore


@pytest.mark.parametrize("action", ["cancel", "delete"])
async def test_the_apply_node_acts_on_nothing_and_lists_the_day(action):
    """The stale plan through ``schedule_apply_node``: no op runs, the reply lists Friday's posts, and the request is
    kept so the pick next turn completes it."""
    from app.agents.graph.pipeline.schedule import schedule_apply_node
    from tests.support.fakes.graph import FakeCtx

    state = {**_state(), "_user_id": "u1"}
    stale = _plan(action, list="board", position=1, named_by="answer", pick_quote="the 09:00 one", ref_date=FRIDAY,
                  ref_time="09:00")
    summary = (await schedule_apply_node(FakeCtx(state), stale)).output
    assert state[TURN_ACTIONS_KEY] == [] and summary["error_code"] == "needs_post"
    times = ["12:00", "16:00"] if action == "cancel" else ["9:00", "12:00", "16:00"]
    assert len(summary["choices"]) == len(times)
    assert all(t in c for t, c in zip(times, summary["choices"])), summary["choices"]
    assert state[PENDING_REQUEST_KEY] == REQUEST


def test_both_posts_of_a_day_named_together_ask_nothing():
    """"Cancel both my Friday posts": one cancel per post, each named by "both" — no "which one?"."""
    from app.agents.graph.pipeline.schedule_targets import day_choices

    state = _state("Cancel both my Friday posts", chat=())
    ops = [ScheduleOp(action="cancel", list="calendar", position=n, named_by="all", ref_date=FRIDAY) for n in (2, 3)]
    assert pick_check(state, SchedulePlan(operations=ops)).operations == ops
    assert day_choices(state, ops) == []
    # Named by the day alone, the same ops still ask.
    assert day_choices(state, [op.model_copy(update={"named_by": "time"}) for op in ops])


# Round 4: an op named by "it", a number or "all" is never made stale by a leftover ref_time, never switched.
SUNDAY = "2026-11-29"


def _sunday_state(message: str) -> dict:
    """The 09:00 Sunday post just moved to 12:00 (last acted) and another one at 15:00."""
    listing = [{"kind": "scheduled", "post_id": "m1", "at": "2026-11-29T12:00:00+00:00", "connection_ids": [X],
                "preview": "Moved", "last_acted": True},
               {"kind": "scheduled", "post_id": "m2", "at": "2026-11-29T15:00:00+00:00", "connection_ids": [X],
                "preview": "Other"}]
    return {"_turn_message": message, ASKED_REQUEST_KEY: "", CHAT_USER_MESSAGES_KEY: [
        "Move my Sunday 09:00 post to Sunday 12:00"], "posts": [], "selected_post_id": None,
        SCHEDULE_LIST_KEY: listing, SCHEDULE_ACCOUNTS_KEY: {X: "x @me"}}


def test_move_it_with_the_last_moves_time_moves_it():
    """Live: "Actually, move it to Sunday 13:00" — planned ('move', calendar 1, 'it', ref_time 12:00 from the
    move before) — was asked "which one?" over both Sunday posts. It moves the post it names."""
    from app.agents.graph.pipeline.schedule_targets import day_choices, unnamed_post

    state = _sunday_state("Actually, move it to Sunday 13:00")
    plan = _plan("move", list="calendar", position=1, named_by="it", ref_date=SUNDAY, ref_time="12:00",
                 at_local="2026-11-29T13:00", at_quote="Sunday 13:00")
    assert pick_check(state, plan) == plan
    assert day_choices(state, plan.operations) == [] and unnamed_post(state, plan) is None
    # No ref_time, the day beside "it": nothing asked either.
    bare = _plan("move", list="calendar", position=1, named_by="it", ref_date=SUNDAY,
                 at_local="2026-11-29T17:00", at_quote="Sunday 17:00")
    assert pick_check(state, bare) == bare and day_choices(state, bare.operations) == []


@pytest.mark.parametrize("fields", [
    {"list": "calendar", "position": 1, "ref_date": FRIDAY, "ref_time": "09:00"},
    {"list": "calendar", "position": 1, "ref_time": "09:00"},
    {"list": "board", "position": 1, "ref_date": FRIDAY, "ref_time": "09:00"},
])
def test_cancel_it_never_moves_onto_the_days_other_post(fields):
    """The real functions on a made-up plan: "Cancel it" aimed at the post just cancelled (A, 09:00) with its
    old time, one scheduled post B on that day → cancel B. It stays on A (the run then says it is not scheduled)."""
    from app.agents.graph.pipeline.schedule_targets import day_choices, unnamed_post

    state = _state("Cancel it")
    state[SCHEDULE_LIST_KEY][2]["kind"] = "draft"  # only the 12:00 post (B) still scheduled on Friday
    for named_by in ("it", "number"):
        plan = _plan("cancel", named_by=named_by, **fields)
        checked = pick_check(state, plan)
        assert checked == plan, (named_by, fields)
        assert day_choices(state, checked.operations) == [] and unnamed_post(state, checked) is None


def test_it_with_a_stale_quote_is_asked_never_switched():
    """A stale pick_quote beside "it": several posts that day → asked; one other post → left as planned, never it."""
    state = _state("Cancel it")
    plan = _plan("cancel", list="calendar", position=1, named_by="it", pick_quote="the 09:00 one", ref_date=FRIDAY)
    assert _asked(pick_check(state, plan), "cancel", [2, 3])
    state[SCHEDULE_LIST_KEY][2]["kind"] = "draft"
    assert pick_check(state, plan) == plan


def test_the_planners_cancel_list_holds_only_scheduled_posts():
    """"Cancel my Friday post" with only the 16:00 one still scheduled — the planner asked over all three
    Friday posts. Two scheduled → asked over those; one on the day named → cancelled by the day rule (``widened``)."""
    from app.agents.graph.pipeline.schedule_which_post import widened

    asked = SchedulePlan(error_code="needs_post", needs_post_action="cancel", calendar_candidates=[1, 2, 3],
                         ref_date=FRIDAY)
    assert _asked(widened(_state(), asked), "cancel", [2, 3])
    state = _state()
    state[SCHEDULE_LIST_KEY][1]["kind"] = "draft"
    one = widened(state, asked)
    assert [(o.action, o.list, o.position) for o in one.operations] == [("cancel", "calendar", 3)]
    assert one.error_code == "" and one.calendar_candidates == []
    # A delete lists every post of the day.
    delete = asked.model_copy(update={"needs_post_action": "delete"})
    assert widened(state, delete) == delete


# Round 5: qa's made-up plans on r4 — the planner's own "which one?" with one cancellable / retryable post in it ran
# that post: another day's, or one of two that day. Each now asks over the day, or says none is there; none runs.
TUESDAY = "2026-11-24"


def _chain(state: dict, plan: SchedulePlan) -> SchedulePlan:
    """The schedule node's plan checks in its order (``schedule.schedule_apply_node``)."""
    from app.agents.graph.pipeline.schedule_targets import day_choices, unnamed_post
    from app.agents.graph.pipeline.schedule_which_post import edit_asked, widened

    plan = edit_asked(state, pick_check(state, widened(state, plan)))
    if day_choices(state, plan.operations):
        return plan.model_copy(update={"operations": [], "error_code": "needs_post"})
    return unnamed_post(state, plan) or plan


def _friday(*items: dict) -> dict:
    state = _state(REQUEST, chat=(REQUEST,))
    state["posts"] = []
    state[SCHEDULE_LIST_KEY] = [dict(i) for i in items]
    return state


DRAFT_FRI = {"kind": "draft", "post_id": "d1", "at": "2026-11-27T09:00:00+00:00", "connection_ids": [X],
             "preview": "Draft"}
FAILED_TUE = {"kind": "scheduled", "status": "failed", "post_id": "f1", "at": "2026-11-24T10:00:00+00:00",
              "connection_ids": [X], "preview": "Failed"}


def test_a_cancel_asked_never_runs_on_another_days_post():
    """Friday holds only a draft, Saturday a scheduled post; the planner listed both: r4 cancelled Saturday's."""
    state = _friday(DRAFT_FRI, dict(LISTING[3]))
    plan = SchedulePlan(error_code="needs_post", needs_post_action="cancel", calendar_candidates=[1, 2],
                        ref_date=FRIDAY)
    out = _chain(state, plan)
    assert not out.operations and out.error_code == "post_not_found"
    assert out.error == "Nothing is scheduled on Fri Nov 27. The nearest is Sat Nov 28, 10:00."


def test_a_cancel_asked_over_one_of_two_on_the_day_asks_over_both():
    """Two Friday posts scheduled and a draft; the planner listed the draft and the 12:00 one: r4 cancelled it."""
    state = _friday(DRAFT_FRI, dict(LISTING[1]), dict(LISTING[2]))
    plan = SchedulePlan(error_code="needs_post", needs_post_action="cancel", calendar_candidates=[1, 2],
                        ref_date=FRIDAY)
    assert _asked(_chain(state, plan), "cancel", [2, 3])


def test_a_retry_asked_never_publishes_another_days_failed_post():
    """"Retry my Friday post": the failed post is Tuesday's; the planner listed it beside a Friday draft."""
    state = _friday(DRAFT_FRI, FAILED_TUE)
    plan = SchedulePlan(error_code="needs_post", needs_post_action="retry", calendar_candidates=[1, 2],
                        ref_date=FRIDAY)
    out = _chain(state, plan)
    assert not out.operations and out.error_code == "post_not_found"
    assert out.error == "No post failed on Fri Nov 27. The nearest is Tue Nov 24, 10:00."
    # Named on its own day, the one failed post there is it (the day rule).
    on_tue = _chain(state, plan.model_copy(update={"ref_date": TUESDAY}))
    assert [(o.action, o.position) for o in on_tue.operations] == [("retry", 2)]


def test_a_cancel_on_a_day_of_drafts_says_nothing_is_scheduled_there():
    """Live: four Friday drafts, nothing scheduled — asked again over the four drafts. Asked by the planner or
    planned as an op on one of them alike; with nothing scheduled anywhere, no nearest is named."""
    drafts = [dict(DRAFT_FRI, post_id=f"d{h}", at=f"2026-11-27T{h:02d}:00:00+00:00") for h in (9, 12, 15, 18)]
    state = _friday(*drafts)
    asked = SchedulePlan(error_code="needs_post", needs_post_action="cancel", calendar_candidates=[1, 2, 3, 4],
                         ref_date=FRIDAY)
    op = _plan("cancel", list="calendar", position=2, named_by="time", ref_date=FRIDAY)
    for plan in (asked, op):
        out = _chain(state, plan)
        assert not out.operations and out.error_code == "post_not_found", plan
        assert out.error == "Nothing is scheduled on Fri Nov 27.", plan


def test_with_no_day_the_planners_list_is_only_filtered():
    """No day named: the list keeps the posts it can act on; one left is still a question, never run."""
    from app.agents.graph.pipeline.schedule_which_post import widened

    state = _friday(DRAFT_FRI, dict(LISTING[1]))
    plan = SchedulePlan(error_code="needs_post", needs_post_action="cancel", calendar_candidates=[1, 2])
    out = widened(state, plan)
    assert not out.operations and out.calendar_candidates == [2]


def test_a_none_on_the_day_line_is_said_never_asked():
    """r5 walk: code's "Nothing is scheduled on Fri Nov 27." was rewritten "Which Friday post do you mean?" — it goes
    out as written now (r8, ``test_day_none_r7``); a not-found with no line is still "no post was identified"."""
    from app.agents.graph.schedule_reply import schedule_facts

    assert schedule_facts(_state(), [], {"error_code": "post_not_found"})["meaning"] == "no post was identified"
