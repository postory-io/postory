"""A day with no hour never schedules at an hour the planner chose.

"schedule post 2 on friday" (an undated board draft, a fresh chat) came back as at_quote "on friday",
at_local Friday 09:00 and went out then. The hour now stands only on a number the user wrote, their
``hour_quote`` (a clock time or a part of the day), or the post's own time — on the schedule ops
(``resolve_time``) and on a create's placement (``studio_placement.resolve``) alike.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from freezegun import freeze_time

from app.agents.graph.pipeline.schedule_hour import hour_named
from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY, resolve_time
from app.agents.graph.pipeline.schedule_schemas import ScheduleOp
from app.agents.shared.turn_quotes import ASKED_REQUEST_KEY, remember_chat_messages
from app.services.studio_placement import resolve


def _day(weekday: int, hour: int, minute: int = 0) -> str:
    """``weekday`` (Mon=0) of one fixed far week at ``hour:minute``, local 'YYYY-MM-DDTHH:MM' (the chat is UTC): its
    day numbers (19 to 23) are no hour used here, and no number is its distance from now — on a Thursday at 22:45 the
    real next Friday 9:00 was "10" hours away, on a Friday the 9th its "9" was the date's."""
    return f"2030-08-{19 + weekday}T{hour:02d}:{minute:02d}"


def _state(message: str, *earlier_newest_first: str, **extra) -> dict:
    state = {"_turn_message": message, "_timezone": "UTC", **extra}
    remember_chat_messages(state, list(earlier_newest_first))
    return state


def _op(at_local: str, at_quote: str, hour_quote: str = "", **extra) -> ScheduleOp:
    return ScheduleOp(action="schedule", position=2, at_local=at_local, at_quote=at_quote, hour_quote=hour_quote,
                      **extra)


def test_a_day_alone_asks_the_time():
    """The QA case: the quote is the user's, the hour is not — "which time?"."""
    state = _state("schedule post 2 on friday")
    assert resolve_time(state, _op(_day(4, 9), "on friday")) is None
    assert resolve_time(state, _op(_day(4, 9), "on friday", hour_quote="on friday")) is not None  # the model's call
    assert resolve_time(state, _op(_day(4, 9), "on friday", hour_quote="at 9")) is None  # never the user's words


def test_a_bare_hour_answering_which_time_composes_with_the_asked_day():
    state = _state("at 9", **{ASKED_REQUEST_KEY: "schedule post 2 on friday"})
    at = resolve_time(state, _op(_day(4, 9), "friday 9", hour_quote="9"))
    assert at == datetime.fromisoformat(_day(4, 9)).replace(tzinfo=timezone.utc)
    assert resolve_time(state, _op(_day(4, 9), "friday 9")) is not None  # its number alone is enough
    assert resolve_time(state, _op(_day(4, 10), "friday 9")) is None


@pytest.mark.parametrize(("message", "quote", "hour", "minute"), [
    ("schedule it friday at 9am", "friday at 9am", 9, 0),
    ("schedule it friday at 9pm", "friday at 9pm", 21, 0),
    ("заплануй на п'ятницю о 9:30", "на п'ятницю о 9:30", 9, 30),
    ("schedule it for Dec 9 at 9", "Dec 9 at 9", 9, 0),
])
def test_an_hour_the_user_wrote_counts(message, quote, hour, minute):
    assert resolve_time(_state(message), _op(_day(4, hour, minute), quote)) is not None


def test_a_number_that_is_not_the_hour_never_counts():
    assert resolve_time(_state("schedule it friday at 9am"), _op(_day(4, 10), "friday at 9am")) is None
    # The date's own day number names no hour: "Dec 9" at 9:00 is asked.
    assert not hour_named(_state("schedule it on Dec 9"), "2030-12-09T09:00", "on Dec 9")
    assert hour_named(_state("schedule it on Dec 9 at 9"), "2030-12-09T09:00", "Dec 9 at 9")
    # An hour_quote's number is the hour: "at 10" never stands for 9:00.
    assert not hour_named(_state("friday at 10"), _day(4, 9), "friday", "at 10")


@pytest.mark.parametrize(("message", "quote", "hour_quote", "hour"), [
    ("schedule it friday morning", "friday morning", "morning", 9),
    ("заплануй в п'ятницю ввечері", "в п'ятницю ввечері", "ввечері", 19),
    ("post it friday night", "friday night", "night", 21),
])
def test_a_part_of_the_day_is_the_planners_hour_with_its_words(message, quote, hour_quote, hour):
    assert resolve_time(_state(message), _op(_day(4, hour), quote, hour_quote)) is not None
    assert resolve_time(_state(message), _op(_day(4, hour), quote)) is None  # no hour words: asked


