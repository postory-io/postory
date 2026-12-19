"""A SCHEDULE turn's search for a post in neither list, split out of schedule.py (its 500-line cap).

The planner fills ``SchedulePlan.find`` instead of an op; :func:`run_search` runs it over all the user's posts
(``services/post_finder``) and appends the candidates to the numbered list as FOUND lines, and the planner picks
by meaning on its second pass. :func:`went_out_results` and :func:`not_found_line` answer what it found.
"""

from __future__ import annotations

import logging
from typing import Any

from app.agents.graph.pipeline.schedule_ops import SCHEDULE_FOUND_KEY, SCHEDULE_LIST_KEY, chat_zone
from app.agents.graph.reply_language import quoted

logger = logging.getLogger(__name__)


#: The answer when a search found nothing at all on the user's accounts.
NOT_FOUND_ANYWHERE = "I couldn't find a post like that on any of your accounts."


def not_found_line(keywords: Any, state: Any = None, search: Any = None) -> str:
    """The search's answer when nothing fits: the words it looked for, when it had any, and the network and day it
    looked on (``search``) — "I couldn't find a post on Bluesky on Fri Nov 27.", never "on any of your accounts" while an
    X post is there that day."""
    words = " ".join(str(w).strip() for w in keywords or [] if str(w).strip())
    nets, days = _where(state, search) if search is not None else ("", "")
    if not (nets or days):
        return f"I couldn't find a post with {quoted(words)} on any of your accounts." if words else NOT_FOUND_ANYWHERE
    return ("I couldn't find a post" + (f" with {quoted(words)}" if words else "") + (f" on {nets}" if nets else "")
            + (f" {days}" if days else "") + ".")


def _where(state: Any, search: Any) -> tuple[str, str]:
    """The networks (``_nets``) and the local days (``on Fri Nov 27``, ``from … to …``) a search looked on."""
    from datetime import date

    from app.agents.graph.schedule_finalize import _nets  # finalize imports the pipeline

    def label(value: str) -> str:
        try:
            d = date.fromisoformat(str(value)[:10])
        except (TypeError, ValueError):
            return ""
        return f"{d:%a %b} {d.day}"

    nets = _nets(state, [str(c) for c in search.connection_ids]) if state is not None and search.connection_ids else ""
    first, last = label(search.date_from), label(search.date_to)
    if first and (not last or last == first):
        days = f"on {first}" if last else f"from {first}"
    elif last:
        days = f"from {first} to {last}" if first else f"by {last}"
    else:
        days = ""
    return nets, days


def went_out_results(state: Any, found: Any, plan: Any) -> list[dict]:
    """A ``went_out`` answer for each post this turn's search matched by its words when every one of them
    already went out and the planner planned nothing (no question of its own, no "which one"), else []."""
    if not isinstance(found, dict) or not found.get("matched") or plan.error_code not in ("", "nothing", "post_not_found"):
        return []
    listing = list(state.get(SCHEDULE_LIST_KEY) or [])
    items = [listing[n - 1] for n in found.get("numbers") or [] if 0 < n <= len(listing)]
    if not items or any(i.get("kind") != "published" for i in items):
        return []
    from app.agents.graph.pipeline.schedule_ops import _result

    posts = list({str(i.get("post_id")): i for i in items}.values())
    return [_result("change", "went_out", post_id=i.get("post_id"), connection_ids=list(i.get("connection_ids") or []),
                    at=i.get("at"), params={"preview": i.get("preview") or ""}) for i in posts]


def run_search(user_id: str, state: Any, search: Any) -> bool:
    """Run the planner's search (worker thread): its candidates join the numbered list as FOUND
    lines, and ``SCHEDULE_FOUND_KEY`` says where; False when it found nothing."""
    import uuid as uuid_mod
    from datetime import datetime, time, timedelta

    from app.database import SessionLocal
    from app.models.user import User
    from app.services.post_finder import find_posts

    zone = chat_zone(state)

    def day(value: str, end: bool = False):
        try:
            d = datetime.fromisoformat(value[:10]).date()
        except (TypeError, ValueError):
            return None
        return datetime.combine(d + timedelta(days=1) if end else d, time(0), tzinfo=zone)

    db = SessionLocal()
    try:
        user = db.get(User, uuid_mod.UUID(str(user_id)))
        if user is None:
            return False
        items, matched = find_posts(db, user, connection_ids=search.connection_ids, statuses=search.statuses,
                                    date_from=day(search.date_from), date_to=day(search.date_to, end=True),
                                    keywords=search.keywords)
        if not items and search.keywords and (search.date_from or search.date_to):
            # Days are the planner's likeliest misread (a move's new time taken for where the post is):
            # its topic on any day, the planner then picks by meaning from the lines' own times.
            items, matched = find_posts(db, user, connection_ids=search.connection_ids, statuses=search.statuses,
                                        keywords=search.keywords)
    finally:
        db.close()
    listing = list(state.get(SCHEDULE_LIST_KEY) or [])
    key = lambda i: (i.get("post_id"), i.get("at"))  # noqa: E731
    found_preview = {key(i): i.get("preview") for i in items}
    # A line already listed shows its post's longer found preview: its first words may not name the topic.
    listing = [{**i, "preview": found_preview.get(key(i)) or i.get("preview")} for i in listing]
    listed = {key(i) for i in listing}
    listing += [{**i, "found": True} for i in items if key(i) not in listed]
    # A found archived post a card of this chat stands for says the board post it was.
    from app.agents.graph.pipeline.schedule_targets import mark_archived_board_numbers

    listing = mark_archived_board_numbers(state, listing)
    wanted = {key(i) for i in items}
    numbers = [n for n, i in enumerate(listing, 1) if key(i) in wanted]
    logger.info("[GRAPH:schedule] search %s found %d matched=%s", search.model_dump(), len(items), matched)
    if not numbers:
        return False
    state[SCHEDULE_LIST_KEY] = listing
    state[SCHEDULE_FOUND_KEY] = {"numbers": numbers, "matched": matched, "keywords": list(search.keywords or [])}
    return True


__all__ = ["NOT_FOUND_ANYWHERE", "not_found_line", "run_search", "went_out_results"]
