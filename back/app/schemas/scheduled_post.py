import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.mcp_activity import McpClientKind
from app.schemas.post import ReplyTargetResponse
from app.schemas.post_delivery import NextPartResponse
from app.schemas.post_label import PostLabelResponse
from app.schemas.post_review import ClientReviewSummary


#: The far bound of a stored time. Past year 9999 a row loads in no read (a 500 on
#: the whole list); a bound this far below it leaves every later sum — a pacing
#: window, a repeat's offset, a local zone — room, with no margin to keep per site.
LATEST_SCHEDULED_AT = datetime(9000, 1, 1, tzinfo=timezone.utc)


def storable_instant(v: datetime, name: str) -> datetime:
    """``v`` (aware) back unchanged when it falls before ``LATEST_SCHEDULED_AT``;
    an offset can push a time past year 9999 too (``9999-12-31T23:59:59-14:00``).
    A ValueError here is the API's 422."""
    try:
        far = v.astimezone(timezone.utc) >= LATEST_SCHEDULED_AT
    except (OverflowError, ValueError):
        far = True
    if far:
        raise ValueError(f"{name} is outside the supported date range")
    return v


def _future_scheduled_at(v: object) -> Optional[datetime]:
    """A before-validator's check of ``scheduled_at``: None, or an aware future
    datetime (ISO 8601 string or datetime). Anything else (a number, bool, list,
    object, NaN) is refused here, never handed to Pydantic's lax datetime parse,
    which would read 5 as a 1970 epoch time past the timezone and future checks."""
    if v is None:
        return None
    if isinstance(v, str):
        v = datetime.fromisoformat(v)
    if not isinstance(v, datetime):
        raise ValueError("scheduled_at must be an ISO 8601 date-time with a timezone")
    if v.tzinfo is None:
        raise ValueError("scheduled_at must include timezone info")
    storable_instant(v, "scheduled_at")
    if v <= datetime.now(timezone.utc):
        raise ValueError("scheduled_at must be in the future")
    return v


class ScheduledPostStatus(str, Enum):
    pending = "pending"
    publishing = "publishing"
    published = "published"
    failed = "failed"
    cancelled = "cancelled"
    # A reminder the user gave up on: past due and explicitly skipped, never published.
    skipped = "skipped"
    # A reminder-mode post whose time passed and whose nudge was sent. Still active
    # (the user must publish or skip it) — behaves like 'pending' everywhere except
    # it reads as "Reminded" and is excluded from the Scheduled-tab badge count.
    reminded = "reminded"


class ScheduleEntry(BaseModel):
    """One account and when: a time, or ``when: "next_slot"`` — the account's
    next free posting slot (``services/publish/queue.py``)."""
    social_connection_id: uuid.UUID
    scheduled_at: Optional[datetime] = None
    when: Optional[Literal["next_slot"]] = None

    @model_validator(mode="after")
    def time_or_next_slot(self):
        if (self.scheduled_at is None) == (self.when is None):
            raise ValueError("Give scheduled_at or when='next_slot', not both")
        return self

    @field_validator("scheduled_at", mode="before")
    @classmethod
    def must_be_future(cls, v: Optional[datetime]) -> Optional[datetime]:
        return _future_scheduled_at(v)


class CreateScheduledPostsRequest(BaseModel):
    """Schedule a post to one or more accounts."""
    post_id: uuid.UUID
    # Bound the batch to prevent abuse / accidental fan-out.
    entries: list[ScheduleEntry] = Field(..., min_length=1, max_length=20)
    # Publish behavior for every entry in this request.
    # 'auto' = auto-publish at scheduled_at; 'reminder' = remind only, publish on demand.
    mode: Literal["auto", "reminder"] = "auto"
    # Where in the UI the schedule was initiated from. Optional; analytics only.
    source: Optional[str] = None


