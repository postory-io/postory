"""The owner's controls for a post's public preview link.

Login session only: ``get_current_active_user``. Thin handlers over
``services/post_share_links.py``; the public read is ``public_share.py``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.models.post import Post
from app.models.user import User
from app.services import post_share_links as service

router = APIRouter(prefix="/posts", tags=["Posts"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


class PostShareLinkResponse(BaseModel):
    url: str
    created_at: datetime


class PostShareLinkStateResponse(BaseModel):
    """The post's live link, or ``link: null`` when it has none."""

    link: Optional[PostShareLinkResponse] = None


def _owned_post(db: Session, user: User, post_id: UUID) -> Post:
    post = db.query(Post).filter(Post.id == post_id, Post.user_id == user.id).one_or_none()
    if post is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")
    return post


def _response(link) -> PostShareLinkResponse:
    return PostShareLinkResponse(url=service.share_url(link.token), created_at=link.created_at)


@router.get("/{post_id}/share-link", response_model=PostShareLinkStateResponse)
def get_share_link(post_id: UUID, current_user: CurrentUser, db: DbSession) -> PostShareLinkStateResponse:
    """The post's live public preview link, if it has one."""
    post = _owned_post(db, current_user, post_id)
    link = service.live_link(db, post.id)
    return PostShareLinkStateResponse(link=_response(link) if link is not None else None)


@router.post("/{post_id}/share-link", response_model=PostShareLinkResponse)
def create_share_link(post_id: UUID, current_user: CurrentUser, db: DbSession) -> PostShareLinkResponse:
    """Make the post's public preview link; the existing one when it has one."""
    post = _owned_post(db, current_user, post_id)
    return _response(service.create_link(db, post, current_user.id))


@router.delete("/{post_id}/share-link", status_code=status.HTTP_204_NO_CONTENT)
def revoke_share_link(post_id: UUID, current_user: CurrentUser, db: DbSession) -> Response:
    """Revoke the post's public preview link: its URL answers 404 from now on."""
    post = _owned_post(db, current_user, post_id)
    service.revoke_link(db, post.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
