"""A restore of "post N" is the archived card that WAS board post N, never a live post.

The planner sees the live "= board post N" line and the archived "(was board post N)" line side by side and,
now and then, planned a restore on the live post or asked "which post?" with one candidate — a dead end
("I couldn't identify a single post"). Code settles it from the plan's fields and the turn's listing alone,
never words: a live board post is never restorable, so a restore naming board post N, or a
"which post?" on a restore whose candidates are live posts, maps to the archived lines that were board post N
(``was_board_n``, ``schedule_targets.mark_archived_board_numbers``). One such post: the restore runs on it.
Several: "which one?" lists them — and so does a restore the planner aimed at one of several such siblings
with nothing in its fields singling that one out. Any other "which post?" stays asked: the planner doubted it.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

#: The board number a MANAGE turn handed on with "restore post N" (``archived_refs.restore_of_was_board_post``):
#: this turn's alone (``routing`` clears it each turn). A plan that names no post and asks nothing restores it.
RESTORE_BOARD_N_KEY = "_restore_board_n"


def _listing(state: Any) -> list[dict]:
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY

    return list(state.get(SCHEDULE_LIST_KEY) or [])


def _was(listing: list[dict], board_n: int) -> list[int]:
    """The CALENDAR [n] of each archived post that was board post ``board_n``, one per post."""
    out, seen = [], set()
    for n, item in enumerate(listing, 1):
        if item.get("kind") == "archived" and item.get("was_board_n") == board_n and item.get("post_id") not in seen:
            seen.add(item.get("post_id"))
            out.append(n)
    return out


def _siblings(listing: list[dict], op: Any) -> list[int]:
    """A restore on an archived CALENDAR line that was board post N: every line that was post N."""
    if op.action != "restore" or op.list != "calendar" or not op.position or not 1 <= op.position <= len(listing):
        return []
    board_n = listing[op.position - 1].get("was_board_n")
    return _was(listing, board_n) if listing[op.position - 1].get("kind") == "archived" and board_n else []


def _distinct(listing: list[dict], numbers: list[int]) -> list[int]:
    """``numbers`` (CALENDAR [n]) in range, one per post."""
    out, seen = [], set()
    for n in numbers:
        if 1 <= n <= len(listing) and listing[n - 1].get("post_id") not in seen:
            seen.add(listing[n - 1].get("post_id"))
            out.append(n)
    return out


def _restorable(state: Any, listing: list[dict], plan: Any) -> list[int]:
    """The archived lines a restore's "which post?" means: its archived calendar candidates, and for each
    live one it named — a board number, or a calendar line that is a board post — the lines that were it."""
    from app.agents.graph.pipeline.schedule_targets import board_refs

    refs, numbers = board_refs(state), []
    for n in plan.calendar_candidates:
        if not 1 <= n <= len(listing):
            continue
        item = listing[n - 1]
        if item.get("kind") == "archived":
            numbers.append(n)
        elif str(item.get("post_id") or "") in refs:
            numbers += _was(listing, refs[str(item["post_id"])])
    for board_n in plan.candidates:
        numbers += _was(listing, board_n)
    return _distinct(listing, numbers)


def _asked(plan: Any, numbers: list[int]) -> Any:
    """"Which one?" over those CALENDAR lines (``schedule_refusals.calendar_which_line``)."""
    return plan.model_copy(update={"operations": [], "error_code": "needs_post", "error": "", "candidates": [],
                                   "calendar_candidates": numbers})


def settle_restore_target(state: Any, plan: Any) -> Any:
    """``plan`` with every restore aimed at an archived post and no one-candidate restore "which post?" left (module
    docstring); unchanged when none applies."""
    settled = _settle(state, _handed_on(state, plan))
    if settled != plan:
        logger.info("[GRAPH:schedule] target settled %s %s -> %s %s %s",
                    [(o.action, o.list, o.position) for o in plan.operations], plan.error_code,
                    [(o.action, o.list, o.position) for o in settled.operations], settled.error_code,
                    settled.calendar_candidates)
    return settled


def _handed_on(state: Any, plan: Any) -> Any:
    """A plan with no operation, no question and no search on a turn MANAGE handed on as "restore post N": the
    restore of board post N, which :func:`_settle` maps to the card(s) that were it (the planner now and then
    planned nothing: "I couldn't tell what you want to restore post 2 to")."""
    from app.agents.graph.pipeline.schedule_schemas import ScheduleOp

    board_n = state.get(RESTORE_BOARD_N_KEY)
    if not isinstance(board_n, int) or board_n < 1 or plan.operations or plan.error \
            or plan.error_code not in ("", "nothing") or (plan.find is not None and not plan.find.empty()):
        return plan
    return plan.model_copy(update={"operations": [ScheduleOp(action="restore", list="board", position=board_n)],
                                   "error_code": ""})


def _settle(state: Any, plan: Any) -> Any:
    from app.agents.graph.pipeline.schedule_schemas import ScheduleOp

    listing = _listing(state)
    if plan.operations:
        ops = []
        for op in plan.operations:
            if op.action == "restore" and op.list == "board" and op.position and op.position > 0 and not op.post_id:
                was = _was(listing, op.position)
                if len(was) > 1 and len(plan.operations) == 1:
                    return _asked(plan, was)
                if len(was) == 1:  # the live post N is never restorable: the one that was post N
                    op = op.model_copy(update={"list": "calendar", "position": was[0]})
            elif (len(plan.operations) == 1 and len(siblings := _siblings(listing, op)) > 1
                  and not (op.post_id or op.pick_quote or op.accounts_quote or op.at_quote or op.ref_date)):
                return _asked(plan, siblings)  # one of several that were post N, nothing names which: ask
            ops.append(op)
        return plan.model_copy(update={"operations": ops})
    if plan.error_code != "needs_post" or getattr(plan, "needs_post_action", "") != "restore":
        return plan  # any other "which post?" stays asked: the planner doubted it
    numbers = _restorable(state, listing, plan)
    if len(numbers) == 1:
        return plan.model_copy(update={"operations": [ScheduleOp(action="restore", list="calendar", position=numbers[0])],
                                       "error_code": "", "error": "", "candidates": [], "calendar_candidates": []})
    return _asked(plan, numbers) if numbers else plan


__all__ = ["RESTORE_BOARD_N_KEY", "settle_restore_target"]
