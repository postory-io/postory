"""Post delivery previews, published copies and list filters."""

import uuid
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field
from app.edition_doc import sold_docs
from app.schemas.mcp_activity import McpClientKind


@sold_docs
class PublicationPriceResponse(BaseModel):
    """[$|Never given on a self-hosted server.$]"""

    connection_id: str
    pricing_version: int
    base_credits: float
    x_root_link_surcharge: float
    credits_per_delivery: float
    pricing_reply_to: Optional[str] = None


class NextPartResponse(BaseModel):
    """A thread part-way out (``services/publish/waiting.next_part``): its first
    ``published`` of ``parts`` parts are live, the next one goes out ``at``. On a published copy: the
    comment added to it that still waits."""

    published: int
    parts: int
    at: datetime


class PublishedDeliveryResponse(BaseModel):
    """One copy of a post that went out, on the posts list's Published page.

    ``kind`` is the table it came from: ``scheduled`` (a ``scheduled_posts`` row,
    a repeating post's copy too) or ``direct`` (a Publish now ``publish_tasks``
    row). ``published_at`` is when it went out. ``platform_post_url`` is the
    permalink of its first part, null when none was recorded or the copy was
    deleted from its platform; ``platform_deleted`` says the latter (Postory
    deleted it there). ``created_via`` and the client fields say who asked
    for it, as on the post (``mcp_client_kind`` / ``mcp_client_label``).
    ``failure_code`` is set only on a thread that stopped part-way (its first
    ``published_part_count`` parts are live; ``chain.stop_chain``).
    ``tiktok_inbox``: a TikTok upload delivered to the creator's TikTok inbox
    (no link; "Sent to your TikTok inbox"). ``next_part``: a comment added to the
    live post, still to go out.
    """

    kind: Literal["scheduled", "direct"]
    id: uuid.UUID
    social_connection_id: uuid.UUID
    platform: str
    username: Optional[str] = None
    # The account's name: its label where it has no @handle (a Telegram chat).
    display_name: Optional[str] = None
    avatar_url: Optional[str] = None
    published_at: datetime
    platform_post_url: Optional[str] = None
    platform_deleted: bool = False
    created_via: Optional[str] = None
    client_kind: Optional[McpClientKind] = None
    client_label: Optional[str] = None
    published_part_count: int = 0
    failure_code: Optional[str] = None
    tiktok_inbox: bool = False
    next_part: Optional[NextPartResponse] = None


class PublishingDeliveryResponse(BaseModel):
    """One Publish now of the post still going out, on the posts list
    (``posts/delivery_tabs.load_publishing_deliveries``): its account, when it
    started, and ``next_part`` while its thread waits between parts."""

    id: uuid.UUID
    social_connection_id: uuid.UUID
    platform: str
    username: Optional[str] = None
    display_name: Optional[str] = None
    avatar_url: Optional[str] = None
    started_at: datetime
    published_part_count: int = 0
    next_part: Optional[NextPartResponse] = None


class FailedDeliveryResponse(BaseModel):
    """One failed Publish now still waiting on the user, on the posts list's
    Failed, Drafts and All pages (``posts/delivery_tabs.load_failed_deliveries``): the account it
    missed, when it was tried (``failed_at``) and why (``failure_code``,
    ``media_reason``). ``id`` is its ``publish_tasks`` row, the id a retry
    (``POST /api/publish-tasks/batch``) takes. Gone once a retry succeeds or the
    user dismisses it."""

    id: uuid.UUID
    social_connection_id: uuid.UUID
    platform: str
    username: Optional[str] = None
    display_name: Optional[str] = None
    avatar_url: Optional[str] = None
    failed_at: datetime
    failure_code: Optional[str] = None
    media_reason: Optional[str] = None
    published_part_count: int = 0


class ReplyTargetResponse(BaseModel):
    """The X reply this post answers, snapshotted when it was attached.

    ``author`` and ``text`` are the target's, not the post's — what the user was
    shown when they chose to answer it. ``url`` is the target's permalink on X.
    """

    id: str
    url: str
    author: Optional[str] = None
    text: Optional[str] = None



class PlannedPartResponse(BaseModel):
    """One part a delivery sends (``services/post_plan.PlannedPart``)."""

    n: int
    text: str
    media_ids: list[uuid.UUID] = []
    # Wait after the previous part went out; null = straight after it.
    delay_seconds: Optional[int] = None
    kind: Literal["thread", "finisher", "comment"] = "thread"
    # What it answers: the previous part (the chain) or part 1 (the comment).
    reply_to: Literal["previous", "root"] = "previous"


class DeliveryPlanResponse(BaseModel):
    """What the post sends to one account, in order and when."""

    connection_id: uuid.UUID
    platform: str
    handle: Optional[str] = None
    parts: list[PlannedPartResponse]


class DeliveryPlansResponse(BaseModel):
    """``GET /api/posts/{id}/delivery-plan``: one plan per account asked for —
    the named one, else every account the draft is for."""

    post_id: uuid.UUID
    plans: list[DeliveryPlanResponse]


class PostListFilters(BaseModel):
    """What narrows a posts page. Every field is optional, so an empty instance
    is "this user's posts, newest event_date first".

    Not a request body — the route builds it from its query parameters and the
    MCP ``list_drafts`` tool builds it from its own. ``has_media`` and
    ``created_via`` are additive: ``None`` means no filter, so an
    existing request returns exactly the page it returned before.
    """

    status: Optional[str] = None
    #: A connection id, or the literal ``"none"`` for posts with no account.
    connection_id: Optional[str] = None
    #: With a connection id, also posts never aimed at any account (no primary,
    #: no delivery). Additive, off by default: MCP ``list_drafts`` only.
    include_unassigned: bool = False
    limit: int = 20
    cursor: Optional[str] = None
    q: Optional[str] = None
    date_from: Optional[datetime] = None
    date_to: Optional[datetime] = None
    #: True = only posts with finished uploads, False = only posts without.
    has_media: Optional[bool] = None
    created_via: Optional[str] = None
    #: Posts that answer a received reply (``reply_to_platform_post_id`` set).
    #: Off by default: a reply lives beside what it answers on the Data page,
    #: never in the web's Drafts / Scheduled / Archived tabs or the calendar.
    #: MCP ``list_drafts`` / ``list_scheduled`` pass True — ``answer_replies``
    #: promises "``list_scheduled`` shows it".
    include_replies: bool = False
    #: Newest made first (``created_at``) instead of by ``event_date``: MCP
    #: ``list_drafts`` over drafts, where a planned date is not how new a draft is.
    by_created: bool = False
    #: Only posts carrying this label (``services/post_labels.carries_label``).
    label_id: Optional[uuid.UUID] = None
    label_ids: list[uuid.UUID] = Field(default_factory=list)
    #: With ``status=scheduled``: only posts with a delivery still to go out
    #: (``waiting``) or a live failure (``failed``) — the web's Scheduled and
    #: Failed tabs (``services/posts/delivery_tabs.py``). None: every scheduled post.
    delivery: Optional[Literal["waiting", "failed"]] = None
