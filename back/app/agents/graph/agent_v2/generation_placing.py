"""A ``generate_post`` request's scheduling, the graph's half (``services/generation_schedule``).

A create's place that schedules saves its drafts first (``studio_placement``); they are queued once the create's images
and slides are on them (:func:`schedule_placed`), since a queued post takes no more changes. What came of it is in the
answer (:func:`note_results`).
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime
from typing import Any, Sequence

from app.agents.generation_turn import generation_id, may_schedule, note_facts, warn
from app.agents.graph.pipeline.schedule_undo import QUEUED_CODES
from app.services.generation_schedule import SCHEDULE_NOT_ALLOWED
from app.services.studio_placement import PLACED_AT_KEY, TO_SCHEDULE

#: ``{"generation", "posts": [a to_schedule result]}`` of the running create.
WAITING_KEY = "_generation_to_schedule"


def hold(state: Any, results: Sequence[dict]) -> None:
    """Keep the posts ``results`` leave to schedule after the create's draws."""
    generation, posts = generation_id(state), [r for r in results if r.get("code") == TO_SCHEDULE]
    if generation is None or not posts:
        return
    kept = state.get(WAITING_KEY) or {}
    before = list(kept.get("posts") or []) if kept.get("generation") == generation else []
    state[WAITING_KEY] = {"generation": generation, "posts": [*before, *posts]}


def _schedule(user_id: str, waiting: list[dict], allowed: bool) -> list[dict]:
    from app.database import SessionLocal
    from app.models.user import User
    from app.services.generation_schedule import queue_or_date
    from app.services.studio_actions import _owned_post

    db, out = SessionLocal(), []
    try:
        user = db.get(User, uuid.UUID(str(user_id)))
        for item in waiting:
            post = _owned_post(db, user, item.get("post_id")) if user is not None else None
            if post is not None:
                out += queue_or_date(db, user, post, item.get("connection_ids") or [], datetime.fromisoformat(item["at"]),
                                     allowed=allowed, session_post_id=item.get("session_post_id"))
        return out
    finally:
        db.rollback()
        db.close()


async def schedule_placed(state: Any, summary: Any) -> Any:
    """Queue what the create's place left to schedule; ``summary`` with the reply's lines."""
    kept = state.get(WAITING_KEY)
    if not kept:
        return summary
    state[WAITING_KEY] = None
    if kept.get("generation") != generation_id(state) or not isinstance(summary, dict):
        return summary
    from app.agents.graph.pipeline.create_place import number_placed, placement_lines
    from app.agents.graph.pipeline.schedule_undo import record_scheduled
    from app.agents.graph.schedule_finalize import build_cards, log_cards

    results = await asyncio.to_thread(_schedule, str(state.get("_user_id")), list(kept["posts"]), may_schedule(state))
    number_placed(state, results)
    note_results(state, results)
    pinned: dict[str, str] = {}
    lines = placement_lines(state, results, pinned)
    log_cards(state, build_cards(state, results))
    for result in results:
        record_scheduled(state, result)
    return {**summary, "verbatim": {**(summary.get("verbatim") or {}), **pinned},
            "notes": [*(summary.get("notes") or []), *lines]}


_SCHEDULE_OPS = ("schedule", "schedule_next_slot", "place")


def _refused(result: dict) -> bool:
    """An account's schedule refusal, its reason its own code (no ``params.not_scheduled``)."""
    return (not result.get("ok") and result.get("op") in _SCHEDULE_OPS
            and not (result.get("params") or {}).get("not_scheduled"))


def note_results(state: Any, results: Sequence[dict]) -> None:
    """The answer's facts of what a schedule did: queued, or why not, and the date its draft took. A post refused
    and dated instead (``generation_schedule.queue_or_date``: its refusals, then its ``draft_saved``) is one
    ``not_scheduled`` per reason, its code and the time asked; the dated draft's own adds none."""
    if generation_id(state) is None:
        return
    dated = {str(r.get("post_id")): r["at"] for r in results if r.get("ok") and r.get("code") == "draft_saved"
             and r.get("at") and (r.get("params") or {}).get("not_scheduled")}
    refused = {str(r.get("post_id")) for r in results if _refused(r)}
    for result in results:
        if result.get("ok") and result.get("code") in QUEUED_CODES:
            note_facts(state, scheduled=True)
            continue
        post = str(result.get("post_id"))
        if why := (result.get("params") or {}).get("not_scheduled"):
            if why == SCHEDULE_NOT_ALLOWED or not (result.get("ok") and post in refused and post in dated):
                warn(state, SCHEDULE_NOT_ALLOWED if why == SCHEDULE_NOT_ALLOWED else "not_scheduled", "schedule",
                     field=None if why == SCHEDULE_NOT_ALLOWED else why, words=result.get("at"))
        elif _refused(result):
            warn(state, "not_scheduled", "schedule", field=result.get("code"), words=dated.get(post))
        if result.get("ok") and result.get("code") == "draft_saved" and result.get("at"):
            _dated(state, str(result.get("session_post_id") or ""), result["at"])


def _dated(state: Any, board_id: str, at: str) -> None:
    pending = state.get(f"_pending_post:{board_id}")
    if isinstance(pending, dict):
        state[f"_pending_post:{board_id}"] = {**pending, PLACED_AT_KEY: at}
    posts = list(state.get("posts") or [])
    if any(isinstance(p, dict) and str(p.get("id")) == board_id for p in posts):
        state["posts"] = [{**p, PLACED_AT_KEY: at} if isinstance(p, dict) and str(p.get("id")) == board_id else p
                          for p in posts]


__all__ = ["WAITING_KEY", "hold", "note_results", "schedule_placed"]
