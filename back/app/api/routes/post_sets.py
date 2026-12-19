"""Sets: the user's saved starting points for a new post.

Login session only. Thin handlers over ``services/post_sets.py``; MCP
(``mcp/set_ops.py``) and the API v1 (``api/routes/v1/sets.py``) call the same
service.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.models.user import User
from app.schemas.post import PostResponse
from app.schemas.post_set import PostSetCreate, PostSetResponse, PostSetUpdate
from app.services import post_sets as service

router = APIRouter(tags=["Sets"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


class PostSetListResponse(BaseModel):
    sets: list[PostSetResponse]


class DroppedAccount(BaseModel):
    connection_id: UUID
    platform: str
    handle: str | None = None


class PostSetDraftResponse(BaseModel):
    """The draft a Set started, and what of the Set it could not take."""

    post: PostResponse
    # Accounts of the Set that were disconnected: the draft is without them.
    dropped_accounts: list[DroppedAccount] = []
    # Parts of the Set not applied: ``auto_plug`` (the plan has no Auto-plug), ``labels`` (no plan).
    skipped: list[str] = []


def _out(db: Session, user: User, row) -> PostSetResponse:
    return PostSetResponse.model_validate(service.describe(db, user.id, row))


@router.get("/sets", response_model=PostSetListResponse)
def list_sets(current_user: CurrentUser, db: DbSession) -> PostSetListResponse:
    """The user's Sets by name."""
    return PostSetListResponse(sets=[_out(db, current_user, row) for row in service.list_sets(db, current_user.id)])


@router.post("/sets", response_model=PostSetResponse, status_code=status.HTTP_201_CREATED)
def save_set(body: PostSetCreate, current_user: CurrentUser, db: DbSession) -> PostSetResponse:
    """Save a saved draft as a Set: 409 ``set_name_taken`` (``replace`` to
    overwrite it) or ``set_limit_reached``; 422 ``set_too_many_accounts``."""
    row = service.save_from_post(db, current_user, body.post_id, body.name, replace=body.replace, surface="web")
    return _out(db, current_user, row)


@router.patch("/sets/{set_id}", response_model=PostSetResponse)
def rename_set(set_id: UUID, body: PostSetUpdate, current_user: CurrentUser, db: DbSession) -> PostSetResponse:
    return _out(db, current_user, service.rename(db, current_user.id, set_id, body.name))


@router.delete("/sets/{set_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_set(set_id: UUID, current_user: CurrentUser, db: DbSession) -> Response:
    service.delete(db, current_user.id, set_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/sets/{set_id}/draft", response_model=PostSetDraftResponse, status_code=status.HTTP_201_CREATED)
def draft_from_set(set_id: UUID, current_user: CurrentUser, db: DbSession) -> PostSetDraftResponse:
    """A new draft from the Set; the composer opens on it (as on a duplicate)."""
    from app.services.posts import post_to_response
    from app.services.posts.created_event import capture_post_created

    created, used, skipped = service.create_draft(db, current_user, set_id, created_via="web")
    capture_post_created(db=db, user=current_user, post=created.post, source="set", connection=created.connection)
    return PostSetDraftResponse(
        post=post_to_response(created.post, created.connection),
        dropped_accounts=used.dropped,
        skipped=skipped,
    )
