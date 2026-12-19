"""A calendar-post edit opens only a post this turn's words pick, and asks among the whole day.

- "Edit my Friday draft: add a closing question at the end" → "the 09:00 one" (edited), then the same request
  again: the planner opened board post 1 by the last message's pick ("the 09:00 one", ref_time 09:00) and the
  draft got a second question. A pick whose words are not this message's or the asked request's is none: with
  several posts on the day named, code asks which, listing every one (``pick_check``).
- The planner's own "which one?" listed 2 of 4 Friday drafts: it lists every post on that day.
- "A different Friday draft" with one on the board got a dead-end line: it lists that day's other posts.

From the plan's fields, the calendar rows and the turn's texts only. Pinned here, no model called.
"""

from __future__ import annotations

import pytest
from freezegun import freeze_time

from app.agents.graph.pipeline import edit_first
from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY
from app.agents.graph.pipeline.schedule_schemas import ScheduleOp, SchedulePlan
from app.agents.graph.pipeline.schedule_targets import day_choices
from app.agents.graph.pipeline.schedule_which_post import edit_asked, pick_check as edit_pick
from app.agents.shared.turn_quotes import ASKED_REQUEST_KEY, hour_said
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

@pytest.fixture(autouse=True)
def _today():
    """The day the calendar list's window counts from (``_listed_day``: an empty-day line within it only)."""
    with freeze_time("2026-11-26 12:00:00"):
        yield


REQUEST = "Edit my Friday draft: add a closing question at the end"
FRIDAY = "2026-11-27"
X, BSKY = "conn-x", "conn-bsky"
# Four Friday drafts, two on X and two on Bluesky (UTC chat), and one Saturday post.
LISTING = [
    {"kind": "draft", "post_id": "d9", "at": "2026-11-27T09:00:00+00:00", "connection_ids": [X], "preview": "Nine"},
    {"kind": "draft", "post_id": "d12", "at": "2026-11-27T12:00:00+00:00", "connection_ids": [X], "preview": "Noon"},
    {"kind": "draft", "post_id": "d14", "at": "2026-11-27T14:00:00+00:00", "connection_ids": [BSKY], "preview": "Two"},
    {"kind": "draft", "post_id": "d16", "at": "2026-11-27T16:00:00+00:00", "connection_ids": [BSKY], "preview": "Four"},
    {"kind": "scheduled", "post_id": "s1", "at": "2026-11-28T10:00:00+00:00", "connection_ids": [X], "preview": "Sat"},
]


def _state(message: str = REQUEST, asked: str = "", on_board: bool = True) -> dict:
    """A calendar edit turn (``EDIT_AFTER_KEY``); the 09:00 draft on the board when ``on_board`` (the last pick)."""
    posts = [{"id": "p1", "post": "Nine", "saved_draft_id": "d9"}] if on_board else []
    return {"_turn_message": message, ASKED_REQUEST_KEY: asked, "posts": posts, "selected_post_id": None,
            SCHEDULE_LIST_KEY: [dict(i) for i in LISTING], edit_first.EDIT_AFTER_KEY: {"selected": None}}


def _open(**fields) -> SchedulePlan:
    return SchedulePlan(operations=[ScheduleOp(action="open", **fields)])


def _asked_all_friday(plan: SchedulePlan) -> bool:
    return (not plan.operations and plan.error_code == "needs_post" and plan.needs_post_action == "open"
            and plan.calendar_candidates == [1, 2, 3, 4])


def test_a_repeated_request_never_opens_the_last_messages_pick():
    # The plan qa saw: open board post 1 by "the 09:00 one" — words of the last message, not this one.
    stale = _open(list="board", position=1, named_by="answer", pick_quote="the 09:00 one", ref_date=FRIDAY,
                  ref_time="09:00")
    state = _state()
    asked = edit_pick(state, stale)
    assert _asked_all_friday(asked)
    assert not day_choices(state, asked.operations)  # nothing left for a day pick to undo
    # The same pick as a calendar op, and by its time alone: asked too.
    assert _asked_all_friday(edit_pick(state, _open(list="calendar", position=1, named_by="answer",
                                                    pick_quote="the 09:00 one", ref_date=FRIDAY, ref_time="09:00")))
    assert _asked_all_friday(edit_pick(state, _open(list="calendar", position=1, ref_date=FRIDAY, ref_time="09:00")))


def test_a_pick_in_this_message_or_the_asked_request_stands():
    pick = _open(list="calendar", position=4, named_by="answer", pick_quote="the 16:00 one", ref_date=FRIDAY,
                 ref_time="16:00")
    assert edit_pick(_state("The 16:00 one", asked=REQUEST), pick) == pick  # The pick
    timed = _open(list="calendar", position=4, named_by="time", ref_date=FRIDAY, ref_time="16:00")
    assert edit_pick(_state("Edit my Friday 4pm draft: add a question"), timed) == timed
    assert edit_pick(_state("Edit my Friday 16:00 draft: add a question"), timed) == timed
    last = _open(list="calendar", position=4, named_by="words", pick_quote="the last one", ref_date=FRIDAY)
    assert edit_pick(_state("Edit the last one on Friday: add a question", on_board=False), last) == last


