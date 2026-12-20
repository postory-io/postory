"""A saved post and the Postory Agent chats: the post a pasted link names, and the chats that hold a post."""
from datetime import datetime
from typing import Annotated, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.models.post import Post
from app.models.user import User
from app.services.coded_http_error import CodedHTTPException
from app.services.images.post_chat import chats_of_post
from app.services.posts import post_link
from app.services.sessions import attached_posts

router = APIRouter()
UserDep = Annotated[User, Depends(get_current_active_user)]
DbDep = Annotated[Session, Depends(get_db)]


class AttachedPost(BaseModel):
    """A post as the chat composer's tile shows it."""

    id: UUID
    status: str
    text: str
    media_url: Optional[str] = None
    media_type: Optional[Literal["image", "gif", "video", "audio"]] = None
    # A draft or a scheduled post: the chat can be given it (``SendMessageRequest.draft_ids``).
    attachable: bool


class PostChatItem(BaseModel):
    id: str
    name: str
    updated_at: datetime


class PostChats(BaseModel):
    chats: list[PostChatItem]


def _tile(db: Session, post: Optional[Post]) -> AttachedPost:
    if post is None:
        raise CodedHTTPException(status.HTTP_404_NOT_FOUND, "Post not found", code="post_link_not_found")
    return AttachedPost(
        id=post.id, status=attached_posts.status_of(db, post),
        attachable=post.status in attached_posts.OPEN_STATUSES, **attached_posts.preview(db, post),
    )


def _own(db: Session, user: User, post_id: UUID) -> Optional[Post]:
    return db.query(Post).filter(
        Post.id == post_id, Post.user_id == user.id, Post.status != "session_shadow",
    ).first()


@router.get("/resolve-link", response_model=AttachedPost)
def resolve_post_link(current_user: UserDep, db: DbDep, url: Annotated[str, Query(max_length=2000)]) -> AttachedPost:
    """The caller's own post a Postory link names; 404 ``post_link_not_found`` for any other address."""
    return _tile(db, post_link.resolve(db, current_user.id, url))


@router.get("/{post_id}/attached", response_model=AttachedPost)
def attached_post(post_id: UUID, current_user: UserDep, db: DbDep) -> AttachedPost:
    """A post as the composer's tile shows it."""
    return _tile(db, _own(db, current_user, post_id))


@router.get("/{post_id}/chats", response_model=PostChats)
def post_chats(post_id: UUID, current_user: UserDep, db: DbDep) -> PostChats:
    """The caller's chats whose board holds the post, the last used first."""
    if _own(db, current_user, post_id) is None:
        raise CodedHTTPException(status.HTTP_404_NOT_FOUND, "Post not found", code="post_link_not_found")
    return PostChats(chats=[
        PostChatItem(id=chat.id, name=chat.name, updated_at=chat.updated_at)
        for chat in chats_of_post(db, current_user.id, post_id)
    ])
