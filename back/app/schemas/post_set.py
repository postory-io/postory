"""A Set's content and its answers.

``PostSetContent`` is the one canonical model a Set's ``content`` column holds,
validated on every write and every read: an unknown ``version`` is an error,
never guessed. What it holds is the snapshot's allowlist
(``services/post_sets.snapshot``): a new field joins a Set only by a field here
and a line there.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.models.post_label import MAX_LABEL_NAME_CHARS, MAX_LABELS_PER_POST
from app.models.post_set import MAX_SET_ACCOUNTS, MAX_SET_NAME_CHARS
from app.schemas.auto_plug import MAX_PLUG_REPLY_CHARS
from app.services.post_variants import MAX_VARIANT_PARTS

CONTENT_VERSION = 1


class SetAccount(BaseModel):
    """One account of a Set, with its own post settings (the network settings
    model's fields, plus topic tag, community, share with followers, ghost)."""

    model_config = ConfigDict(extra="forbid")

    connection_id: uuid.UUID
    # Kept so a Set still names an account after it was disconnected.
    platform: str
    handle: Optional[str] = None
    settings: dict[str, Any] = Field(default_factory=dict)


class SetPlug(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plug_min_likes: int
    plug_window_minutes: Optional[int] = None
    plug_reply: Optional[str] = Field(default=None, max_length=MAX_PLUG_REPLY_CHARS)
    plug_repost: bool = False


class PostSetContent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = CONTENT_VERSION
    accounts: list[SetAccount] = Field(min_length=1, max_length=MAX_SET_ACCOUNTS)
    parts: list[str] = Field(default_factory=list, max_length=MAX_VARIANT_PARTS)
    first_comment: Optional[str] = None
    first_comment_delay_seconds: Optional[int] = None
    labels: list[str] = Field(default_factory=list, max_length=MAX_LABELS_PER_POST)
    plug: Optional[SetPlug] = None


class PostSetCreate(BaseModel):
    """Save a post as a Set: a new name, or ``replace`` the Set of that name."""

    post_id: uuid.UUID
    name: str = Field(min_length=1, max_length=MAX_SET_NAME_CHARS)
    replace: bool = False


class PostSetUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=MAX_SET_NAME_CHARS)


class PostSetAccountOut(BaseModel):
    connection_id: uuid.UUID
    platform: str
    handle: Optional[str] = None
    # As connected now; None once disconnected.
    display_name: Optional[str] = None
    avatar_url: Optional[str] = None
    # False: the account was disconnected; using the Set drops it.
    connected: bool
    settings: dict[str, Any] = Field(default_factory=dict)


class PostSetResponse(BaseModel):
    id: uuid.UUID
    name: str
    accounts: list[PostSetAccountOut]
    parts: list[str]
    first_comment: Optional[str] = None
    first_comment_delay_seconds: Optional[int] = None
    labels: list[str]
    plug: Optional[SetPlug] = None
    created_at: datetime
    updated_at: datetime


__all__ = [
    "CONTENT_VERSION",
    "MAX_LABEL_NAME_CHARS",
    "PostSetAccountOut",
    "PostSetContent",
    "PostSetCreate",
    "PostSetResponse",
    "PostSetUpdate",
    "SetAccount",
    "SetPlug",
]
