"""Is a planner's HOUR the user's?

``time_words_this_turn`` proves a time's quote is the user's words, never that those words name
the hour the planner wrote: "schedule post 2 on friday" came back as at_quote "on friday" and
at_local Friday 09:00, and the post went out at an hour no one named. The hour of ``at_local``
(``placement_at`` on a create) stands only on a structured fact (no word read):

* a number in the time's quote (already proven the user's) that is that hour — on a 12-hour clock
  too ("9pm" for 21:00) — one copy of the date's own day number aside unless it carries minutes
  ("Dec 9", "9th", "…" and "9pm" on the 9th name no hour there; "9:00" does). No letters after a
  number are read (r2: "pm" and "th" are both letters, so any such rule failed one way):
  "friday at 9pm" on the 9th stands on its ``hour_quote`` "9pm", never stripped. Minutes (the run
  after ":") are never an hour;
* a number in it that is the time's distance from now, in hours or minutes ("in 3 hours",
  "30 minutes from now"), within :data:`FROM_NOW_SLACK` minutes — the date's day number aside here
  too ("on Aug 9th" sent at Aug 9 00:00 is no "in 9 hours"; that one stands on its hour_quote);
* the planner's ``hour_quote``: the user's words naming the hour or the part of the day ("9am",
  "morning", "…"), proven theirs as the time's quote is; a number in it must be the hour
  (or its distance from now, as above), never taken for the date — these are the hour's words.
  A part of the day is the prompt's hour (morning 9:00 … night 21:00), read by the model;
* the target post's own time ("move it to monday" keeps its 10:00): a calendar line's or the
  board post's calendar rows, in the chat's zone. A day alone (no ``hour_quote``) on a post with one own time
  is that day at that time whatever hour the planner wrote (:func:`kept_hour`, "monday" came back
  as 00:00 and asked "which time?" again) — only on a new day: on a day the post stands on already ("two hours
  later" with no hour_quote) it would resolve to the post's own instant, so it asks; several own times or
  none: asked.

Else "which time?" naming the post — the answer asks for, never a refusal. An earlier
message's hour counts (``chat_ok``), and a bare hour answering "which time?" composes
with the asked request's day ("friday 9").
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Iterable, Optional


#: How far, in minutes, a planner's "in N hours / minutes" time may sit from now plus N.
FROM_NOW_SLACK = 30


#: Minutes joined to a digit run (":30"): the one shape that keeps the date's day number an hour. A dot
#: is no minutes mark here ("9.08" is a date too); no letters are read ("9pm", "9th").
_MINUTES = re.compile(r":\d{2}")


def _numbers(quote: Any, day: Optional[int] = None) -> list[int]:
    """The digit runs of ``quote``, minutes aside (the run after ":"); with ``day``, one run that is the
    date's own day of the month taken out unless it carries minutes ("Dec 9", "9th", "9pm" — "9:00" stays)."""
    text, found, taken = str(quote or ""), [], day is None
    for run in re.finditer(r"\d+", text):
        if run.start() and text[run.start() - 1] == ":":
            continue
        if not taken and int(run.group()) == day and not _MINUTES.match(text, run.end()):
            taken = True
            continue
        found.append(int(run.group()))
    return found


def _said(state: Any, at: datetime, quote: Any, date_too: bool = True) -> bool:
    """A number of ``quote`` is ``at``'s hour (12-hour clock too) or its distance from now in hours or
    minutes; ``date_too``: one copy of the date's day number with no minutes aside, for both checks."""
    from app.agents.graph.pipeline.schedule_ops import chat_zone

    # One list for both checks: the date's day number is neither the hour nor a distance from now
    # ("on Aug 9th" sent at Aug 9 00:00 is no "in 9 hours"); an hour_quote strips none.
    numbers = _numbers(quote, at.day if date_too else None)
    if {at.hour, at.hour % 12 or 12} & set(numbers):
        return True
    zone = chat_zone(state)
    local = at if at.tzinfo else at.replace(tzinfo=zone)
    gap = (local - datetime.now(zone)).total_seconds() / 60
    return any(abs(gap - n * unit) <= FROM_NOW_SLACK for n in numbers for unit in (1, 60))


def own_slots(state: Any, target: Optional[tuple[str, dict]], accounts: Optional[Iterable[str]] = None) -> set[datetime]:
    """The instants, in the chat's zone, the target post stands at now — a calendar line's, or the board post's
    calendar rows (``SCHEDULE_LIST_KEY``) as BOARD ON THE CALENDAR shows them; an undated draft none. ``accounts``:
    the accounts the op names — the times of its deliveries there alone, when it has any there."""
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY, chat_zone

    if not target:
        return set()
    where, entry = target
    if where == "calendar":
        items = [entry]
    else:
        draft_id = str(entry.get("saved_draft_id") or "")
        items = [i for i in state.get(SCHEDULE_LIST_KEY) or [] if draft_id and str(i.get("post_id")) == draft_id]
    zone, slots = chat_zone(state), set()
    # A line of deliveries at several times holds each one's own (``schedule_ops._acted_line``, ``post_finder``).
    rows = [(d.get("connection_id") or item.get("connection_id"), d.get("at") or item.get("at"))
            for item in items if not item.get("undated") for d in item.get("deliveries") or [item]]
    named = {str(a) for a in accounts or ()}
    rows = [r for r in rows if str(r[0]) in named] or rows
    for _account, value in rows:
        try:
            at = datetime.fromisoformat(str(value or ""))
        except ValueError:
            continue
        slots.add((at if at.tzinfo else at.replace(tzinfo=timezone.utc)).astimezone(zone))
    return slots


def hour_named(state: Any, at_local: Any, at_quote: Any, hour_quote: Any = "", own: Iterable[str] = ()) -> bool:
    """Whether the hour of ``at_local`` (local "YYYY-MM-DDTHH:MM", or with an offset: as said in a zone the user named,
    ``agent_v2/named_zone``) is the user's (module docstring).
    ``at_quote`` is already proven the user's by the caller; ``hour_quote`` is proven here."""
    from app.agents.shared.turn_quotes import time_words_this_turn

    try:
        at = datetime.fromisoformat(str(at_local or ""))
    except ValueError:
        return False
    # The post's own hour, with no words for it, only when it has one: at two hours a day alone names neither.
    if _said(state, at, at_quote) or at.tzinfo is None and set(own) == {f"{at:%H:%M}"}:
        return True
    if not str(hour_quote or "").strip() or not time_words_this_turn(state, hour_quote, asked_ok=True, chat_ok=True):
        return False
    return not _numbers(hour_quote) or _said(state, at, hour_quote, date_too=False)


def kept_hour(at_local: Any, hour_quote: Any, own: Iterable[str], own_days: Iterable[str] = ()) -> Optional[str]:
    """``at_local``'s day at the target post's one own time ("HH:MM") when no hour words were given (a day alone:
    "move it to monday"); None with ``hour_quote`` words, several or no own times, a time in a named zone, or a
    day the post already stands on (``own_days``, local "YYYY-MM-DD": "two hours later" names no new day)."""
    times = set(own)
    if str(hour_quote or "").strip() or len(times) != 1:
        return None
    try:
        at = datetime.fromisoformat(str(at_local or ""))
    except ValueError:
        return None
    if at.tzinfo is not None or f"{at:%Y-%m-%d}" in set(own_days):
        return None
    return f"{at:%Y-%m-%d}T{times.pop()}"


__all__ = ["hour_named", "kept_hour", "own_slots"]
