"""Schemas for background publish tasks."""

import uuid
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator


class PublishTaskRequest(BaseModel):
    """Request to dispatch a background publish task."""
    post_id: uuid.UUID
    connection_id: uuid.UUID
    text: str
    # Full ordered thread parts (part 1 first). When omitted/single, `text` is
    # used as a single post. X, Threads, and Bluesky support multi-part.
    parts: Optional[list[str]] = None
    platform: str  # "threads" or "x"
    topic_tag: Optional[str] = None
    community_id: Optional[str] = None
    share_with_followers: bool = True
    is_ghost: bool = False


class PublishTaskResponse(BaseModel):
    """Response after dispatching a publish task."""
    task_id: str
    platform: str
    publish_task_id: Optional[uuid.UUID] = None
    connection_id: Optional[uuid.UUID] = None
    batch_id: Optional[uuid.UUID] = None


class PublishBatchRequest(BaseModel):
    """One saved post version dispatched to multiple social accounts."""

    post_id: uuid.UUID
    connection_ids: list[uuid.UUID] = Field(..., min_length=1, max_length=20)
    # Failed rows to resume in place. Their immutable parts/media snapshot and
    # published-part cursor are reused, preventing duplicate earlier replies.
    retry_task_ids: Optional[list[uuid.UUID]] = Field(
        default=None, min_length=1, max_length=20
    )


class PublishBatchResponse(BaseModel):
    batch_id: uuid.UUID
    tasks: list[PublishTaskResponse]
    #: Set when TikTok was asked beside other accounts: those were dispatched,
    #: and TikTok waits on the creator's confirmation at this page.
    tiktok_preview_url: Optional[str] = None


class PublishTaskStatus(BaseModel):
    """Status of a single publish task."""
    task_id: str
    status: str  # "processing", "completed", "failed"
    platform: str
    permalink: Optional[str] = None
    #: Fixed public text (``publish/error_summary``), never the raw ``last_error``.
    error: Optional[str] = None
    #: Why a failed task failed (``services/publish_failure_codes``); the web app
    #: words it from this. None on rows failed before the code existed.
    failure_code: Optional[str] = None
    #: Why the platform refused the media, beside ``client_error``
    #: (``publish_failure_codes.MEDIA_REASONS``); None when unknown.
    media_reason: Optional[str] = None
    #: How far a failed or waiting thread got: parts that went out, of all parts.
    published_part_count: Optional[int] = None
    part_count: Optional[int] = None
    #: A thread still ``processing`` whose next part waits for its delay: when
    #: that part goes out (the durable cursor). None otherwise.
    next_part_at: Optional[datetime] = None
    #: A ``processing`` delivery the network takes over several runs (a YouTube
    #: upload, ``async_delivery.stage``): ``uploading``, ``processing``, or
    #: waiting for the network's ``daily_limit`` or the account's
    #: ``account_limit``. None otherwise.
    delivery_stage: Optional[Literal["uploading", "processing", "daily_limit", "account_limit"]] = None
    #: A completed task's note for its owner (``async_delivery.note``):
    #: ``thumbnail_refused`` — YouTube kept the video but not its cover. None otherwise.
    delivery_note: Optional[Literal["thumbnail_refused"]] = None
    is_auth_error: bool = False
    publish_task_id: Optional[uuid.UUID] = None
    connection_id: Optional[uuid.UUID] = None
    batch_id: Optional[uuid.UUID] = None
    #: The post the task published, and on a failed one its status now
    #: (``draft``, ``scheduled``, ``archived``, ``session_shadow``…; None when
    #: the post is gone): the results dialog opens a listed post to edit it.
    post_id: Optional[uuid.UUID] = None
    post_status: Optional[str] = None
    platform_username: Optional[str] = None
    #: A completed task whose post Postory has since deleted from its platform
    #: ("Delete from X"): its ``permalink`` is dropped, it would open nothing.
    platform_deleted: bool = False

    @field_validator("error", mode="before")
    @classmethod
    def _coerce_error_to_str(cls, v):
        """A failed task's error may arrive as a structured HTTPException detail
        dict (e.g. the 409 ``x_reauth_required`` body). Coerce it to a string so
        serializing the status response never raises — a 500 here would hang the
        FE poller on "Publishing to X..." forever."""
        if v is None or isinstance(v, str):
            return v
        if isinstance(v, dict):
            return v.get("message") or v.get("detail") or v.get("code") or str(v)
        return str(v)


class PublishTasksStatusResponse(BaseModel):
    """Status of all active publish tasks for a user."""
    tasks: list[PublishTaskStatus]


class PublishFailureGroup(BaseModel):
    """Latest unresolved account failures for one saved post."""

    post_id: uuid.UUID
    post_status: str
    tasks: list[PublishTaskStatus]


class PublishFailuresResponse(BaseModel):
    """Durable failures that still need a retry for their post/account pair."""

    groups: list[PublishFailureGroup]


class PublishFailuresDismissRequest(BaseModel):
    """Acknowledge failures the user is not going to retry.

    ``post_id`` narrows the dismissal to one group; omit it to clear every
    outstanding failure at once.
    """

    post_id: Optional[uuid.UUID] = None


class PublishFailuresDismissResponse(BaseModel):
    dismissed: int
