# back/app/schemas/calendar.py
"""Calendar History schemas: the Published feed."""
import uuid
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field

from app.schemas.mcp_activity import McpClientKind
from app.schemas.post_delivery import NextPartResponse
from app.schemas.post_label import PostLabelResponse
from app.schemas.scheduled_post import ScheduledPostResponse


class DirectPublicationMedia(BaseModel):
    url: str
    media_type: Optional[str] = None


class DirectPublication(BaseModel):
    """One successful "Publish now" delivery (a ``publish_tasks`` row), as the
    History feed shows it beside the scheduled rows. ``delivered_at`` is when it
    went out, not when it was asked for."""
    id: uuid.UUID
    post_id: uuid.UUID
    social_connection_id: uuid.UUID
    social_connection_platform: Optional[str] = None
    social_connection_username: Optional[str] = None
    # The account's name: the label where it has no @handle (a Telegram chat
    # without a public username).
    social_connection_display_name: Optional[str] = None
    social_connection_avatar_url: Optional[str] = None
    delivered_at: datetime
    content: Optional[str] = None
    is_thread: bool = False
    # The thread's planned parts (as ``is_thread`` reads them), for the card's
    # "N parts" chip; ``published_part_count`` is how many went out.
    part_count: int = 1
    published_part_count: int = 0
    # Still going out (the grid's ``publishing`` read): ``delivered_at`` is when it
    # started, ``next_part`` its thread's wait between parts.
    publishing: bool = False
    next_part: Optional[NextPartResponse] = None
    # Set on a success only when the thread stopped part-way: why the rest was
    # not sent (``publish_failure_codes``; ``chain.stop_chain``).
    failure_code: Optional[str] = None
    platform_post_url: Optional[str] = None
    # False when the delivery recorded no platform id: nothing to delete there.
    has_platform_ids: bool = False
    platform_deleted: bool = False
    preview_media: Optional[DirectPublicationMedia] = None
    # Who wrote the post (``mcp_client_names.author_fields``), as its card names it.
    created_via: Optional[str] = None
    client_kind: Optional[McpClientKind] = None
    client_label: Optional[str] = None
    labels: list[PostLabelResponse] = Field(default_factory=list)
    # The kind of post it sent on a network with several (an Instagram reel,
    # story, …): the History card's badge; null on a network with one kind.
    post_type: Optional[str] = None


class Publication(BaseModel):
    """One delivery that went out, as the Published feed lists it: exactly one
    of ``scheduled_post`` (a scheduled or reminder row) and ``direct`` (a
    "Publish now" delivery). ``delivered_at`` is when it went out — a scheduled
    row's ``published_at`` (its ``scheduled_at`` only when none was recorded) —
    and the feed's sort key."""
    delivered_at: datetime
    scheduled_post: Optional[ScheduledPostResponse] = None
    direct: Optional[DirectPublication] = None


class PublicationsPage(BaseModel):
    """A page of the Published feed, newest first. ``next_cursor`` reads the
    page after it; null when this page is the oldest."""
    publications: list[Publication]
    next_cursor: Optional[str] = None