class UpdateScheduledPostRequest(BaseModel):
    """Reschedule, cancel, or switch the publish mode of a scheduled post."""
    scheduled_at: Optional[datetime] = None
    status: Optional[ScheduledPostStatus] = None
    # Switch between auto-publish and reminder-only. Only honored while the row
    # is still modifiable (pending/failed/cancelled); see the route handler.
    mode: Optional[Literal["auto", "reminder"]] = None
    # With status 'cancelled' only: once no other delivery of the post is still
    # live or already out, the post goes back to Drafts (the MCP cancel's
    # outcome, `services/publish/cancel.py`). The planner's "Cancel send" on an
    # AI app's approved delivery sends it; every other web
    # cancel leaves it off and the post stays in Scheduled with its chip.
    return_to_draft: bool = False
    # The caller's read of the row, checked under its delivery lock: 409
    # `delivery_changed` unless it still holds (every calendar move, Retry, Undo).
    expect_status: Optional[ScheduledPostStatus] = None
    expect_scheduled_at: Optional[datetime] = None
    # A time-only gesture (the calendar): 409 `approved_copy_review` rather
    # than re-arm a row and release the copy approved in an AI app.
    keep_approved_copy: bool = False

    @model_validator(mode="after")
    def return_to_draft_only_with_a_cancel(self):
        if self.return_to_draft and (
            self.status is not ScheduledPostStatus.cancelled
            or self.scheduled_at is not None
            or self.mode is not None
        ):
            raise ValueError(
                "return_to_draft goes only with status 'cancelled' and nothing else"
            )
        return self

    @field_validator("expect_scheduled_at")
    @classmethod
    def expected_time_is_an_instant(cls, v: Optional[datetime]) -> Optional[datetime]:
        if v is not None and v.tzinfo is None:
            raise ValueError("expect_scheduled_at must include timezone info")
        return v

    @field_validator("scheduled_at", mode="before")
    @classmethod
    def must_be_future_if_set(cls, v: Optional[datetime]) -> Optional[datetime]:
        return _future_scheduled_at(v)


class DeliveryPlanCreateEntry(ScheduleEntry):
    """A new destination in an atomic delivery-plan edit."""

    mode: Literal["auto", "reminder"] = "auto"


class DeliveryPlanUpdateEntry(BaseModel):
    """Changes to one existing scheduled-post row."""

    scheduled_post_id: uuid.UUID
    scheduled_at: Optional[datetime] = None
    mode: Optional[Literal["auto", "reminder"]] = None
    # The caller's read of the row, checked under the plan's locks: any entry
    # that no longer holds refuses the whole plan (409 `delivery_changed`).
    expect_status: Optional[ScheduledPostStatus] = None
    expect_scheduled_at: Optional[datetime] = None

    _future_time = field_validator("scheduled_at", mode="before")(
        UpdateScheduledPostRequest.must_be_future_if_set.__func__
    )
    _expected_instant = field_validator("expect_scheduled_at")(
        UpdateScheduledPostRequest.expected_time_is_an_instant.__func__
    )

    @model_validator(mode="after")
    def must_change_something(self):
        if self.scheduled_at is None and self.mode is None:
            raise ValueError("An update must change scheduled_at or mode")
        return self


class DeliveryPlanRemoveExpectation(BaseModel):
    """The caller's read of one row it removes (an id in ``remove_ids``)."""

    scheduled_post_id: uuid.UUID
    expect_status: Optional[ScheduledPostStatus] = None
    expect_scheduled_at: Optional[datetime] = None

    _expected_instant = field_validator("expect_scheduled_at")(
        UpdateScheduledPostRequest.expected_time_is_an_instant.__func__
    )


