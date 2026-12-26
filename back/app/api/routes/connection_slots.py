"""An account's weekly posting slots — the times "next slot" scheduling uses.

``GET`` answers the saved slots, or the defaults when none are saved
(``services/publish/queue.py``: two of the account's best hours, spaced, else
09:00 and 17:00), with the next free ones. ``PUT`` replaces the whole list; ``[]``
returns the account to its defaults. ``PUT …/enabled`` turns the slots off or on:
off, the account has no queue and the answer no free slots,
while its saved slots stay for when it is turned on again. Times are in the
user's calendar timezone.
"""

from datetime import datetime, timedelta
from typing import Annotated, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.middleware.rate_limit import limiter
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services.plan_limits import paused_connection_ids
from app.schemas.connection_slots import (
    PostingSlot,
    PostingSlotsEnabledUpdate,
    PostingSlotsResponse,
    PostingSlotsUpdate,
)

router = APIRouter(prefix="/accounts", tags=["Connectors"])
CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]

#: Free slots the answer previews.
UPCOMING = 3
#: The widest ``free_from``..``free_to`` window one answer judges (a Day and its tail).
FREE_WINDOW = timedelta(days=3)


def _connection(db: Session, user: User, connection_id: UUID) -> SocialConnection:
    connection = (
        db.query(SocialConnection)
        .filter(
            SocialConnection.id == connection_id,
            SocialConnection.user_id == user.id,
        )
        .first()
    )
    # A channel paused past the plan's channels does not exist outside Settings → Channels:
    # 404, like a foreign id.
    if not connection or connection.id in paused_connection_ids(db, user.id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Connection not found",
        )
    return connection


def _answer(
    db: Session, connection: SocialConnection, prefs=None, free_window=None
) -> PostingSlotsResponse:
    from app.services.publish.queue import SlotQueue, account_slots, free_between

    found = account_slots(db, connection, prefs=prefs)
    upcoming = []
    if found.enabled:
        queue = SlotQueue(db, connection, slots=found)
        for _ in range(UPCOMING):
            at = queue.take_next()
            if at is None:
                break
            upcoming.append(at)
    free = free_between(db, connection, *free_window, slots=found) if free_window else []
    return PostingSlotsResponse(
        connection_id=connection.id,
        enabled=found.enabled,
        slots=[PostingSlot(**slot.as_dict()) for slot in found.slots],
        source=found.source,
        tz=found.tz,
        upcoming=upcoming,
        free=free,
    )


def _free_window(free_from: Optional[datetime], free_to: Optional[datetime]):
    """The asked window, as aware instants; 422 when half-given, reversed or too wide."""
    if free_from is None and free_to is None:
        return None
    if free_from is None or free_to is None or free_from.tzinfo is None or free_to.tzinfo is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="free_from and free_to go together, as instants with a timezone.",
        )
    if not free_from < free_to <= free_from + FREE_WINDOW:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="The free-slot window must run forward, at most three days.",
        )
    return free_from, free_to


def _save(db: Session, user: User, connection: SocialConnection, **change):
    """``services/publish/account_prefs.apply`` — the engine MCP's
    ``update_publish_settings`` runs too; a refusal is its coded 422."""
    from app.services.publish import account_prefs

    return account_prefs.apply(db, user, connection, account_prefs.PrefsChange(**change))


@router.get("/{connection_id}/slots")
def get_posting_slots(
    connection_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
    free_from: Annotated[Optional[datetime], Query()] = None,
    free_to: Annotated[Optional[datetime], Query()] = None,
) -> PostingSlotsResponse:
    """The account's posting slots (saved, or its defaults) and the next free ones;
    with ``free_from``/``free_to`` (at most three days) every free slot in that window."""
    window = _free_window(free_from, free_to)
    return _answer(db, _connection(db, current_user, connection_id), free_window=window)


@router.put("/{connection_id}/slots")
@limiter.limit("30/minute")
def update_posting_slots(
    request: Request,
    connection_id: UUID,
    body: PostingSlotsUpdate,
    current_user: CurrentUser,
    db: DbSession,
) -> PostingSlotsResponse:
    """Replace the account's posting slots; an empty list returns it to its defaults."""
    connection = _connection(db, current_user, connection_id)
    prefs = _save(db, current_user, connection, slots=[item.model_dump() for item in body.slots])
    return _answer(db, connection, prefs=prefs)


@router.put("/{connection_id}/slots/enabled")
@limiter.limit("30/minute")
def update_posting_slots_enabled(
    request: Request,
    connection_id: UUID,
    body: PostingSlotsEnabledUpdate,
    current_user: CurrentUser,
    db: DbSession,
) -> PostingSlotsResponse:
    """Turn the account's posting slots on or off; the saved slots are kept."""
    connection = _connection(db, current_user, connection_id)
    prefs = _save(db, current_user, connection, slots_enabled=body.enabled)
    return _answer(db, connection, prefs=prefs)