def test_a_day_alone_asks_among_every_post_on_it_even_for_a_board_pick():
    board = _open(list="board", position=1, named_by="time", ref_date=FRIDAY)
    assert _asked_all_friday(edit_pick(_state(), board))
    # On the op's accounts when it names any.
    on_bluesky = edit_pick(_state(), _open(list="board", position=1, named_by="time", ref_date=FRIDAY,
                                           connection_ids=[BSKY]))
    assert on_bluesky.calendar_candidates == [3, 4]
    # One post on that day: it is opened.
    one = edit_pick(_state(), _open(list="board", position=1, named_by="answer", pick_quote="the 09:00 one",
                                    ref_date="2026-11-28"))
    assert [(o.action, o.list, o.position) for o in one.operations] == [("open", "calendar", 5)]


def test_a_stale_pick_with_no_day_asks_among_the_upcoming_posts():
    stale = _open(list="board", position=1, named_by="answer", pick_quote="the 09:00 one")
    emptied = edit_pick(_state(), stale)
    assert not emptied.operations and emptied.error_code == ""
    asked = edit_asked(_state(), emptied)
    assert asked.error_code == "needs_post" and asked.calendar_candidates == [1, 2, 3, 4, 5]


def test_the_planners_which_one_lists_every_post_on_that_day():
    short = SchedulePlan(error_code="needs_post", needs_post_action="open", calendar_candidates=[1, 2])
    assert _asked_all_friday(edit_asked(_state(), short))
    assert _asked_all_friday(edit_asked(_state(), short.model_copy(update={"ref_date": FRIDAY})))
    # Candidates on several days and no day named: the planner's list stands.
    mixed = SchedulePlan(error_code="needs_post", needs_post_action="open", calendar_candidates=[1, 5])
    assert edit_asked(_state(), mixed) == mixed


def test_a_dead_end_on_a_named_day_lists_its_other_posts():
    dead = SchedulePlan(error="That post is already on the board, so there's no calendar post to open.",
                        ref_date=FRIDAY)
    asked = edit_asked(_state("Add a closing question to a different Friday draft"), dead)
    assert asked.error_code == "needs_post" and asked.error == "" and asked.calendar_candidates == [2, 3, 4]
    # No day named: the planner's own question stands.
    question = SchedulePlan(error_code="other", error="Which Friday?")
    assert edit_asked(_state(), question).error == "Which Friday?"
    # A not-found on a day with nothing on it stays the planner's line.
    none = SchedulePlan(error_code="post_not_found", error="Nothing scheduled on Sun Nov 29.", ref_date="2026-11-29")
    assert edit_asked(_state(), none) == none


def test_a_dead_end_is_reasked_for_a_calendar_edit_only():
    state = _state()
    state[edit_first.EDIT_AFTER_KEY] = None
    dead = SchedulePlan(error="That post is already on the board.", ref_date=FRIDAY)
    assert edit_asked(state, dead) == dead
    # A stale pick is no pick for a plain open too (round 2: every op on one post): the whole day is asked.
    stale = _open(list="board", position=1, named_by="answer", pick_quote="the 09:00 one", ref_date=FRIDAY)
    assert _asked_all_friday(edit_pick(state, stale))


def test_an_hour_is_said_as_a_number_on_either_clock():
    assert hour_said({"_turn_message": "the 9:00 one"}, "09:00")
    assert hour_said({"_turn_message": "the 4pm one"}, "16:00")
    assert hour_said({"_turn_message": "the 12 one"}, "00:00")
    assert not hour_said({"_turn_message": REQUEST}, "09:00")
    assert not hour_said({"_turn_message": "the 9:00 one"}, "")
    assert hour_said({"_turn_message": "Yes", ASKED_REQUEST_KEY: "my 9:00 draft"}, "09:00", asked_ok=True)
    assert not hour_said({"_turn_message": "Yes", ASKED_REQUEST_KEY: "my 9:00 draft"}, "09:00")


