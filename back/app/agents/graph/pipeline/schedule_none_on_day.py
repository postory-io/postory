"""A day named that holds no post the op can act on is said plainly, split out of
``schedule_which_post`` (its 500-line cap): "No Bluesky post is scheduled on Fri Nov 27. The nearest Bluesky post is
…" — never a "which one?" over posts that cannot be it, nor one listing nothing. From the plan's fields and the turn's
numbered list only.
"""

from __future__ import annotations

from typing import Any, Optional


#: Code's line when the day named holds no post the op can act on (:func:`none_on_day`): ``(plain, on the accounts
#: named)`` — "Nothing is scheduled" while an X post is said for "my Friday Bluesky post".
_NONE_ON_DAY = {"cancel": ("Nothing is scheduled on {day}.", "No {nets} post is scheduled on {day}."),
                "move": ("Nothing is scheduled on {day}.", "No {nets} post is scheduled on {day}."),
                "retry": ("No post failed on {day}.", "No {nets} post failed on {day}."),
                "open": ("There's no post to edit on {day}.", "There's no {nets} post to edit on {day}.")}


def searches(plan: Any) -> bool:
    """The planner asked a search (``plan.find``): its answer, never code's day line."""
    return plan.find is not None and not plan.find.empty()


def _listed_day(state: Any, action: str, named: Any) -> bool:
    """Whether the local day ``named`` lies in the calendar list's window (``studio_plan``: the next
    ``CONTEXT_DAYS`` days, a retry's failed posts from the last ``FAILED_BACK_DAYS`` too): a day past it the list
    never looked at."""
    from datetime import datetime, timedelta

    from app.agents.graph.pipeline.schedule_ops import chat_zone
    from app.services.studio_plan import CONTEXT_DAYS, FAILED_BACK_DAYS

    today = datetime.now(chat_zone(state)).date()
    first = today - timedelta(days=FAILED_BACK_DAYS) if action == "retry" else today
    return first <= named < today + timedelta(days=CONTEXT_DAYS)


def none_on_day(state: Any, plan: Any, action: str, day: str, near: list[int], accounts: Any = ()) -> Optional[Any]:
    """``plan`` as code's plain "there is none on that day" (``post_not_found``, its line as ``error``, said as the
    answer) and the nearest post that fits (``near``), when there is one — never a "which one?" over posts that
    cannot be it, nor one listing nothing (a cancel asked over four Friday drafts; "edit my Saturday
    Bluesky draft" with none got "Which Saturday Bluesky draft do you mean?"). The accounts named are named in both
    ("No Bluesky post is scheduled on Fri Nov 27. The nearest Bluesky post is …", r6). None when the plan asks a
    search or the day lies past the list's window (:func:`_listed_day`): the list cannot say it is empty."""
    from datetime import date, datetime, time

    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY, chat_zone
    from app.agents.graph.pipeline.schedule_targets import local_label
    from app.agents.graph.schedule_finalize import _nets  # finalize imports schedule_targets

    def _at(value: Any) -> Optional[datetime]:
        try:
            return datetime.fromisoformat(str(value)).astimezone(zone)
        except (TypeError, ValueError):
            return None

    try:
        named = date.fromisoformat(day)
    except (TypeError, ValueError):
        return plan
    if searches(plan) or not _listed_day(state, action, named):
        return None
    listing, zone = list(state.get(SCHEDULE_LIST_KEY) or []), chat_zone(state)
    nets = _nets(state, list(accounts)) if accounts else ""
    line = _NONE_ON_DAY[action][1 if nets else 0].format(day=f"{named:%a %b} {named.day}", nets=nets)
    noon = datetime.combine(named, time(12), tzinfo=zone)
    dated = [(abs(at - noon), n) for n in near if (at := _at(listing[n - 1].get("at")))]
    if dated:  # the one closest to the day named, by its time
        nearest = f"nearest {nets} post" if nets else "nearest"
        line += f" The {nearest} is {local_label(listing[min(dated)[1] - 1]['at'], zone)}."
    return plan.model_copy(update={"operations": [], "error_code": "post_not_found", "error": line, "candidates": [],
                                   "calendar_candidates": []})


__all__ = ["none_on_day", "searches"]
