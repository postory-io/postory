"""When a schedule entry goes out: its own time, or the account's next free slot.

Shared by the web's two schedule writers — ``schedule.schedule_post`` (``POST
/api/v1/scheduled-posts``) and ``scheduled_delivery_plan.apply_delivery_plan``
(the composer's ``PUT /plans/{post_id}``) — so both resolve ``when:
"next_slot"`` and warn about the pace the same way. The MCP keeps its own
refusals (``mcp/pace_ops``) and resolves the slot in ``mcp/schedule_ops``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy.orm import Session


def slots_off_refusal(exc) -> HTTPException:
    """The web's 409 for :class:`queue.SlotsOff`: code ``slots_off``, the
    accounts' handles in ``accounts``."""
    from app.services.coded_http_error import CodedHTTPException
    from app.services.publish.queue import SLOTS_OFF, handles

    names = handles(exc.connections)
    return CodedHTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=f"Posting slots are off for {', '.join(names)}. Pick a time to schedule this post.",
        code=SLOTS_OFF,
        fields={"accounts": names, "connection_ids": [str(c.id) for c in exc.connections]},
    )


def require_slots_on(db: Session, connections) -> None:
    """Refuse a next-slot request whole (409 ``slots_off``) when any of
    ``connections`` has its posting slots off — before anything is written."""
    from app.services.publish.queue import SlotsOff, require_slots_on as require

    try:
        require(db, list(connections))
    except SlotsOff as exc:
        raise slots_off_refusal(exc) from exc


def resolve_next_slot(db: Session, connection, *, taken=()) -> datetime:
    """The account's next free posting slot (``queue.next_slot``), or a 409
    when none is free in ``queue.HORIZON_DAYS`` (``slots_off`` when its slots
    are off). For a web caller holding ``account_pace_lock`` on the account, so
    two requests cannot take one slot."""
    from app.services.publish.queue import SlotsOff, next_slot

    try:
        at = next_slot(db, connection, taken=taken)
    except SlotsOff as exc:
        raise slots_off_refusal(exc) from exc
    if at is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This account has no free posting slot in the next 60 days. "
            "Pick a time, or add slots in the account's settings.",
        )
    return at


def pace_warning(
    db: Session, connection, at: datetime, *, texts=(), exclude_post_id=None, extra=()
) -> Optional[dict]:
    """The web's pace answer for an explicit time: a warning, never a refusal.

    The pace an AI app is held to (``pacing.check_account_pace``); the web keeps
    its own rules (decision 3.2), so a person scheduling outside it is told —
    ``code`` and the earliest time that passes — and the row is queued.
    """
    from app.services.publish import pacing

    try:
        pacing.check_account_pace(
            db, connection, at, texts=texts, exclude_post_id=exclude_post_id, extra=extra
        )
    except pacing.PaceRefused as refused:
        return {
            "social_connection_id": connection.id,
            "scheduled_at": at,
            "code": refused.code,
            "next_allowed_at": refused.next_allowed_at,
        }
    return None


def is_next_slot(entry) -> bool:
    """The entry asks for the account's next free slot, not a time."""
    from app.services.publish.queue import NEXT_SLOT

    return getattr(entry, "when", None) == NEXT_SLOT