class UpdateDeliveryPlanRequest(BaseModel):
    """Apply create/update/remove schedule operations in one transaction."""

    create: list[DeliveryPlanCreateEntry] = Field(default_factory=list, max_length=20)
    update: list[DeliveryPlanUpdateEntry] = Field(default_factory=list, max_length=20)
    remove_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    # Optional, beside ``remove_ids`` (which still alone removes): the caller's
    # read of rows it removes, checked under the plan's locks like an update's
    # (409 `delivery_changed`, nothing applied). Each id must be in remove_ids.
    expect_removed: list[DeliveryPlanRemoveExpectation] = Field(
        default_factory=list, max_length=20
    )
    source: Optional[str] = None
    # A time-only gesture (the calendar): 409 `approved_copy_review` rather
    # than re-arm a row and release the copy approved in an AI app.
    keep_approved_copy: bool = False
    # A move of one card (the Studio Plan): 409 `delivery_changed`, nothing applied,
    # when another live delivery of the post sits at the time an update moves from
    # and the plan does not name it. The calendar moves part of a group: not sent.
    expect_whole_group: bool = False

    @model_validator(mode="after")
    def must_contain_operations(self):
        if not self.create and not self.update and not self.remove_ids:
            raise ValueError("The delivery plan does not contain any changes")
        return self

    @model_validator(mode="after")
    def expectations_name_removals(self):
        ids = [entry.scheduled_post_id for entry in self.expect_removed]
        if len(set(ids)) != len(ids):
            raise ValueError("expect_removed names the same delivery more than once")
        if set(ids).difference(self.remove_ids):
            raise ValueError("Every expect_removed delivery must also be in remove_ids")
        return self


class ReArmConnectionRequest(BaseModel):
    """Queue every failed delivery on one account again (after a reconnect)."""

    connection_id: uuid.UUID


class ApprovedDeliveryPart(BaseModel):
    """One part of the copy the user approved, in send order."""

    content: str
    #: Ids of the attachments frozen with this part.
    media_ids: list[str] = []
    #: Those attachments themselves, in that order (the same shape as
    #: ``post_media``), read by id: one removed from the draft since the
    #: approval still goes out, so it still shows. An id no longer stored is
    #: absent (the publish then fails ``media_unavailable``).
    media: list = []


class ApprovedDelivery(BaseModel):
    """What a FROZEN delivery will actually send, whatever the draft says now.

    Present only on a row whose copy was confirmed BEFORE it was queued — today
    that is the MCP preview handshake, where the user approved this exact text
    and audience (``scheduled_posts.parts_confirmed_at``). The publisher sends
    this snapshot and ignores the live draft (``tasks/publisher/parts.py``
    ``resolve_scheduled_parts``), so the API has to say so or the calendar shows
    one thing and the account receives another.

    ``null`` on every web-created row — there the live draft IS authoritative
    and the ``post_*`` fields above already answer the question.
    """

    #: When the user approved it. Its presence is the "this row is frozen" flag.
    confirmed_at: datetime
    parts: list[ApprovedDeliveryPart] = []
    #: Part 1's text, so a caller that only renders a preview needs no indexing.
    content: Optional[str] = None
    is_thread: bool = False
    #: The approved audience. ``confirmed_settings`` carries community_id and
    #: share_with_followers only; the publisher fills the other two with these
    #: same defaults (``tasks/publisher/scheduled.py``), so they are mirrored
    #: rather than guessed.
    topic_tag: Optional[str] = None
    community_id: Optional[str] = None
    share_with_followers: bool = True
    is_ghost: bool = False
    #: The row's ``created_via`` — "mcp" today.
    source: Optional[str] = None
    #: Who approved it through the row's grant: an AI app (label = its
    #: registered name) or an API key (label = the key's name;
    #: ``services/mcp_client_names``). ``null`` when the grant is gone, the label
    #: also when the AI app's DCR client row is — the UI then says "an AI app"
    #: instead of naming one it cannot prove.
    client_kind: Optional[McpClientKind] = None
    client_label: Optional[str] = None


class ScheduledPostResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    post_id: uuid.UUID
    social_connection_id: uuid.UUID
    user_id: uuid.UUID
    scheduled_at: datetime
    status: str
    mode: str = "auto"
    retry_count: int
    #: Why a failed row failed (``services/publish_failure_codes``); the web
    #: app words it. The raw ``last_error`` is never sent (signal 7fbed5).
    failure_code: Optional[str] = None
    #: Why the platform refused the media, beside ``client_error``
    #: (``publish_failure_codes.MEDIA_REASONS``); None when unknown.
    media_reason: Optional[str] = None
    published_at: Optional[datetime] = None
    platform_post_id: Optional[str] = None
    platform_post_url: Optional[str] = None
    next_retry_at: Optional[datetime] = None
    cancel_requested_at: Optional[datetime] = None
    # Per-part platform ids for thread reply chains (part 1 first).
    platform_post_ids: list[str] = []
    published_part_count: int = 0
    #: A ``publishing`` delivery the network takes over several runs (a YouTube
    #: or TikTok upload, ``async_delivery.stage``): ``uploading``, ``processing``,
    #: or waiting for the network's ``daily_limit`` or the account's
    #: ``account_limit``. None otherwise — as Publish now's ``PublishTaskStatus``.
    delivery_stage: Optional[Literal["uploading", "processing", "daily_limit", "account_limit"]] = None
    #: A ``publishing`` thread part-way out, its next part waiting for its delay
    #: (``publish/waiting.next_part``). None otherwise.
    next_part: Optional[NextPartResponse] = None
    #: A published delivery's note for its owner (``async_delivery.note``):
    #: ``thumbnail_refused`` — YouTube kept the video but not its cover. None otherwise.
    delivery_note: Optional[Literal["thumbnail_refused"]] = None
    created_at: datetime
    updated_at: datetime
    # Joined fields
    post_content: Optional[str] = None
    # All ordered parts of the post (single posts have one entry).
    post_parts: list[str] = []
    is_thread: bool = False
    post_topic_tag: Optional[str] = None
    post_community_id: Optional[str] = None
    post_share_with_followers: bool = True
    post_is_ghost: bool = False
    # Part-1 media only (kept for backward compat).
    post_media: list = []
    # Full ordered per-part structure for threads: [{content, media: [...]}, ...]
    # (part 1 first). Empty for single posts.
    post_segments: list = []
    social_connection_platform: Optional[str] = None
    social_connection_username: Optional[str] = None
    # The account's name: the label where it has no @handle (a Telegram chat
    # without a public username).
    social_connection_display_name: Optional[str] = None
    social_connection_avatar_url: Optional[str] = None
    # Write provenance: web | chat | duplicate | session | mcp. NULL on rows
    # written before the column existed and on any writer not stamping it.
    created_via: Optional[str] = None
    # The frozen copy + audience this row will actually send, or null when the
    # live draft above is what goes out (every web-created row). Additive: a
    # non-frozen row serialises exactly as it did before this field existed.
    approved_delivery: Optional[ApprovedDelivery] = None
    # The received reply the post behind this delivery answers, or null — which
    # is nearly every row. The SAME object ``PostResponse.reply_to`` carries, off
    # the post's own snapshot columns: the calendar builds its cards from these
    # rows and would otherwise offer "Publish now" on a reply with nothing saying
    # it answers anyone. Additive: a non-reply row is unchanged but for the key.
    reply_to: Optional[ReplyTargetResponse] = None
    # Who wrote an agent row (``created_via`` mcp / api): the grant's kind
    # and name, for the calendar's source badge ("via API key · n8n"). Null on
    # a web row and when the grant no longer resolves.
    client_kind: Optional[McpClientKind] = None
    client_label: Optional[str] = None
    # Who wrote the POST behind this delivery, which the calendar card names: the
    # user may have scheduled what the agent or an AI app wrote. One unit; null on
    # a post from before provenance was kept.
    post_created_via: Optional[str] = None
    post_client_kind: Optional[McpClientKind] = None
    post_client_label: Optional[str] = None
    # The post's labels by name (``services/post_labels.labels_for_row``).
    labels: list[PostLabelResponse] = []
    # The delivery was deleted from its platform (its root part has a done
    # ``platform_deletions`` row): the calendar says so and drops the dead link.
    platform_deleted: bool = False
    # A failed delivery whose account got the post later — a later published
    # row or Publish now (``services/delivery_supersede``): history, not work,
    # so the web offers no Retry on it. False on every other row.
    superseded: bool = False
    # A TikTok upload (MEDIA_UPLOAD) delivered to the creator's TikTok inbox: published with no
    # public id or link (``tiktok_delivery.delivered_to_inbox``); the calendar says "Sent to your TikTok inbox".
    tiktok_inbox: bool = False
    video_cover_timestamp_ms: int | None = None
    # A TikTok photo delivery's cover photo (a ``post_media`` id; the list keeps the delivered order).
    photo_cover_media_id: Optional[str] = None
    # The post is a repeating series' origin (``services/posts/repeat.py``):
    # its interval and optional end; null on every other post and on a copy.
    repeat_interval: Optional[str] = None
    repeat_until: Optional[datetime] = None
    # The kind of post this delivery sends on a network with several
    # (Instagram post / carousel / reel / story, Facebook post / reel): the
    # calendar card's badge and preview frame. Null on a network with one kind.
    post_type: Optional[str] = None
    # The post's latest client review: the calendar card's
    # approval badge on a scheduled row too. Null when none was ever asked.
    client_review: Optional[ClientReviewSummary] = None


