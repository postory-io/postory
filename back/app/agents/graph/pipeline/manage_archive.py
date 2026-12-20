"""MANAGE's archive of a board post that is saved in the calendar.

"Delete post 2" routed MANAGE only moved the card to the chat's archive: its saved
draft and the delivery queued for it stayed, and the post went out anyway. A board
post whose draft or shadow has a queued delivery is archived in the calendar too
(``studio_actions.archive_post``: every account's delivery cancelled), then on the board;
the reply says which publishes were cancelled. One saved and not queued goes to the Archive
too: its draft stayed on the Calendar under "Moved to your Archive".
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any, Optional

logger = logging.getLogger(__name__)


def _archive_saved(user_id: str, post: dict) -> Optional[dict]:
    """The calendar half (worker thread): None when the card has no saved draft to archive and nothing queued."""
    from app.database import SessionLocal
    from app.models.user import User
    from app.services.studio_archive import archive_card

    db = SessionLocal()
    try:
        user = db.get(User, uuid.UUID(str(user_id)))
        result = archive_card(db, user, post, draft_too=True) if user else None
        return result.as_dict() if result else None
    finally:
        db.close()


def _post(state: Any, post_id: str) -> Optional[dict]:
    return next((p for p in state.get("posts") or [] if str(p.get("id")) == str(post_id)), None)


async def cancel_deliveries(state: Any, post_id: str) -> Optional[dict]:
    """The calendar half of archiving a board post: its saved draft, and its shadow with a publish
    queued (``studio_archive.archive_card``), are archived there, their deliveries cancelled and named on
    the card (``cancelled_delivery_ids`` on ``cancelled_delivery_post_ids``: a restore brings those posts
    back and re-arms them). None when nothing there was archived; ``{"success": False, "error"}`` when refused (mid-publish);
    ``{"success": True, "params"}`` when archived. The board half is the caller's."""
    post = _post(state, post_id)
    user_id = state.get("_user_id")
    if not post or not (post.get("saved_draft_id") or post.get("db_post_id")) or not user_id:
        return None
    try:
        result = await asyncio.to_thread(_archive_saved, str(user_id), post)
    except Exception:  # noqa: BLE001 — said, and the post stays on the board
        logger.exception("[GRAPH:manage] calendar archive failed post=%s", post_id)
        return {"success": False, "error": "I couldn't cancel that post's scheduled publish — try again."}
    if result is None:
        return None
    if not result.get("ok"):
        if result.get("code") == "publishing_now":
            return {"success": False, "code": "publishing_now",
                    "error": "It's publishing right now, so I can't delete it."}
        return {"success": False, "error": "I couldn't cancel that post's scheduled publish — try again."}
    params = result.get("params") or {}
    # Which deliveries this archive cancelled, and on which post, ride on the archived card: a restore re-arms them.
    post["cancelled_delivery_ids"] = [q.get("scheduled_post_id") for q in params.get("cancelled") or []]
    post["cancelled_delivery_post_ids"] = params.get("cancelled_post_ids") or [result.get("post_id")]
    return {"success": True, "params": params}


def cancelled_note(state: Any, params: dict) -> Optional[str]:
    from app.agents.graph.schedule_finalize import _queued_line

    when = _queued_line(state, params or {})
    return f"Its scheduled publish is cancelled too ({when})." if when else None


async def archive_with_deliveries(state: Any, post_id: str) -> Optional[dict]:
    """Archive a saved board post in the calendar and on the board (``archive_post_core``'s
    result, its ``note`` naming what was cancelled); None when it has nothing there."""
    from app.agents.tools.post_core import archive_post_core

    cancelled = await cancel_deliveries(state, post_id)
    if cancelled is None or not cancelled.get("success"):
        return cancelled
    done = archive_post_core(state, post_id)
    note = cancelled_note(state, cancelled["params"])
    if done.get("success") and note:
        done["note"] = note
    return done


def _restore_saved(user_id: str, post: dict) -> dict:
    """``studio_archive.restore_card`` on the card (worker thread): its result; the ids leave the card."""
    from app.database import SessionLocal
    from app.models.user import User
    from app.services.studio_archive import restore_card

    db = SessionLocal()
    try:
        user = db.get(User, uuid.UUID(str(user_id)))
        result = restore_card(db, user, post) if user else None
        return result.as_dict() if result else {}
    finally:
        db.close()


async def restore_saved(state: Any, post_ids: Any) -> list[str]:
    """The calendar half of a restore (MANAGE's undo, tester1: "restore it" said "Restored!"
    while the draft stayed archived, its publish cancelled, the board empty): each card this turn
    brought back (``post_ids``) that ``cancel_deliveries`` archived in the calendar
    (``cancelled_delivery_ids``) has the post they were on a draft again there and the publishes its
    archive cancelled re-armed (``studio_archive.restore_card``); one refused (credits, a limit) or
    passed is dropped, and the note says "schedule it for …" to retry. Only the cards this
    turn brought back are restored. The notes say which."""
    from app.agents.graph.schedule_refusals import restored_rows_line

    user_id, notes = state.get("_user_id"), []
    wanted = {str(i) for i in post_ids or [] if i}
    for post in [p for p in state.get("posts") or []
                 if "cancelled_delivery_ids" in p and str(p.get("id")) in wanted]:
        if not user_id:
            continue
        try:
            result = await asyncio.to_thread(_restore_saved, str(user_id), post)
        except Exception:  # noqa: BLE001 — said; the card is back on the board
            logger.exception("[GRAPH:manage] calendar restore failed post=%s", post.get("id"))
            notes.append("I couldn't put its draft back in your calendar — try again.")
            continue
        params = result.get("params") or {}
        if result.get("code") == "went_out":  # said, never "restored": a post that went out stays in the Archive
            notes.append("That post already went out, so its draft stays in your Archive.")
        elif told := restored_rows_line(state, params, scheduled="It's scheduled again", draft="It's back as a draft"):
            notes.append(told)  # every part: re-armed, passed and refused alike
    return notes


__all__ = ["archive_with_deliveries", "cancel_deliveries", "cancelled_note", "restore_saved"]