#: A moment where "in 3 hours" lands on no day 3 (on the 2nd after 21:00 it does, below).
CLEAR_NOW = "2030-08-07 12:00:00"


@freeze_time(CLEAR_NOW)
def test_a_relative_time_counts_by_its_distance_from_now():
    at = (datetime.now(timezone.utc) + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M")
    assert resolve_time(_state("schedule it in 3 hours"), _op(at, "in 3 hours")) is not None
    late = next(t for t in (datetime.now(timezone.utc) + timedelta(hours=h) for h in (5, 6)) if t.hour % 12 != 3)
    late = late.strftime("%Y-%m-%dT%H:%M")
    assert resolve_time(_state("schedule it in 3 hours"), _op(late, "in 3 hours", "in 3 hours")) is None


@freeze_time("2026-12-02 21:30:00")
def test_in_3_hours_landing_on_the_3rd_stands_on_its_hour_quote():
    """"in 3 hours" sent Dec 2 21:30 is Dec 3 00:30, so at_quote's "3" is taken out as the date's day
    number and the distance proves nothing there. Its hour_quote (the planner's field names a distance
    from now) is never stripped and proves it; with none it stays "which time?" — the trade-off: a
    number-only reading cannot tell "in 3 hours" here from "on Dec 3rd" (no words are read)."""
    at, when = "2026-12-03T00:30", datetime(2026, 12, 3, 0, 30, tzinfo=timezone.utc)
    state = _state("schedule post 1 in 3 hours")
    assert resolve_time(state, _op(at, "in 3 hours", "in 3 hours")) == when
    assert resolve_time(state, _op(at, "in 3 hours")) is None
    create = {"_turn_message": "write a post about tea and schedule it in 3 hours", "_timezone": "UTC"}
    assert resolve(create, _fields("in 3 hours", at, hour_quote="in 3 hours"))["at"] == when
    assert resolve(create, _fields("in 3 hours", at))["at"] is None


def test_a_new_day_keeps_the_posts_own_time():
    """"move it to monday" on a post at 10:00 keeps 10:00 — a calendar line's or a board post's rows."""
    state = _state("move it to monday")
    monday = _day(0, 10)
    own = (datetime.fromisoformat(monday) - timedelta(days=3)).replace(tzinfo=timezone.utc).isoformat()
    op = ScheduleOp(action="move", list="calendar", position=1, at_local=monday, at_quote="monday")
    assert resolve_time(state, op, ("calendar", {"at": own})) is not None
    # Another hour the planner wrote for the day alone takes the post's own 10:00, never asked.
    kept = datetime.fromisoformat(monday).replace(tzinfo=timezone.utc)
    assert resolve_time(state, op.model_copy(update={"at_local": _day(0, 9)}), ("calendar", {"at": own})) == kept
    assert resolve_time(state, op) is None
    board = {"id": "p1", "saved_draft_id": "d1"}
    state[SCHEDULE_LIST_KEY] = [{"post_id": "d1", "kind": "scheduled", "at": own}]
    assert resolve_time(state, op, ("board", board)) is not None
    state[SCHEDULE_LIST_KEY] = [{"post_id": "d1", "kind": "draft", "undated": True, "at": None}]
    assert resolve_time(state, op, ("board", board)) is None  # an undated draft has no time to keep


def test_an_earlier_messages_hour_still_counts():
    """"on X" after "schedule post 2 friday at 10" is the user's 10:00."""
    state = _state("on X", "schedule post 2 friday at 10")
    assert resolve_time(state, _op(_day(4, 10), "friday at 10")) is not None
    assert resolve_time(_state("on X", "schedule post 2 on friday"), _op(_day(4, 10), "on friday")) is None


def test_one_time_for_several_days_is_each_days_hour():
    """"Monday, Wednesday and Friday at 10:00" — one op per day, each quoting the shared hour."""
    state = _state("schedule them Monday, Wednesday and Friday at 10:00")
    for weekday, quote in ((0, "Monday at 10:00"), (2, "Wednesday at 10:00"), (4, "Friday at 10:00")):
        assert resolve_time(state, _op(_day(weekday, 10), quote)) is not None


def _fields(message_quote: str, at: str, times=(), hour_quote: str = "") -> dict:
    return {"placement": "schedule_at", "placement_quote": "schedule", "placement_at": at,
            "placement_times": list(times), "placement_at_quote": message_quote, "placement_hour_quote": hour_quote}


def test_a_create_placed_on_a_day_alone_asks_the_time():
    """The create path's same hole: "write a post and schedule it on friday" is "which time?"."""
    state = {"_turn_message": "write a post about tea and schedule it on friday", "_timezone": "UTC"}
    assert resolve(state, _fields("on friday", _day(4, 9)))["at"] is None
    morning = {"_turn_message": "write a post about tea and schedule it friday morning", "_timezone": "UTC"}
    assert resolve(morning, _fields("friday morning", _day(4, 9), hour_quote="morning"))["at"] is not None
    assert resolve(morning, _fields("friday morning", _day(4, 9)))["at"] is None
    nine = {"_turn_message": "write a post about tea and schedule it friday at 9", "_timezone": "UTC"}
    assert resolve(nine, _fields("friday at 9", _day(4, 9)))["at"] is not None


def test_a_create_with_a_time_per_post_needs_each_hour():
    message = "write 3 posts and schedule them Monday, Wednesday and Friday at 10"
    state = {"_turn_message": message, "_timezone": "UTC"}
    days = [_day(0, 10), _day(2, 10), _day(4, 10)]
    placement = resolve(state, _fields("Monday, Wednesday and Friday at 10", days[0], days))
    assert len(placement["times"]) == 3
    guessed = resolve(state, _fields("Monday, Wednesday and Friday at 10", days[0], [*days[:2], _day(4, 9)]))
    assert guessed["at"] is None and "times" not in guessed


FRIDAY_9TH = "2030-08-09"  # a Friday that is the 9th: the hour's "9" is the date's day number too


@pytest.mark.parametrize(("message", "quote", "hour_quote", "hhmm"), [
    ("schedule post 2 friday at 9pm", "friday at 9pm", "9pm", "21:00"),
    ("schedule post 2 friday at 9:00", "friday at 9:00", "", "09:00"),
    ("schedule post 2 friday at 9:30", "friday at 9:30", "", "09:30"),
    ("schedule post 2 friday at 9", "friday at 9", "at 9", "09:00"),
    ("schedule post 2 on Aug 9 at 9", "Aug 9 at 9", "", "09:00"),
    ("schedule post 2 on Aug 9th at 9pm", "Aug 9th at 9pm", "", "21:00"),
])
def test_an_hour_that_is_also_the_dates_day_number_still_counts(message, quote, hour_quote, hhmm):
    """r1: on Friday the 9th, "friday at 9pm" asked "which time?" — it stands on hour_quote "9pm"."""
    assert hour_named(_state(message), f"{FRIDAY_9TH}T{hhmm}", quote, hour_quote)
    assert resolve_time(_state(message), _op(f"{FRIDAY_9TH}T{hhmm}", quote, hour_quote)) is not None


@pytest.mark.parametrize(("message", "quote"), [
    ("schedule post 2 on Aug 9", "on Aug 9"),
    ("schedule post 2 on Aug 9th", "on Aug 9th"),  # "th" passed like "pm" did
    ("заплануй пост 2 на 9-го", "на 9-го"),
    ("schedule post 2 friday at 9", "friday at 9"),  # a bare "at 9" is the hour only by its hour_quote
])
def test_the_dates_day_number_alone_names_no_hour(message, quote):
    """No letters after a number are read: one copy of the day number, minutes aside, is the date."""
    assert not hour_named(_state(message), f"{FRIDAY_9TH}T09:00", quote)
    assert resolve_time(_state(message), _op(f"{FRIDAY_9TH}T09:00", quote)) is None


def test_9pm_on_the_9th_rests_on_its_hour_quote():
    message = "schedule post 2 friday at 9pm"
    assert not hour_named(_state(message), f"{FRIDAY_9TH}T21:00", "friday at 9pm")
    assert hour_named(_state(message), f"{FRIDAY_9TH}T21:00", "friday at 9pm", "9pm")


def test_minutes_are_never_the_hour():
    """"9:10" names 9, never 10:00; "9:15" never 15:00."""
    assert not hour_named(_state("schedule it friday at 9:10"), _day(4, 10), "friday at 9:10")
    assert not hour_named(_state("schedule it friday at 9:15"), _day(4, 15), "friday at 9:15")
    assert hour_named(_state("schedule it friday at 10:10"), _day(4, 10, 10), "friday at 10:10")


def test_a_create_on_the_9th_is_placed_by_the_same_rule():
    state = {"_turn_message": "write a post about tea and schedule it friday at 9pm", "_timezone": "UTC"}
    at = f"{FRIDAY_9TH}T21:00"
    assert resolve(state, _fields("friday at 9pm", at))["at"] is None
    assert resolve(state, _fields("friday at 9pm", at, hour_quote="9pm"))["at"] == datetime(
        2030, 8, 9, 21, tzinfo=timezone.utc)
    nine = {"_turn_message": "write a post about tea and schedule it friday at 9:00", "_timezone": "UTC"}
    assert resolve(nine, _fields("friday at 9:00", f"{FRIDAY_9TH}T09:00"))["at"] is not None
    two = {"_turn_message": "write a post about tea and schedule it on Aug 9 at 9", "_timezone": "UTC"}
    assert resolve(two, _fields("Aug 9 at 9", f"{FRIDAY_9TH}T09:00"))["at"] is not None
    for message, quote in (("schedule it on Aug 9", "on Aug 9"), ("schedule it on Aug 9th", "on Aug 9th")):
        dated = {"_turn_message": f"write a post about tea and {message}", "_timezone": "UTC"}
        assert resolve(dated, _fields(quote, f"{FRIDAY_9TH}T09:00"))["at"] is None


class _Aug9Midnight(datetime):
    """Now frozen at Aug 9 00:00 (the chat is UTC): the planner's 09:00 sits 9 hours out."""

    @classmethod
    def now(cls, tz=None):
        return datetime(2030, 8, 9, 0, 0, tzinfo=timezone.utc).astimezone(tz)


@pytest.fixture
def aug9_midnight(monkeypatch):
    import app.agents.graph.pipeline.schedule_hour as schedule_hour

    monkeypatch.setattr(schedule_hour, "datetime", _Aug9Midnight)


@pytest.mark.parametrize("quote", ["on Aug 9th", "on Aug 9"])
def test_the_dates_day_number_is_no_distance_from_now(aug9_midnight, quote):
    """"on Aug 9th" sent at Aug 9 00:00 never passes the planner's 09:00 as "in 9 hours"."""
    message = f"schedule post 2 {quote}"
    assert not hour_named(_state(message), f"{FRIDAY_9TH}T09:00", quote)
    assert resolve_time(_state(message), _op(f"{FRIDAY_9TH}T09:00", quote)) is None
    create = {"_turn_message": f"write a post about tea and schedule it {quote}", "_timezone": "UTC"}
    assert resolve(create, _fields(quote, f"{FRIDAY_9TH}T09:00"))["at"] is None


def test_in_9_hours_on_the_9th_stands_on_its_hour_quote(aug9_midnight):
    """"in 9 hours" at Aug 9 00:00 is 09:00 by its hour_quote (the day number is stripped only from at_quote)."""
    nine = datetime(2030, 8, 9, 9, tzinfo=timezone.utc)
    state = _state("schedule post 2 in 9 hours")
    assert resolve_time(state, _op(f"{FRIDAY_9TH}T09:00", "in 9 hours", "in 9 hours")) == nine
    assert resolve_time(state, _op(f"{FRIDAY_9TH}T10:00", "in 9 hours", "in 9 hours")) is None
    create = {"_turn_message": "write a post about tea and schedule it in 9 hours", "_timezone": "UTC"}
    assert resolve(create, _fields("in 9 hours", f"{FRIDAY_9TH}T09:00", hour_quote="in 9 hours"))["at"] == nine


@pytest.mark.parametrize(("message", "quote", "hhmm"), [
    ("schedule post 2 in 3 hours", "in 3 hours", "03:00"),
    ("schedule post 2 30 minutes from now", "30 minutes from now", "00:30"),
])
def test_a_distance_that_is_not_the_day_still_counts(aug9_midnight, message, quote, hhmm):
    at = datetime.fromisoformat(f"{FRIDAY_9TH}T{hhmm}").replace(tzinfo=timezone.utc)
    assert resolve_time(_state(message), _op(f"{FRIDAY_9TH}T{hhmm}", quote)) == at
    create = {"_turn_message": f"write a post about tea and schedule it {quote}", "_timezone": "UTC"}
    assert resolve(create, _fields(quote, f"{FRIDAY_9TH}T{hhmm}"))["at"] == at