class ScheduledPostsListResponse(BaseModel):
    scheduled_posts: list[ScheduledPostResponse]
    total: int = 0
    limit: int = 0
    offset: int = 0


class PaceWarning(BaseModel):
    """An explicit time that breaks the account's posting pace — queued anyway.

    The web is warned where an AI app is refused (``schedule_when.pace_warning``):
    ``code`` is ``posting_too_often``, ``daily_post_limit`` or
    ``duplicate_content``; ``next_allowed_at`` the earliest time that passes.
    """

    social_connection_id: uuid.UUID
    scheduled_at: datetime
    code: Literal["posting_too_often", "daily_post_limit", "duplicate_content"]
    next_allowed_at: datetime


class CreateScheduledPostsResponse(ScheduledPostsListResponse):
    pace_warnings: list[PaceWarning] = Field(default_factory=list)
    #: Set when TikTok was asked beside other accounts: those were scheduled,
    #: and TikTok waits on the creator's confirmation at this page.
    tiktok_preview_url: Optional[str] = None


class ScheduledCountsResponse(BaseModel):
    """Rows that still need to go out or need attention, over posts that are
    still in the Scheduled tab. ``posts`` is the number of distinct posts with a
    pending, publishing or failed row: the Scheduled tab's badge."""

    pending: int = 0
    publishing: int = 0
    reminded: int = 0
    failed: int = 0
    posts: int = 0
    #: Distinct posts with a delivery still to go out (pending, publishing, a fired reminder): the list's Scheduled tab count.
    waiting_posts: int = 0
    #: Distinct posts with a live failed row or a live failed Publish now: the list's Failed tab count.
    failed_posts: int = 0


class DeliveryPlanMutationResponse(BaseModel):
    scheduled_posts: list[ScheduledPostResponse]
    removed_ids: list[uuid.UUID]
    pace_warnings: list[PaceWarning] = Field(default_factory=list)
    #: As ``CreateScheduledPostsResponse.tiktok_preview_url``: the plan went
    #: ahead without its TikTok delivery, which waits on this page.
    tiktok_preview_url: Optional[str] = None


class DeliveryStatsTotals(BaseModel):
    """The latest counts; ``views`` null on Bluesky (it has none)."""

    views: Optional[int] = None
    likes: int
    replies: int
    reposts: int
    quotes: int


class DeliveryStatsDay(BaseModel):
    """A day Postory read the post's counts (``post_metric_days``)."""

    date: str
    views: Optional[int] = None
    likes: Optional[int] = None
    replies: Optional[int] = None
    reposts: Optional[int] = None
    quotes: Optional[int] = None
    engagement: Optional[int] = None


class DeliveryStatsResponse(BaseModel):
    """``GET /api/v1/scheduled-posts/{id}/stats`` — the calendar's stats popover
    (``services/delivery_stats.py``). ``metrics_available`` false: no counts
    saved yet (or the row is not published)."""

    scheduled_post_id: str
    platform: Optional[str] = None
    views_available: bool
    metrics_available: bool
    totals: Optional[DeliveryStatsTotals] = None
    metrics_as_of: Optional[str] = None
    days: int
    daily: list[DeliveryStatsDay]
    history_since: Optional[str] = None
