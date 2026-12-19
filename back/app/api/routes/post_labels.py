"""Post labels: the user's labels and a post's labels.

Login session only (``get_current_active_user``). Thin handlers over
``services/post_labels.py``; a post's read carries its ``labels``
(``services/posts/serialize.post_to_response``).
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.models.post_label import DEFAULT_LABEL_COLOR, LABEL_COLORS
from app.models.user import User
from app.schemas.post_label import (
    CreatePostLabelRequest,
    PostLabelListResponse,
    PostLabelResponse,
    PostLabelsResponse,
    SetPostLabelsRequest,
    UpdatePostLabelRequest,
)
from app.services import post_labels as service

router = APIRouter(tags=["Post labels"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


def _post_labels(post_id: UUID, labels) -> PostLabelsResponse:
    return PostLabelsResponse(
        post_id=post_id, labels=[PostLabelResponse.model_validate(lab) for lab in labels]
    )


@router.get("/post-labels", response_model=PostLabelListResponse)
def list_post_labels(current_user: CurrentUser, db: DbSession) -> PostLabelListResponse:
    """The user's labels by name, with the palette tokens a label may take."""
    return PostLabelListResponse(
        labels=[PostLabelResponse.model_validate(lab) for lab in service.list_labels(db, current_user.id)],
        colors=list(LABEL_COLORS),
        default_color=DEFAULT_LABEL_COLOR,
    )


@router.post("/post-labels", response_model=PostLabelResponse, status_code=status.HTTP_201_CREATED)
def create_post_label(
    body: CreatePostLabelRequest, current_user: CurrentUser, db: DbSession
) -> PostLabelResponse:
    """Make a label: 409 ``label_name_taken`` or ``label_limit_reached`` (50)."""
    label = service.create_label(db, current_user.id, body.name, body.color)
    return PostLabelResponse.model_validate(label)


@router.patch("/post-labels/{label_id}", response_model=PostLabelResponse)
def update_post_label(
    label_id: UUID, body: UpdatePostLabelRequest, current_user: CurrentUser, db: DbSession
) -> PostLabelResponse:
    """Rename or recolour a label; only what is sent changes."""
    label = service.update_label(db, current_user.id, label_id, name=body.name, color=body.color)
    return PostLabelResponse.model_validate(label)


@router.delete("/post-labels/{label_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_post_label(label_id: UUID, current_user: CurrentUser, db: DbSession) -> Response:
    """Delete a label: it leaves every post that carried it; the posts stay."""
    service.delete_label(db, current_user.id, label_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/posts/{post_id}/labels", response_model=PostLabelsResponse)
def set_post_labels(
    post_id: UUID, body: SetPostLabelsRequest, current_user: CurrentUser, db: DbSession
) -> PostLabelsResponse:
    """Replace the post's labels (at most 10; ``[]`` removes them all)."""
    return _post_labels(post_id, service.set_labels(db, current_user.id, post_id, body.label_ids))


@router.put("/posts/{post_id}/labels/{label_id}", response_model=PostLabelsResponse)
def attach_post_label(
    post_id: UUID, label_id: UUID, current_user: CurrentUser, db: DbSession
) -> PostLabelsResponse:
    """Put a label on the post (no-op when it is on already); 409
    ``post_label_limit_reached`` past 10."""
    return _post_labels(post_id, service.attach(db, current_user.id, post_id, label_id))


@router.delete("/posts/{post_id}/labels/{label_id}", response_model=PostLabelsResponse)
def detach_post_label(
    post_id: UUID, label_id: UUID, current_user: CurrentUser, db: DbSession
) -> PostLabelsResponse:
    """Take a label off the post."""
    return _post_labels(post_id, service.detach(db, current_user.id, post_id, label_id))
