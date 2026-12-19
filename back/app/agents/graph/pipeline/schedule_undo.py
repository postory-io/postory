"""The turn's schedule undo record: the deliveries a turn queued for its board posts, to undo.

A schedule changes no post text and no setup field, so neither History (``post_undo.turn_change``) nor
``setup_undo`` saw it: "shorten post 1 and schedule it tomorrow at 10:00", then "undo", put the old text back
and left both deliveries queued. Every ok schedule or queue of a board post this turn — a
schedule op (``schedule_ops._Run.add``) or a new post's placement (``create_place``) — records its rows::

    state["_turn_scheduled"] = [{"post_id": <board post id>, "scheduled_post_ids": [<delivery id>, ...]}]

The runner folds it into ``_last_change`` as its ``scheduled`` half (``post_undo.change_delta``) and clears
it; ``manage_undo`` cancels each row still queued (:func:`cancel_scheduled`), the post a draft again, and
records the cancels on the setup undo record, so a second "undo" queues them again (``setup_restore``).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Mapping, Optional

logger = logging.getLogger(__name__)

TURN_SCHEDULED_KEY = "_turn_scheduled"
#: The codes of a schedule result that queued deliveries (``studio_actions.schedule``, ``schedule_queue``).
QUEUED_CODES = ("scheduled", "queued")


def record_scheduled(state: Any, result: Mapping[str, Any]) -> None:
    """Record the rows an ok schedule result of a board post queued (a calendar post's: no board, no undo)."""
    if not isinstance(result, Mapping) or not result.get("ok") or result.get("code") not in QUEUED_CODES:
        return
    post_id, ids = result.get("session_post_id"), [str(i) for i in result.get("scheduled_post_ids") or [] if i]
    if not post_id or not ids:
        return
    rows = [dict(r) for r in state.get(TURN_SCHEDULED_KEY) or [] if isinstance(r, Mapping)]
    entry = next((r for r in rows if str(r.get("post_id")) == str(post_id)), None)
    if entry is None:
        rows.append({"post_id": str(post_id), "scheduled_post_ids": ids})
    else:
        entry["scheduled_post_ids"] = list(dict.fromkeys([*(entry.get("scheduled_post_ids") or []), *ids]))
    state[TURN_SCHEDULED_KEY] = rows


def turn_half(start_state: Mapping, entries: Any, live: list[str]) -> list[dict]:
    """The record as the undo reads it: entries of live posts, none left from a turn that never folded."""
    stale = [r for r in start_state.get(TURN_SCHEDULED_KEY) or [] if isinstance(r, Mapping)]
    alive = set(live)
    return [{"post_id": str(r["post_id"]), "scheduled_post_ids": [str(i) for i in r.get("scheduled_post_ids") or []]}
            for r in entries or [] if isinstance(r, Mapping) and r not in stale
            and str(r.get("post_id")) in alive and r.get("scheduled_post_ids")]


def _cancel_all(user_id: str, entries: list[dict]) -> list[dict]:
    from app.database import SessionLocal
    from app.models.scheduled_post import ScheduledPost
    from app.models.user import User
    from app.services import studio_actions

    db = SessionLocal()
    try:
        user = db.query(User).filter(User.id == user_id).first()
        if user is None:
            return []
        outcomes = []
        for entry in entries:
            done, kept = [], []
            for row_id in entry.get("scheduled_post_ids") or []:
                row = db.query(ScheduledPost).filter(ScheduledPost.id == row_id,
                                                     ScheduledPost.user_id == user.id).first()
                if row is None or row.status == "cancelled":
                    continue  # cancelled since (the calendar, a card): nothing left to take back
                at, mode = row.scheduled_at, row.mode or "auto"
                result = studio_actions.cancel_delivery(db, user, row_id, refuse_publishing=True).as_dict()
                cid = (result.get("connection_ids") or [str(row.social_connection_id)])[0]
                if result.get("ok"):
                    done.append({"connection_id": cid, "scheduled_at": at.isoformat() if at else None,
                                 "mode": mode, "scheduled_post_id": str(row_id)})
                else:  # publishing, or gone out: it stays as it is, said
                    kept.append({"connection_id": str(row.social_connection_id),
                                 "code": result.get("code") or "not_queued"})
            outcomes.append({"post_id": entry["post_id"], "cancelled": done, "kept": kept})
        return outcomes
    finally:
        db.close()


async def cancel_scheduled(state: Any, entries: list[dict]) -> list[dict]:
    """Cancel each recorded delivery still queued (``studio_actions.cancel_delivery``, the post a draft again):
    per post ``{"post_id", "cancelled": [{connection_id, scheduled_at, mode, scheduled_post_id}],
    "kept": [{connection_id, code}]}`` — a row publishing or gone out is kept and said."""
    user_id = state.get("_user_id")
    if not entries or not user_id:
        return []
    outcomes = await asyncio.to_thread(_cancel_all, str(user_id), entries)
    logger.info("[GRAPH:manage] undo schedule: %s",
                [(o["post_id"], len(o["cancelled"]), o["kept"]) for o in outcomes])
    return outcomes


def record_redo(state: Any, outcomes: list[dict]) -> None:
    """The undo's cancels on this turn's setup undo record (``setup_undo``), its setup fields as they are: a
    second "undo" queues them again (``setup_restore``)."""
    from app.agents.graph.pipeline.setup_undo import record_setup_undo

    board = {str(p.get("id")): p for p in state.get("posts") or [] if isinstance(p, Mapping)}
    for outcome in outcomes:
        post: Optional[Mapping] = board.get(str(outcome["post_id"]))
        if post is not None and outcome.get("cancelled"):
            record_setup_undo(state, str(outcome["post_id"]), post, outcome["cancelled"])


__all__ = ["QUEUED_CODES", "TURN_SCHEDULED_KEY", "cancel_scheduled", "record_redo", "record_scheduled", "turn_half"]
