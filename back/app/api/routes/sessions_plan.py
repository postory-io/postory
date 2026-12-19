"""A Studio chat's Plan tab: its accounts' week, and the time a board
card's Queue would take.

No prefix and no tags of its own: ``routes/sessions.py`` includes it, which adds
the ``/sessions`` prefix and the ``Sessions`` tag. Do not mount it in
``app/main.py``. Reads only: the caller's own session, and the caller's own
accounts, deliveries and drafts (``services/studio_plan.week_plan``,
``schedule_queue.card_queue_time``).
"""

from datetime import datetime, timedelta, timezone
from typing import Annotated, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session as SASession

from app.api.deps import get_current_active_user
from app.database import get_db
from app.models.user import User
from app.schemas.studio_plan import PlanAccount, PlanItem, QueueAccountTime, QueueTimeResponse, SessionPlanResponse
from app.services.adk_session import get_session
from app.services.loop_safe_locks import run_off_loop
from app.services.publish.queue import slots_off_ids
from app.services.studio_plan import (
    MAX_PLAN_DAYS,
    chat_connections,
    chat_first_at,
    chat_post_ids,
    shown_connection_ids,
    week_plan,
)
from app.services.studio_plan_group import disconnected_ids, plan_group

# Prefix and tag come from `routes/sessions.py`'s router, which includes this one.
router = APIRouter()

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[SASession, Depends(get_db)]


def _account(connection) -> PlanAccount:
    return PlanAccount(
        id=str(connection.id),
        platform=connection.platform,
        platform_username=connection.platform_username,
        platform_display_name=connection.platform_display_name,
        platform_avatar_url=connection.platform_avatar_url,
    )


def _plan(db, user, state: dict, ids: list[str], start: datetime, days: int) -> SessionPlanResponse:
    connections = chat_connections(db, user, ids)
    mine = chat_post_ids(state)
    items = week_plan(db, user, ids, start, days=days, chat_post_ids=mine)
    group = plan_group(db, user, items, connections)
    return SessionPlanResponse(
        start=start,
        end=start + timedelta(days=days),
        accounts=[_account(c) for c in connections],
        items=[PlanItem(**item) for item in group.items],
        group_items=[PlanItem(**item) for item in group.group_items],
        group_accounts=[_account(c) for c in group.group_connections],
        slots_off=[str(cid) for cid in slots_off_ids(db, [c.id for c in connections])],
        disconnected=len(disconnected_ids(db, user, shown_connection_ids(state))),
        chat_first_at=chat_first_at(db, user, ids, start, mine),
        next_at=chat_first_at(db, user, ids, max(start, datetime.now(timezone.utc)), None),
    )


@router.get("/{session_id}/plan", response_model=SessionPlanResponse)
async def get_session_plan(
    session_id: str,
    current_user: CurrentUser,
    db: DbSession,
    start: Optional[datetime] = Query(default=None, description="The window's first instant; now when absent."),
    days: int = Query(default=7, ge=1, le=MAX_PLAN_DAYS),
    connection_ids: Optional[list[str]] = Query(default=None, description="Accounts to show; the chat's when absent."),
) -> SessionPlanResponse:
    """The week of the chat's accounts: free slots, scheduled posts, dated drafts."""
    session = await get_session(current_user.id, session_id, with_events=False)
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    state = dict(session.state or {})
    ids = connection_ids or shown_connection_ids(state)
    begin = start or datetime.now(timezone.utc)
    if begin.tzinfo is None:
        begin = begin.replace(tzinfo=timezone.utc)
    return await run_off_loop(_plan, db, current_user, state, ids, begin, days)


def _queue_time(db, user, session_post: dict, ids: list[str]) -> QueueTimeResponse:
    from app.agents.graph.pipeline.schedule_queue import card_queue_time

    times = card_queue_time(db, user, session_post, ids)
    one = {at for _cid, at in times}
    return QueueTimeResponse(
        at=next(iter(one)) if len(one) == 1 else None,
        times=[QueueAccountTime(connection_id=cid, at=at) for cid, at in times],
    )


@router.get("/{session_id}/posts/{post_id}/queue-time", response_model=QueueTimeResponse)
async def get_queue_time(
    session_id: str,
    post_id: str,
    current_user: CurrentUser,
    db: DbSession,
    connection_ids: Optional[list[UUID]] = Query(default=None, description="The accounts the card's Queue places on."),
) -> QueueTimeResponse:
    """The time the card's Queue button would take now: the one rule the queue turn runs
    (``schedule_queue.queue_time``) for this board post and these accounts. A read: it
    refuses nothing but a session or post that is not the caller's."""
    session = await get_session(current_user.id, session_id, with_events=False)
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    state = dict(session.state or {})
    card = next((p for p in state.get("posts") or [] if isinstance(p, dict) and str(p.get("id")) == post_id), None)
    if card is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")
    return await run_off_loop(_queue_time, db, current_user, card, [str(cid) for cid in connection_ids or []])