async def test_the_apply_node_asks_and_keeps_the_request_for_the_pick():
    """The plan qa saw, through ``schedule_apply_node``: no op runs, the reply lists all four Friday drafts and the
    request is kept, so "the 16:00 one" next carries the change."""
    from app.agents.graph.pipeline.schedule import schedule_apply_node
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY, TURN_ACTIONS_KEY
    from app.agents.shared.turn_quotes import PENDING_REQUEST_KEY
    from tests.support.fakes.graph import FakeCtx

    state = {**_state(), SCHEDULE_ACCOUNTS_KEY: {X: "x @me", BSKY: "bluesky @me.bsky.social"}}
    stale = _open(list="board", position=1, named_by="answer", pick_quote="the 09:00 one", ref_date=FRIDAY,
                  ref_time="09:00")
    summary = (await schedule_apply_node(FakeCtx(state), stale)).output
    assert state[TURN_ACTIONS_KEY] == [] and summary["error_code"] == "needs_post"
    assert len(summary["choices"]) == 4 and "16:00" in summary["choices"][3]
    assert state[PENDING_REQUEST_KEY] == REQUEST


# Round 3: the repeated request, sent anew after the pick made the change, got the planner's own line with no day —
# "That Friday post is already open on the board, and the edit was completed." — and nothing was edited.
DONE_LINE = "That Friday post is already open on the board, and the edit was completed."


def test_a_planner_line_with_no_day_lists_the_posts_it_can_be():
    for line in (DONE_LINE, "Which Friday?"):  # its own line stands, over code's list
        asked = edit_asked(_state(), SchedulePlan(error_code="other", error=line))
        assert not asked.operations and asked.error == line and asked.error_code == "other"
        assert asked.calendar_candidates == [1, 2, 3, 4, 5] and asked.needs_post_action == "open"
    # A not-found stays the planner's line; one post it can be: nothing to list.
    none = SchedulePlan(error_code="post_not_found", error="Nothing scheduled on Sunday.")
    assert edit_asked(_state(), none) == none
    one = _state()
    one[SCHEDULE_LIST_KEY] = [dict(LISTING[0])]
    assert edit_asked(one, SchedulePlan(error_code="other", error=DONE_LINE)).calendar_candidates == []
    # With the day set (the prompt's line): that day's posts, code's "which one?" (round 1).
    dated = edit_asked(_state(), SchedulePlan(error_code="other", error=DONE_LINE, ref_date=FRIDAY))
    assert dated.error_code == "needs_post" and dated.error == "" and dated.calendar_candidates == [2, 3, 4]


async def test_the_apply_node_keeps_the_request_and_lists_under_the_planners_line():
    from app.agents.graph.pipeline.schedule import schedule_apply_node
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY, TURN_ACTIONS_KEY
    from app.agents.shared.turn_quotes import PENDING_REQUEST_KEY
    from tests.support.fakes.graph import FakeCtx

    state = {**_state(), SCHEDULE_ACCOUNTS_KEY: {X: "x @me", BSKY: "bluesky @me.bsky.social"}}
    summary = (await schedule_apply_node(FakeCtx(state), SchedulePlan(error_code="other", error=DONE_LINE))).output
    assert state[TURN_ACTIONS_KEY] == [] and summary["error_code"] == "other" and len(summary["choices"]) == 5
    assert state[PENDING_REQUEST_KEY] == REQUEST


class _Model:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    async def complete_result(self, prompt, **kw):
        from types import SimpleNamespace

        self.calls.append({"prompt": prompt, **kw})
        if isinstance(self.reply, BaseException):
            raise self.reply
        return SimpleNamespace(text=self.reply)


async def _finalize(monkeypatch, reply, choices=()) -> tuple[str, _Model]:
    from app.agents.graph import schedule_reply
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY, TURN_ACTIONS_KEY
    from app.agents.graph.reply_language import TURN_LANGUAGE_KEY
    from app.agents.graph.schedule_finalize import schedule_finalize_node
    from tests.support.fakes.graph import FakeCtx

    fake = _Model(reply)
    monkeypatch.setattr(schedule_reply, "get_llm_client", lambda: fake)
    state = {**_state(), "_timezone": "UTC", "_user_id": "u1", TURN_ACTIONS_KEY: [], TURN_LANGUAGE_KEY: "English",
             SCHEDULE_ACCOUNTS_KEY: {X: "x @me", BSKY: "bluesky @me.bsky.social"}}
    summary = {"error_code": "other", "error": DONE_LINE, "choices": list(choices)}
    event = await schedule_finalize_node(FakeCtx(state), summary)
    return event.content.parts[0].text or "", fake


CHOICES = ["Fri Nov 27, 12:00 on X — “Noon”", "Fri Nov 27, 14:00 on Bluesky — “Two”"]


