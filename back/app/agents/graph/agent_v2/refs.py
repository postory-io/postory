"""An action's post references resolved when it runs.

* ``"2"`` / ``"id:<board id>"`` — a board post (``validate.resolve_board_ref``).
* ``"$N"`` — the posts action ``N`` of this batch made, read from the executor's ledger after its
  barrier put them on the board.
* ``"cal:<post id>"`` — one of the user's posts anywhere (``find_calendar_posts``). For a change of its
  text, parts or image it is opened onto the board first, as the calendar's own ``open`` op does
  (``schedule_ops._Run.open_onto_board``: the user's own post only, a draft or scheduled one), then named
  by its board id; one already on the board is that board post. A calendar op (schedule, move, publish,
  restore) acts on it in the calendar list instead, unless it is on the board already (an edit of it
  earlier in the batch): then on that board post, so the changed text is what goes out.

A resolved target is always an id: never ``edit_post_ids._resolve``'s selection fallback.
Board refs are pinned to their ids when the batch is accepted (:func:`pin_refs`): a barrier that changes the
board (a combine, a new post placed before) never moves a later action's "3" onto another post.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any, Optional

from app.agents.graph.agent_v2.validate import ref_kind, resolve_board_ref

logger = logging.getLogger(__name__)


@dataclass
class Targets:
    """What an action's refs name: board post ids, calendar post ids (``cal:`` kept in the calendar), and
    a code when one could not be resolved."""

    board: list[str] = field(default_factory=list)
    calendar: list[str] = field(default_factory=list)
    code: str = ""


def _open(user_id: str, state: dict, post_id: str) -> Optional[dict]:
    """The calendar post as a new board post (worker thread), or None when it is not the user's own draft or
    scheduled post."""
    import uuid as uuid_mod

    from app.agents.graph.pipeline.schedule_ops import _Run
    from app.database import SessionLocal
    from app.models.user import User
    from app.services.post_finder import post_items

    db = SessionLocal()
    try:
        user = db.get(User, uuid_mod.UUID(str(user_id)))
        items = post_items(db, user, [post_id]) if user is not None else []
        if not items:
            return None
        return _Run(db, user, state).open_onto_board(items[0])
    finally:
        db.rollback()
        db.close()


def pin_ref(state: Any, ref: Any) -> str:
    """``ref`` as the stable name of what it names now: a board post (``"2"``, ``"id:…"``, or a ``cal:`` post
    already on the board) as ``"id:<board id>"``; ``$N``, a ``cal:`` post off the board and an unknown ref as
    given."""
    text = str(ref or "").strip()
    kind = ref_kind(text)
    if kind == "made":
        return text
    if kind == "cal":
        known = board_post(state, text[4:].strip())
        return f"id:{known}" if known else text
    board_id, code = resolve_board_ref(state, text)
    return f"id:{board_id}" if board_id and not code else text


def pin_refs(state: Any, actions: list[dict]) -> list[dict]:
    """The accepted batch (``exact_copies``' dicts) with every existing board ref pinned (:func:`pin_ref`), in
    ``targets``, ``target`` and ``replaces``: each action then runs on the posts the agent saw, whatever the
    actions before it did to the board's numbers."""
    out = []
    for action in actions:
        pinned = dict(action)
        for key in ("targets", "replaces"):
            if isinstance(pinned.get(key), list):
                pinned[key] = [pin_ref(state, r) for r in pinned[key]]
        if pinned.get("target"):
            pinned["target"] = pin_ref(state, pinned["target"])
        out.append(pinned)
    return out


def board_post(state: Any, post_id: str) -> Optional[str]:
    """The board id of the board post that stands for calendar post ``post_id``, else None."""
    from app.agents.graph.pipeline.schedule_targets import board_refs

    number = board_refs(state).get(str(post_id))
    posts = list(state.get("posts") or [])
    if number and 1 <= int(number) <= len(posts):
        return str(posts[int(number) - 1].get("id"))
    return None


async def open_calendar_post(state: Any, post_id: str) -> Optional[str]:
    """The board id of calendar post ``post_id``: the board post that stands for it, else the post opened
    onto the board at its place (``post_restore_order.insert_restored_post``); None when it is not the
    user's or cannot be opened."""
    from app.services.post_restore_order import insert_restored_post

    known = board_post(state, post_id)
    if known:
        return known
    posts = list(state.get("posts") or [])
    user_id = state.get("_user_id")
    if not user_id:
        return None
    snapshot = state.to_dict() if hasattr(state, "to_dict") else dict(state)
    board = await asyncio.to_thread(_open, str(user_id), snapshot, str(post_id))
    if not board:
        logger.info("[GRAPH:v2] cal:%s is not the user's draft or scheduled post: not opened", post_id)
        return None
    from app.agents.tools.post_undo import OPENED_TO_CHANGE

    # A post the user had before the turn: its undo puts its change back, never offers to archive it (qa D1).
    board[OPENED_TO_CHANGE] = True
    insert_restored_post(posts, board)
    state["posts"] = posts
    logger.info("[GRAPH:v2] cal:%s opened onto the board as %s", post_id, board.get("id"))
    return str(board.get("id"))


async def resolve(state: Any, refs: list, made: dict[int, list[str]], *, on_board: bool) -> Targets:
    """``refs`` resolved; ``on_board``: a ``cal:`` post is opened onto the board (a text, parts or image
    change), else kept as a calendar post id."""
    out = Targets()
    for ref in refs:
        text = str(ref or "").strip()
        kind = ref_kind(text)
        if kind == "made":
            ids = made.get(int(text[1:])) if text[1:].isdigit() else None
            if not ids:
                out.code = out.code or "made_nothing"
                continue
            out.board += [i for i in ids if i not in out.board]
        elif kind == "cal":
            post_id = text[4:].strip()
            if not on_board:
                # Opened onto the board earlier (an edit of it this batch): that board post, its new text.
                number = board_post(state, post_id)
                if number:
                    out.board += [number] if number not in out.board else []
                else:
                    out.calendar.append(post_id)
                continue
            board_id = await open_calendar_post(state, post_id)
            if board_id is None:
                out.code = out.code or "not_found"
            elif board_id not in out.board:
                out.board.append(board_id)
        else:
            board_id, code = resolve_board_ref(state, text)
            if code:
                out.code = out.code or code
            elif board_id not in out.board:
                out.board.append(board_id)
    return out


__all__ = ["Targets", "board_post", "open_calendar_post", "pin_ref", "pin_refs", "resolve"]
