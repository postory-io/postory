"""Which list a manage turn points into, from structured facts only.

After the history listing ("1. … 2. … 3. …") the user answers with an ordinal:
"delete the second", "…". The manage planner extracts the position
and the list it points into (``ManageOperation.position`` / ``list``); code
resolves the position against the listing order and answers out-of-range itself.
Code keeps one fact the planner cannot see in a truncated tail: the manage
finalize marks a reply that was about the archive (the listing, or the "which
one?" answer), the domain entry shifts it to the next turn, and the router and
the planner read it. No word in the message decides anything here.
"""

from __future__ import annotations

from typing import Any

# Set by manage finalize on the turn whose reply listed the archive or asked
# which archived post; domain_entry_node moves it to PREV_ARCHIVE_REPLY_KEY at
# the start of the next turn and clears it.
ARCHIVE_REPLY_KEY = "_reply_about_archive"
PREV_ARCHIVE_REPLY_KEY = "_prev_reply_about_archive"


def resolve_position(position: int, length: int) -> int | None:
    """0-based index of ``position`` (1-based, -1 = the last) in a list of ``length``."""
    if position == -1:
        return length - 1 if length else None
    return position - 1 if 1 <= position <= length else None


def follows_archive_reply(state: Any) -> bool:
    """The previous assistant reply was the archive listing or its "which one?"."""
    return bool(state.get(PREV_ARCHIVE_REPLY_KEY))


def was_board_numbers(state: Any) -> set[int]:
    """The board numbers this chat's archived cards had when archived (``restore_index`` + 1,
    ``post_restore_order.remember_restore_position``); an edit's history snapshot is no card."""
    out: set[int] = set()
    for card in state.get("archived_posts") or []:
        index = card.get("restore_index") if isinstance(card, dict) else None
        if isinstance(index, int) and index >= 0 and not card.get("original_post_id"):
            out.add(index + 1)
    return out


def restore_of_was_board_post(state: Any, plan: Any) -> int | None:
    """The board number a manage plan restores a card by: "restore post 2" the router sent here,
    with a card of this chat's archive that was board post 2 — 2; a restore the planner found no post for
    (post_not_found / out_of_range: a post was named) while such a card exists — 0; else None. MANAGE's undo
    brings back the latest archive and its board list knows only the live post 2, so SCHEDULE's restore (its
    "(was board post N)" lines, a picker for siblings) takes both. From the plan's fields alone:
    a ``restore_last`` whose position is such a number — not an earlier version of a live post, not an
    ordinal into the archive listing the last reply showed. A bare undo carries neither and stays MANAGE's."""
    was = was_board_numbers(state)
    if not was:
        return None
    if not plan.operations:
        named = plan.error_action == "restore_last" and plan.error_code in ("post_not_found", "out_of_range")
        return 0 if named else None
    return next((op.position for op in plan.operations
                 if op.action == "restore_last" and op.position in was and not op.earlier_version
                 and not (op.list == "archived" and follows_archive_reply(state))), None)
