"""API routes for background publish tasks."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.models.user import User
from app.schemas.publish_tasks import (
    PublishTaskRequest,
    PublishTaskResponse,
    PublishBatchRequest,
    PublishBatchResponse,
    PublishTasksStatusResponse,
    PublishFailuresResponse,
    PublishFailuresDismissRequest,
    PublishFailuresDismissResponse,
)
from app.services.publish import views
from app.services.publish.request_dispatch import create_publish_request
# Saved-post batches share the same domain dispatch and delivery guards.
from app.services.publish.batch import dispatch_batch

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/publish-tasks", tags=["Publish Tasks"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


@router.post("/", response_model=PublishTaskResponse)
def create_publish_task(
    data: PublishTaskRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> PublishTaskResponse:
    """Dispatch a background publish task."""
    return create_publish_request(data, current_user, db)


@router.post("/batch", response_model=PublishBatchResponse)
def create_publish_batch(
    data: PublishBatchRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> PublishBatchResponse:
    """Validate and dispatch one saved post version to several accounts."""
    from app.services.publish.tiktok_consent import defer_mixed
    from app.services.schedule_token_check import owned_connections

    try:
        # TikTok beside other accounts: those publish now, the composer opens the
        # creator's confirmation for TikTok.
        tiktok = {c.id: c for c in owned_connections(db, current_user.id, data.connection_ids)
                  if c.platform == "tiktok"}
        ids, preview_url = defer_mixed(current_user, data.post_id, data.connection_ids, tiktok.get)
        response = dispatch_batch(db, current_user, data.model_copy(update={"connection_ids": ids}))
        response.tiktok_preview_url = preview_url
        return response
    except Exception:
        db.rollback()  # the retry rows' FOR UPDATE must not outlive a 4xx (see db_locks.py)
        raise


@router.get("/failures", response_model=PublishFailuresResponse)
def get_publish_failures(
    current_user: CurrentUser,
    db: DbSession,
) -> PublishFailuresResponse:
    """Return the latest unresolved failure per post/account.

    A later pending, publishing or successful attempt at the same target
    supersedes an older failure — including a single "Post to @x" and a
    scheduled delivery — so a retry is never offered for an account that
    already succeeded or is already in flight. Failures the user dismissed are
    hidden, and deleted posts are excluded because they cannot be retried.
    """
    return views.failure_groups(db, current_user)


@router.post("/failures/dismiss", response_model=PublishFailuresDismissResponse)
def dismiss_publish_failures(
    data: PublishFailuresDismissRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> PublishFailuresDismissResponse:
    """Clear failures the user is not going to retry.

    Needed because a retry is not always possible: an account whose token
    expired is rejected up front by ``/batch``, so without this the badge and
    its modal were permanent. Rows are stamped, never deleted — they are the
    per-cycle direct-publish meter, and dropping them would reset a plan
    counter.
    """
    return views.dismiss_failures(data, current_user, db)


@router.get("/status", response_model=PublishTasksStatusResponse)
def get_publish_tasks_status(
    current_user: CurrentUser,
    db: DbSession,
    task_ids: str = "",
    batch_id: str = "",
) -> PublishTasksStatusResponse:
    """Get status of publish tasks. Accepts comma-separated task_ids query param."""
    return views.tasks_status(db, current_user, task_ids=task_ids, batch_id=batch_id)