@pytest.mark.usefixtures("fake_redis")
async def test_an_edit_no_op_ran_for_is_said_unmade(monkeypatch):
    # Posts to pick from: code's "nothing changed yet, which one?" and its list — never the planner's line, no model
    # (a model-written one glued the list to its intro, as saw).
    text, fake = await _finalize(monkeypatch, "Done.", CHOICES)
    assert not fake.calls and DONE_LINE not in text
    assert text == ("I haven't changed anything yet. Which one do you mean?\n\n- Fri Nov 27, 12:00 on X — “Noon”\n"
                    "- Fri Nov 27, 14:00 on Bluesky — “Two”\n\nSay its time or how it starts.")
    # None to list: the model rewrites the line, told nothing changed; no usable reply → code's line.
    text, fake = await _finalize(monkeypatch, "I haven't changed anything yet — which Friday draft should I edit?")
    assert "NOTHING CHANGED THIS TURN" in fake.calls[0]["prompt"]
    assert text == "I haven't changed anything yet — which Friday draft should I edit?"
    text, _ = await _finalize(monkeypatch, RuntimeError("down"))
    assert text == "I haven't changed anything yet. Which post should I change? Tell me its day and time, or how it starts."


# Round 4: an account or network named beside the day narrows the whole-day list to it (plan.connection_ids).
BLUESKY_REQUEST = "Edit my Friday Bluesky draft: add the hashtag #calm at the end"


def test_a_named_network_keeps_the_days_list_on_it():
    """Live: the planner asked over [3, 4] — the two Bluesky drafts — and code listed all four Friday drafts."""
    state = _state(BLUESKY_REQUEST, on_board=False)
    asked = SchedulePlan(error_code="needs_post", needs_post_action="open", calendar_candidates=[3, 4],
                         ref_date=FRIDAY, connection_ids=[BSKY], accounts_quote="Bluesky")
    assert edit_asked(state, asked) == asked
    # The planner listed one of them: the other Bluesky draft joins it, never the X ones.
    one = asked.model_copy(update={"calendar_candidates": [4]})
    widened = edit_asked(state, one)
    assert widened.calendar_candidates == [3, 4] and widened.needs_post_action == "open"
    # Its own line with no op on that day (_not_a_dead_end): the Bluesky drafts.
    line = SchedulePlan(error_code="other", error="Which Bluesky draft?", ref_date=FRIDAY, connection_ids=[BSKY],
                        accounts_quote="Bluesky")
    assert edit_asked(state, line).calendar_candidates == [3, 4]
    # Nothing planned, no question: the Bluesky drafts are asked, never an X one opened.
    empty = SchedulePlan(ref_date=FRIDAY, connection_ids=[BSKY], accounts_quote="Bluesky")
    assert edit_asked(state, empty).calendar_candidates == [3, 4]


def test_an_earlier_messages_network_never_narrows_the_list():
    """The account words must be this message's (or the asked request's): an earlier "Bluesky" left on the plan
    lists the whole day."""
    state = _state(REQUEST, on_board=False)
    stale = SchedulePlan(error_code="needs_post", needs_post_action="open", calendar_candidates=[3, 4],
                         ref_date=FRIDAY, connection_ids=[BSKY], accounts_quote="Bluesky")
    assert _asked_all_friday(edit_asked(state, stale))


def test_code_asked_in_place_of_an_op_on_a_network_keeps_the_list_on_it():
    """Live r4: the planner made "open CALENDAR 3, named_by account, the Bluesky account" — pick_check asked over the
    two Bluesky drafts, and edit_asked re-widened that list to all four Friday drafts."""
    state = _state(BLUESKY_REQUEST, on_board=False)
    op = _open(list="calendar", position=3, named_by="account", connection_ids=[BSKY], ref_date=FRIDAY,
               network="bluesky", network_quote="Bluesky")
    asked = edit_asked(state, edit_pick(state, op))
    assert asked.calendar_candidates == [3, 4] and asked.needs_post_action == "open" and not asked.operations
    # No quote on the op: its accounts are still the list's.
    bare = _open(list="calendar", position=3, named_by="account", connection_ids=[BSKY], ref_date=FRIDAY)
    assert edit_asked(state, edit_pick(state, bare)).calendar_candidates == [3, 4]


def test_an_empty_day_on_a_named_network_says_there_is_none():
    """Live: "Edit my Saturday Bluesky draft: …" with none there got "Which Saturday Bluesky draft do you
    mean?" listing nothing. Now code says there is none on that day, and the nearest Bluesky post."""
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY

    state = _state("Edit my Saturday Bluesky draft: add the hashtag #calm at the end", on_board=False)
    state[SCHEDULE_ACCOUNTS_KEY] = {X: "x", BSKY: "bluesky"}
    line = "There's no Bluesky post to edit on Sat Nov 28. The nearest Bluesky post is Fri Nov 27, 16:00."
    for plan in (SchedulePlan(ref_date="2026-11-28", connection_ids=[BSKY], accounts_quote="Bluesky"),
                 SchedulePlan(error_code="other", error="Which Saturday Bluesky draft do you mean?",
                              ref_date="2026-11-28", connection_ids=[BSKY], accounts_quote="Bluesky")):
        out = edit_asked(state, plan)
        assert not out.operations and out.error_code == "post_not_found" and out.error == line
