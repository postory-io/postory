"""The owner's controls for a client review of a draft (S2-A).

Login session only: ``get_current_active_user``; another user's post is a 404.
Thin handlers over ``services/post_review``; the client's side is
``public_review.py``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.models.post import Post
from app.models.user import User
from app.services import post_review as service

router = APIRouter(prefix="/posts", tags=["Posts"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]

ReviewStatus = Literal["waiting", "approved", "changes_requested", "expired", "revoked"]


class ReviewCommentResponse(BaseModel):
    #: The snapshot account the comment is on (``a1``…), or null: the whole post.
    account_key: Optional[str] = None
    account_platform: Optional[str] = None
    account_handle: Optional[str] = None
    account_display_name: Optional[str] = None
    author_name: Optional[str] = None
    #: Plain text, as the client wrote it: render it as text, never as markup.
    body: str
    created_at: datetime


class ReviewRequestResponse(BaseModel):
    status: ReviewStatus
    #: The draft differs from the snapshot the client sees.
    changed_since: bool
    decided_at: Optional[datetime] = None
    #: ``/r/<token>`` to copy again; null once revoked or expired.
    url: Optional[str] = None
    created_at: datetime
    expires_at: datetime
    revoked_at: Optional[datetime] = None
    comments: list[ReviewCommentResponse]


class ReviewRequestStateResponse(BaseModel):
    """The post's latest review request, or ``request: null`` when none was asked."""

    request: Optional[ReviewRequestResponse] = None


def _owned_post(db: Session, user: User, post_id: UUID) -> Post:
    post = db.query(Post).filter(Post.id == post_id, Post.user_id == user.id).one_or_none()
    if post is None or post.status == "session_shadow":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")
    return post


@router.get("/{post_id}/review-request", response_model=ReviewRequestStateResponse)
def get_review_request(post_id: UUID, current_user: CurrentUser, db: DbSession) -> ReviewRequestStateResponse:
    """The post's latest client review: status, whether the draft changed since, comments."""
    post = _owned_post(db, current_user, post_id)
    state = service.status_for_owner(db, post)
    return ReviewRequestStateResponse(request=ReviewRequestResponse(**state) if state else None)


@router.post("/{post_id}/review-request", response_model=ReviewRequestResponse)
def create_review_request(post_id: UUID, current_user: CurrentUser, db: DbSession) -> ReviewRequestResponse:
    """Send the draft for approval: a new ``/r/<token>`` link; the previous one stops answering."""
    post = _owned_post(db, current_user, post_id)
    service.create_request(db, post, current_user.id)
    return ReviewRequestResponse(**service.status_for_owner(db, post))


@router.delete("/{post_id}/review-request", status_code=status.HTTP_204_NO_CONTENT)
def revoke_review_request(post_id: UUID, current_user: CurrentUser, db: DbSession) -> Response:
    """Revoke the post's review link: it answers 404 from now on."""
    post = _owned_post(db, current_user, post_id)
    service.revoke_request(db, post.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
