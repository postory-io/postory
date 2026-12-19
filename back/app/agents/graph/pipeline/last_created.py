"""What the last create turn made: a structured fact the next turn may continue.

"Write an X post about our candle" → one post → "it smells of lavender, 200 g,
hand-poured" made the default three NEW posts: the details read as a fresh
request with no count. A create turn that writes posts now leaves its request,
the ids it made and its per-language count in PENDING; the next turn's entry
node moves it to LAST and clears PENDING, so only the turn right after it sees
it. The planner reads the request and those posts and decides (``adds_details``)
whether the User message only adds details to them; code then rewrites the same
posts — their count, not the default — and archives the earlier versions. No
code reads the words: ids, a count and the planner's flag.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from app.agents.shared.turn_quotes import (
    ASKED_REQUEST_KEY,
    quote_numbers,
    time_words_this_turn,
    words_in_order_this_turn,
)
from app.agents.tools.handoff import HANDOFF_BRIEF_KEY
from app.agents.tools.post_core import archive_posts_core

logger = logging.getLogger(__name__)

PENDING_CREATED_KEY = "_created_this_turn"
LAST_CREATED_KEY = "_last_turn_created"
#: The board posts a turn edited or acted on in the calendar (scheduled, queued,
#: moved, cancelled): "move it to Friday" right after reads them, as the posts a
#: create turn wrote are read (``last_acted_ids``).
PENDING_ACTED_KEY = "_acted_this_turn"
LAST_ACTED_KEY = "_last_turn_acted"
#: What this turn's edit ops did, for the reply's line (``turn_headline``); per turn.
TURN_DONE_KEY = "_turn_done"
#: The board posts whose edit this turn lost to a save made elsewhere meanwhile: the card took the
#: save, the edit went to its Post history (``edit_drafts``). The reply's line never
#: says such a post was updated (``turn_headline.edit_headline``); per turn.
TURN_LOST_KEY = "_turn_edit_lost"


def remember_created(state: Any, post_ids: list[str], count: int, options: bool = False) -> None:
    """This turn wrote ``post_ids`` (``count`` per language): the next turn may continue it.
    ``options``: they are takes on one request to choose from (the reply says so)."""
    ids = [str(pid) for pid in post_ids if pid]
    if not ids:
        return
    request = "\n".join(
        text for text in (
            state.get(ASKED_REQUEST_KEY) or "",
            state.get(HANDOFF_BRIEF_KEY) or "",
            state.get("_turn_message") or "",
        ) if text
    )
    state[PENDING_CREATED_KEY] = {"request": request, "post_ids": ids, "count": max(1, int(count)),
                                  "options": bool(options) and len(ids) > 1}


def start_turn_created(state: Any) -> None:
    """At a turn's entry: the last turn's posts become this turn's fact, once."""
    state[LAST_CREATED_KEY] = state.get(PENDING_CREATED_KEY) or None
    state[PENDING_CREATED_KEY] = None
    state[LAST_ACTED_KEY] = state.get(PENDING_ACTED_KEY) or None
    state[PENDING_ACTED_KEY] = None
    state[TURN_DONE_KEY] = None
    state[TURN_LOST_KEY] = None


def remember_acted(state: Any, post_ids: list) -> None:
    """This turn edited or placed these board posts: the next turn's "it" (ids only)."""
    ids = list(dict.fromkeys(str(pid) for pid in post_ids if pid))
    if ids:
        state[PENDING_ACTED_KEY] = ids


def last_acted_ids(state: Any) -> list[str]:
    """The board posts the last turn acted on (edited, scheduled, moved…), else the
    ones it wrote; only those still on the board, in board order. ``[]`` when the
    last turn touched no post. A structured fact (ids), never the reply's words."""
    acted = state.get(LAST_ACTED_KEY)
    ids = [str(i) for i in acted] if isinstance(acted, list) else []
    if not ids:
        created = state.get(LAST_CREATED_KEY)
        ids = [str(i) for i in (created.get("post_ids") or [])] if isinstance(created, dict) else []
    wanted = set(ids)
    return [str(p.get("id")) for p in state.get("posts") or [] if str(p.get("id")) in wanted]


def last_created(state: Any) -> Optional[dict]:
    """The last turn's fact with the posts it made that are still on the board, else None.

    Returns ``{"request", "posts", "count"}``: ``posts`` in the order they were written.
    """
    fact = state.get(LAST_CREATED_KEY)
    if not isinstance(fact, dict):
        return None
    board = {str(p.get("id")): p for p in state.get("posts", []) if p.get("id")}
    posts = [board[pid] for pid in fact.get("post_ids") or [] if pid in board]
    if not posts:
        return None
    return {
        "request": str(fact.get("request") or ""),
        "posts": posts,
        "count": max(1, int(fact.get("count") or 1)),
    }


def last_created_block(state: Any) -> str:
    """The planner's "Last turn's posts" section, or '' when the last turn wrote none."""
    fact = last_created(state)
    if not fact:
        return ""
    ids = ", ".join(str(p.get("id")) for p in fact["posts"])
    return (
        "Last turn's posts (the turn right before this one wrote them from this request "
        f"of the user):\n{fact['request']}\n"
        f"Posts it wrote ({len(fact['posts'])}, shown in the posts list above): {ids}\n\n"
    )


def details_rewrite(state: Any, plan: Any, button_recreate: bool = False) -> Optional[dict]:
    """The last turn's posts this turn rewrites with the details it adds, else None.

    The planner reads the message against those posts (``adds_details``); code
    checks only structured facts: the last turn wrote posts that are still on the
    board, and this plan neither archives nor removes anything of its own.
    """
    if not plan.adds_details or button_recreate or plan.archive_first != "none":
        return None
    if plan.count_explicit and plan.count == 0:
        return None
    return last_created(state)


def rewrite_count(state: Any, plan: Any, rewrite: dict) -> None:
    """A rewrite keeps the last turn's count unless this message itself names one.

    The count is the fact (how many the last turn wrote per language), never the
    default: one post asked for, one post rewritten. A count the planner quoted
    from the earlier request is that request's, so the fact stands.
    """
    numbers = quote_numbers(plan.count_quote)
    if (
        plan.count_explicit and plan.count > 0
        and (words_in_order_this_turn(state, plan.count_quote)
             or time_words_this_turn(state, plan.count_quote))  # another form of a word too
        and (not numbers or int(plan.count) in numbers)
    ):
        return
    plan.count, plan.count_explicit = rewrite["count"], True


def archive_rewritten(state: Any, post_ids: list[str]) -> int:
    """Archive the earlier versions a rewrite replaces, as one restorable batch.

    A selected one hands its selection to the new post, as a Recreate does.
    """
    if not post_ids:
        return 0
    selected = state.get("selected_post_id") in post_ids
    archived = int(archive_posts_core(state, post_ids).get("archived_count") or 0)
    if selected and archived:
        state["_selection_replace_pending"] = True
    logger.info(f"[GRAPH:dispatch] details rewrite: archived {archived} earlier version(s)")
    return archived
