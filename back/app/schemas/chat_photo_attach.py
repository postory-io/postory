"""A chat photo onto a post of its chat (``POST /api/chat-attachments/{id}/attach``), and in place of another version
of its image on them (``…/replace``)."""

from __future__ import annotations

import uuid
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, Field

from app.schemas.post_media import PostMediaResponse


class ChatPhotoAttachRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=128)
    # The board post's id in the chat (``SessionPost.id``), not a DB post id.
    post_id: str = Field(min_length=1, max_length=128)
    # The thread part it goes on, from 1.
    part: int = Field(default=1, ge=1, le=100)
    # The Edit Post window: the post it edits (a DB post id) takes the photo, or nothing does, and
    # ``segment_id`` / ``unplaced`` place it as the window's library picks (``part`` is then not read).
    draft_id: Optional[uuid.UUID] = None
    segment_id: Optional[uuid.UUID] = None
    unplaced: bool = False


class ChatPhotoReplaceRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=128)
    # Board posts (``SessionPost.id``); left out: every board post where another version stands and this one does not.
    post_ids: Optional[list[Annotated[str, Field(min_length=1, max_length=128)]]] = Field(
        default=None, min_length=1, max_length=100)


class ChatPhotoReplacedPost(BaseModel):
    """What one board post came to: ``replaced`` images swapped, else ``code`` says why none was."""

    post_id: str
    number: Optional[int] = None
    replaced: int
    code: Optional[str] = None
    # The post's media now, when it was changed.
    media: list[PostMediaResponse] = []


class ChatPhotoReplaceResponse(BaseModel):
    photo_n: int
    posts: list[ChatPhotoReplacedPost]


class ChatPhotoAttachResponse(BaseModel):
    """The post's media after the attach; ``added`` is false when the photo was already on it."""

    # The DB post the card's media lives on (its saved draft, else its shadow).
    post_id: uuid.UUID
    # Set when this attach made the card's shadow: the board post's new ``db_post_id``.
    db_post_id: Optional[uuid.UUID] = None
    added: bool
    media: list[PostMediaResponse]
    # The new media's id; None when it was already on the post.
    media_id: Optional[uuid.UUID] = None
    # The photo's chat number ("photo 3"); one drawn after its turn was stopped gets it here.
    photo_n: int
    # The post had gone out (``published``, or ``deleted`` from its network since): the photo
    # went on a new draft copying it, this board post added to the chat.
    new_post_id: Optional[str] = None
    closed: Optional[Literal["published", "deleted"]] = None
