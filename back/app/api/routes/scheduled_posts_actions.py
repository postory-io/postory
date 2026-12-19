"""Scheduled-post actions: ``POST /re-arm`` and ``POST /{id}/publish-now``.

A bare ``APIRouter`` that ``routes/scheduled_posts.py`` includes LAST, so these
two keep the prefix, tag and position in the route table they had when they
lived in that module (ledger; the same pattern as ``routes/sessions.py``
over ``sessions_chat`` / ``sessions_posts``). Register nothing here directly on
the app — ``routes/__init__.py`` only knows ``scheduled_posts.router``.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.middleware.rate_limit import limiter
from app.models.user import User
from app.schemas.scheduled_post import (
    ReArmConnectionRequest,
    ScheduledPostResponse,
    ScheduledPostsListResponse,
)
from app.services.publish import publish_now as scheduled_actions

router = APIRouter()
CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]

@router.post("/re-arm")
@limiter.limit("20/minute")
def re_arm_connection(
    request: Request,
    body: ReArmConnectionRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> ScheduledPostsListResponse:
    """Queue every failed delivery on one account again, after a reconnect.

    An auth failure sends the user to /accounts; reconnecting used to touch no
    delivery, so the rows stayed failed and nothing led back to them. Overdue
    rows move to now + 60s so the scheduler picks them up on its next tick and
    the user can still cancel.
    """
    return scheduled_actions.re_arm_connection(body, current_user, db)


@router.post("/{scheduled_post_id}/publish-now")
@limiter.limit("10/minute")
def publish_now(
    request: Request,
    scheduled_post_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
    keep_approved_copy: bool = False,
) -> ScheduledPostResponse:
    """Skip schedule and publish immediately via Celery task dispatch.

    Atomically claims the row (status pending|reminded|failed -> publishing) so
    two concurrent publish-now calls can't both dispatch. With
    ``keep_approved_copy`` (the calendar): 409 ``approved_copy_review`` instead
    of releasing the copy approved in an AI app.
    """
    return scheduled_actions.publish_now(
        scheduled_post_id, current_user, db, keep_approved_copy=keep_approved_copy
    )
