"""Post schemas for request/response validation."""

import uuid
from datetime import datetime
from enum import Enum
from typing import Annotated, Literal, Optional, get_args

from pydantic import BaseModel, ConfigDict, Field, WithJsonSchema, field_validator

from app.schemas.auto_plug import AutoPlugFields, AutoPlugInput
from app.schemas.media_swap import MediaSwap
from app.schemas.mcp_activity import McpClientKind
from app.schemas.post_delivery import (
    DeliveryPlanResponse as DeliveryPlanResponse, DeliveryPlansResponse as DeliveryPlansResponse,
    FailedDeliveryResponse,
    PlannedPartResponse as PlannedPartResponse, PostListFilters as PostListFilters,
    PublicationPriceResponse,
    PublishedDeliveryResponse as PublishedDeliveryResponse, ReplyTargetResponse as ReplyTargetResponse,
    PublishingDeliveryResponse,
)
from app.schemas.post_label import PostLabelResponse
from app.schemas.post_media import PostMediaResponse
from app.schemas.post_review import ClientReviewSummary
from app.schemas.storable_text import StorableTextModel
from app.services.networks.settings_models import (
    BlueskyReplyGate,
    BlueskyReplyRule,
    FacebookPostType,
    GoogleBusinessPostType,
    InstagramPostType,
    InstagramTrialReel,
    MastodonVisibility,
    SnapchatLocale,
    SnapchatPostType,
    SnapchatStoryDuration,
    TikTokPostMode,
    TikTokPostType,
    TikTokPrivacy,
    ThreadsReplyControl,
    XReplySettings,
    YouTubeCategory,
    YouTubePrivacy,
)


def _network_value(values) -> object:
    """A network setting's value on the REQUEST: any string, documented as the
    network's own choices. The value is checked by the account's network model
    at save (``post_variants.merge_platform_settings``), which refuses it with
    the ``network_settings_invalid`` envelope (code, platform, per-field error
    codes) — a request-level Literal answered a bare 422 for the same mistake."""
    return Annotated[str, WithJsonSchema({"enum": list(get_args(values)), "type": "string"})]


XReplySettingsValue = _network_value(XReplySettings)
ThreadsReplyControlValue = _network_value(ThreadsReplyControl)
BlueskyReplyGateValue = _network_value(BlueskyReplyGate)
BlueskyReplyRuleValue = _network_value(BlueskyReplyRule)
TikTokPostModeValue = _network_value(TikTokPostMode)
TikTokPrivacyValue = _network_value(TikTokPrivacy)
MastodonVisibilityValue = _network_value(MastodonVisibility)
YouTubePrivacyValue = _network_value(YouTubePrivacy)
YouTubeCategoryValue = _network_value(YouTubeCategory)
SnapchatStoryDurationValue = _network_value(SnapchatStoryDuration)
SnapchatLocaleValue = _network_value(SnapchatLocale)
InstagramTrialReelValue = _network_value(InstagramTrialReel)
PostTypeValue = Annotated[str, WithJsonSchema({
    "enum": list(dict.fromkeys((*get_args(InstagramPostType), *get_args(FacebookPostType), *get_args(TikTokPostType),
                                *get_args(GoogleBusinessPostType), *get_args(SnapchatPostType)))),
    "type": "string",
})]


def normalize_topic_tag(v: object) -> object:
    # A non-string (a number, NaN, a bool) goes on untouched so the str field
    # refuses it with a 422, never a 500 on .strip().
    if not isinstance(v, str):
        return v
    v = v.strip()
    if not v:
        return None
    if len(v) > 50:
        raise ValueError("Topic tag must be 50 characters or less")
    if "." in v or "&" in v:
        raise ValueError("Topic tag cannot contain '.' or '&'")
    return v


def normalize_community_id(v: object) -> object:
    # A non-string (a number, NaN, a bool) goes on untouched so the str field
    # refuses it with a 422, never a 500 on .strip().
    if not isinstance(v, str):
        return v
    v = v.strip()
    if not v:
        return None
    if len(v) > 50:
        raise ValueError("Community ID must be 50 characters or less")
    return v


#: The longest wait between two parts (and before the first comment or the
#: finisher): 2 hours, the column CHECKs.
MAX_PART_DELAY_SECONDS = 7200
#: The shortest real wait: the continuation scanner runs every 30 s.
MIN_PART_DELAY_SECONDS = 60
#: A first comment's hard ceiling before any account's own limit applies — the
#: longest text any network takes (X Premium); ``services/posts/comment.py``
#: checks each account's own limit through the network registry.
MAX_FIRST_COMMENT_CHARS = 25000


def normalize_delay_seconds(v: Optional[int]) -> Optional[int]:
    """A part's wait: ``None``/0 = straight after the previous part, else
    1 minute .. 2 hours (the column CHECKs)."""
    if v is None or v == 0:
        return None
    if not isinstance(v, (int, float)):
        # A raw string or list: a 422, never a TypeError's 500.
        raise ValueError("A delay must be a number of seconds")
    if not MIN_PART_DELAY_SECONDS <= v <= MAX_PART_DELAY_SECONDS:
        raise ValueError("A delay must be between 1 minute and 2 hours")
    return v


class PostStatus(str, Enum):
    """Status of a post."""

    draft = "draft"
    scheduled = "scheduled"
    archived = "archived"


class PartInput(BaseModel):
    """One part of a thread on create/update.

    ``id`` is the existing segment id for parts 2..N (omitted for part 1 and for
    newly-added parts). ``media_ids`` are the post's already-uploaded media that
    belong to this part — saving re-homes each listed media onto this part.
    """

    id: Optional[uuid.UUID] = None
    content: str = ""
    media_ids: list[uuid.UUID] = []
    # Wait after the previous part went out before this one is sent (parts
    # 2..N; ignored on part 1). Omitted: an existing part keeps its delay;
    # null/0: straight after the previous part.
    delay_seconds: Optional[int] = None

    @field_validator("delay_seconds", mode="before")
    @classmethod
    def validate_delay_seconds(cls, v: Optional[int]) -> Optional[int]:
        return normalize_delay_seconds(v)


class ConnectionPartInput(BaseModel):
    """One text-only part in an account-specific multipart version.

    Media stays attached to the canonical part at the same position. Account
    versions can change text/shape without duplicating uploaded files.
    """

    content: str = ""


class ConnectionPlatformSettingsInput(BaseModel):
    """Platform-only settings for one delivery account.

    All fields are optional so update requests can change one setting without
    overwriting the others. Explicit ``null`` clears topic/community values.
    """

    topic_tag: Optional[str] = None
    community_id: Optional[str] = None
    share_with_followers: Optional[bool] = None
    is_ghost: Optional[bool] = None
    # Who may reply / quote (first part only). Each network's model in
    # ``services/networks/settings_models.py`` declares and validates these; a
    # key of another network is dropped for the account (``merge_platform_settings``).
    # The request takes any string; the save refuses a wrong one as
    # ``network_settings_invalid`` (``_network_value``).
    reply_settings: Optional[XReplySettingsValue] = None
    reply_control: Optional[ThreadsReplyControlValue] = None
    reply_gate: Optional[BlueskyReplyGateValue] = None
    reply_allow: Optional[list[BlueskyReplyRuleValue]] = Field(default=None, max_length=3)
    allow_quotes: Optional[bool] = None
    # Instagram and Facebook: the kind of post, Instagram's collaborators,
    # whether its reel also shows in the feed and whether it is a trial reel
    # (``InstagramSettings``, ``FacebookSettings``); delivery reads them as stored.
    post_type: Optional[PostTypeValue] = None
    collaborators: Optional[list[str]] = Field(default=None, max_length=3)
    share_to_feed: Optional[bool] = None
    trial_reel: Optional[InstagramTrialReelValue] = None
    post_mode: Optional[TikTokPostModeValue] = None
    privacy_level: Optional[TikTokPrivacyValue] = None
    allow_comment: Optional[bool] = None
    allow_duet: Optional[bool] = None
    allow_stitch: Optional[bool] = None
    brand_organic_toggle: Optional[bool] = None
    brand_content_toggle: Optional[bool] = None
    is_aigc: Optional[bool] = None
    photo_title: Optional[str] = None
    photo_cover_index: Optional[int] = None
    video_cover_timestamp_ms: Optional[int] = None
    # Pinterest (``PinterestSettings``): the board a Pin goes to, its title and destination link.
    board_id: Optional[str] = None
    title: Optional[str] = None
    link: Optional[str] = None
    # Google Business Profile (``GoogleBusinessSettings``): its button, and an
    # event's or offer's title, dates (``YYYY-MM-DDTHH:MM``, the location's time) and terms.
    call_to_action: Optional[str] = None
    call_to_action_url: Optional[str] = None
    event_title: Optional[str] = None
    event_start: Optional[str] = None
    event_end: Optional[str] = None
    offer_coupon_code: Optional[str] = None
    offer_redeem_url: Optional[str] = None
    offer_terms: Optional[str] = None
    # Snapchat (``SnapchatSettings``; ``title`` and ``link`` above): how long a Story
    # stays up, and a Spotlight's language and country.
    story_duration: Optional[SnapchatStoryDurationValue] = None
    locale: Optional[SnapchatLocaleValue] = None
    # Mastodon: who sees each part, and its content warning (``MastodonSettings``).
    visibility: Optional[MastodonVisibilityValue] = None
    spoiler_text: Optional[str] = Field(default=None, max_length=500)
    # Telegram (``TelegramSettings``): send silently, no link preview, no forwarding or saving.
    silent: Optional[bool] = None
    disable_link_preview: Optional[bool] = None
    protect_content: Optional[bool] = None
    # Discord (``DiscordSettings``; ``silent`` and ``disable_link_preview`` above): the server's channel.
    channel_id: Optional[str] = None
    # YouTube (``YouTubeSettings``; its title is ``title`` above): who sees the
    # video, its audience and paid-promotion declarations, tags, category, and
    # whether subscribers are notified, and its cover (a library file's id).
    privacy_status: Optional[YouTubePrivacyValue] = None
    made_for_kids: Optional[bool] = None
    has_paid_product_placement: Optional[bool] = None
    tags: Optional[list[str]] = None
    category_id: Optional[YouTubeCategoryValue] = None
    notify_subscribers: Optional[bool] = None
    thumbnail_media_id: Optional[str] = None

    @field_validator("topic_tag", mode="before")
    @classmethod
    def validate_topic_tag(cls, v: Optional[str]) -> Optional[str]:
        return normalize_topic_tag(v)

    @field_validator("community_id", mode="before")
    @classmethod
    def validate_community_id(cls, v: Optional[str]) -> Optional[str]:
        return normalize_community_id(v)


class SegmentResponse(BaseModel):
    """A thread part (2..N) in a post response, with its own media."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    content: str
    media: list[PostMediaResponse] = []
    # Seconds after the previous part before this one goes out; null = straight after.
    delay_seconds: Optional[int] = None


class CreatePostRequest(StorableTextModel, AutoPlugInput):
    """Schema for creating a post manually.

    For a thread, send the full ordered parts in `parts` (part 1 first).
    `content` is still required for backward compatibility and should equal
    `parts[0]`; when `parts` has 2+ entries the post becomes a thread.
    """

    content: str
    parts: Optional[list[PartInput]] = None
    model: Optional[str] = None
    social_connection_id: Optional[uuid.UUID] = None
    topic_tag: Optional[str] = None
    community_id: Optional[str] = None
    share_with_followers: bool = True
    is_ghost: bool = False
    # When omitted the backend falls back to the column server default (now()).
    event_date: Optional[datetime] = None
    # Per-account single-post copy. Null/blank/equal-to-canonical values inherit
    # ``content`` and are not stored. The route validates account ownership.
    connection_content_overrides: dict[uuid.UUID, Optional[str]] = Field(
        default_factory=dict, max_length=20
    )
    connection_parts_overrides: dict[
        uuid.UUID, Optional[list[ConnectionPartInput]]
    ] = Field(default_factory=dict, max_length=20)
    connection_platform_settings: dict[
        uuid.UUID, ConnectionPlatformSettingsInput
    ] = Field(default_factory=dict, max_length=20)
    # The first comment: a reply to part 1, sent after the last part (or
    # ``first_comment_delay_seconds`` after it). Blank = none.
    first_comment: Optional[str] = Field(default=None, max_length=MAX_FIRST_COMMENT_CHARS)
    first_comment_delay_seconds: Optional[int] = None
    # One account's own first comment: a string ("" = no comment on that
    # account); null or a value equal to ``first_comment`` inherits it.
    connection_comment_overrides: dict[uuid.UUID, Optional[str]] = Field(
        default_factory=dict, max_length=20
    )
    # Every account the draft is for (the web's account selection). Each one
    # but the primary is marked in its settings entry (``post_variants.TARGET_KEY``),
    # so a reopened draft selects them all. Omitted: no marker written.
    target_connection_ids: Optional[list[uuid.UUID]] = Field(default=None, max_length=20)

    @field_validator("topic_tag", mode="before")
    @classmethod
    def validate_topic_tag(cls, v: Optional[str]) -> Optional[str]:
        return normalize_topic_tag(v)

    @field_validator("community_id", mode="before")
    @classmethod
    def validate_community_id(cls, v: Optional[str]) -> Optional[str]:
        return normalize_community_id(v)

    @field_validator("first_comment_delay_seconds", mode="before")
    @classmethod
    def validate_first_comment_delay(cls, v: Optional[int]) -> Optional[int]:
        return normalize_delay_seconds(v)


class CreatePostFromSessionRequest(BaseModel):
    """Schema for creating a post from a session post."""

    session_id: str
    post_id: str


class UpdatePostRequest(StorableTextModel, AutoPlugInput):
    """Schema for updating post content.

    Only fields explicitly set in the request body are applied. Use
    `model_fields_set` on the route to distinguish "not provided" from
    "set to null".
    """

    content: Optional[str] = None
    parts: Optional[list[PartInput]] = None
    # UUID, not str: every sibling schema declares it as a UUID, and the str form meant
    # a malformed id reached `UUID(...)` inside the handler as a 500 instead of a 422.
    social_connection_id: Optional[uuid.UUID] = None
    topic_tag: Optional[str] = None
    community_id: Optional[str] = None
    share_with_followers: Optional[bool] = None
    is_ghost: Optional[bool] = None
    event_date: Optional[datetime] = None
    # Only supplied keys are changed; null removes an existing override.
    connection_content_overrides: Optional[dict[uuid.UUID, Optional[str]]] = Field(
        default=None, max_length=20
    )
    connection_parts_overrides: Optional[
        dict[uuid.UUID, Optional[list[ConnectionPartInput]]]
    ] = Field(default=None, max_length=20)
    connection_platform_settings: Optional[
        dict[uuid.UUID, ConnectionPlatformSettingsInput]
    ] = Field(default=None, max_length=20)
    # Supplied fields only: a null or blank ``first_comment`` removes it.
    first_comment: Optional[str] = Field(default=None, max_length=MAX_FIRST_COMMENT_CHARS)
    first_comment_delay_seconds: Optional[int] = None
    # Only supplied keys change; null removes that account's own comment.
    connection_comment_overrides: Optional[dict[uuid.UUID, Optional[str]]] = Field(
        default=None, max_length=20
    )
    # Replaces the draft's account markers: each listed account but the
    # primary is marked, every other entry loses its marker (its version and
    # settings stay). ``[]`` = no account beyond the primary.
    target_connection_ids: Optional[list[uuid.UUID]] = Field(default=None, max_length=20)
    # Apply only while the post still has this status, else 409
    # ``post_status_changed`` (a calendar card acting on what it read).
    expect_status: Optional[PostStatus] = None
    # And only while its timeline date is still this one (a calendar draft's
    # move or Undo), else the same 409.
    expect_event_date: Optional[datetime] = None
    # And only while the post's ``edit_version`` (``PostResponse``) is still the
    # one the caller edited from, else 409 ``post_changed``: a stale tab's save.
    expect_edit_version: Optional[str] = Field(default=None, max_length=64)
    # Pictures that take an attachment's place with this save: the image put on a
    # background, or back off it (``posts/media_swap``). A file on no part of the
    # post any more is refused whole (409 ``media_swap_gone``).
    media_swaps: Optional[list[MediaSwap]] = Field(default=None, max_length=80)

    @field_validator("topic_tag", mode="before")
    @classmethod
    def validate_topic_tag(cls, v: Optional[str]) -> Optional[str]:
        return normalize_topic_tag(v)

    @field_validator("community_id", mode="before")
    @classmethod
    def validate_community_id(cls, v: Optional[str]) -> Optional[str]:
        return normalize_community_id(v)

    @field_validator("first_comment_delay_seconds", mode="before")
    @classmethod
    def validate_first_comment_delay(cls, v: Optional[int]) -> Optional[int]:
        return normalize_delay_seconds(v)


class UnschedulePostRequest(BaseModel):
    """What the caller confirmed: ``expect_delivery_ids`` are the rows it read
    as dropped (every one not kept). Any other set under the locks → 409
    ``delivery_changed`` (a sibling scheduled or claimed since the read)."""

    expect_delivery_ids: Optional[list[uuid.UUID]] = Field(default=None, max_length=50)


class UpdatePostStatusRequest(BaseModel):
    """Schema for changing post status."""

    status: PostStatus
    # Apply only while the post still has this status, else 409
    # ``post_status_changed`` (a calendar draft card's Archive).
    expect_status: Optional[PostStatus] = None


class ClearArchiveQuery(BaseModel):
    """What ``DELETE /api/posts`` may be asked: the whole Archive, nothing narrower or else.

    A parameter it does not know is refused, never ignored: a clear asked for with a
    search, an account or a date it cannot apply would delete posts the caller never saw.
    """

    model_config = ConfigDict(extra="forbid")

    status: Literal["archived"]


class PostResponse(AutoPlugFields):
    """Schema for a single post response."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    content: str
    publication_prices: list[PublicationPriceResponse] = []
    segments: list[SegmentResponse] = []
    is_thread: bool = False
    status: str
    model: Optional[str] = None
    social_connection_id: Optional[uuid.UUID] = None
    social_connection_platform: Optional[str] = None
    social_connection_username: Optional[str] = None
    # The account's name: the label where it has no @handle (a Telegram chat
    # without a public username).
    social_connection_display_name: Optional[str] = None
    social_connection_avatar_url: Optional[str] = None
    topic_tag: Optional[str] = None
    community_id: Optional[str] = None
    share_with_followers: bool = True
    is_ghost: bool = False
    per_connection_settings: dict = {}
    media: list[PostMediaResponse] = []
    # The first comment (a reply to part 1) and its wait after the last part;
    # an account's own one is ``per_connection_settings[id].comment_override``.
    first_comment: Optional[str] = None
    first_comment_delay_seconds: Optional[int] = None
    created_at: datetime
    updated_at: datetime
    event_date: datetime
    # A fingerprint of what a save writes (text, versions, comments, settings);
    # a save sends it back as ``expect_edit_version`` to refuse a stale tab.
    edit_version: Optional[str] = None
    # Write provenance: web | chat | duplicate | session | mcp. NULL on older
    # posts — the FE must treat it as "unknown", not "web".
    created_via: Optional[str] = None
    # WHO wrote it through ``mcp_grant_id``, beside ``created_via``: an AI app
    # (``ai_app``, label = the DCR client's self-declared ``client_name``, e.g.
    # "Claude Code (postory-local)") or an API key (label = the
    # key's name). The FE words the kind per locale ("API key · n8n"). NULL for a
    # post with no grant, or whose grant is gone; the label also when the AI
    # app's registration is gone — the FE then says "AI app".
    mcp_client_kind: Optional[McpClientKind] = None
    mcp_client_label: Optional[str] = None
    # Where this post has actually gone out: the distinct accounts with a
    # published schedule row or a successful direct publish, oldest first. Lets
    # a settled (archived / restored) post keep reading as the multi-account
    # post it was, instead of collapsing to the arbitrary primary connection.
    delivered_connection_ids: list[uuid.UUID] = []
    # The accounts a Publish now of this post is still out to (a thread waiting on
    # its next part too): the card offers no Post to or Edit & Schedule meanwhile —
    # the server refuses a second copy (409, ``publish.claims``).
    publishing_connection_ids: list[uuid.UUID] = []
    # Those deliveries themselves, each with its thread's wait between parts: set on
    # the posts list alone (``delivery_tabs.load_publishing_deliveries``).
    publishing_deliveries: list[PublishingDeliveryResponse] = []
    # The accounts it went to directly (a Publish now) whose every such copy
    # Postory deleted from its platform: the composer says so on their channel.
    platform_deleted_connection_ids: list[uuid.UUID] = []
    # When the post last went out (its latest published delivery): set only on
    # the posts list's ``status=published`` page, which sorts by it; null elsewhere.
    published_at: Optional[datetime] = None
    # The day the post goes out, the ``status=all`` page's sort and day key: its
    # latest delivery, its next pending one, or a draft's event_date
    # (``services/posts/listing._all_list_at``); null on every other page.
    list_at: Optional[datetime] = None
    # Each copy that went out, newest first: set only on the ``status=published``
    # page (``services/posts/published.load_published_deliveries``), empty elsewhere.
    published_deliveries: list[PublishedDeliveryResponse] = []
    # Each failed Publish now of the post still waiting on the user, newest first:
    # set on the ``status=scheduled&delivery=failed`` page (the Failed tab), the
    # ``draft`` and the ``all`` pages (``services/posts/listing``,
    # ``delivery_tabs.load_failed_deliveries``), empty elsewhere.
    failed_deliveries: list[FailedDeliveryResponse] = []
    # The received reply this post answers, or null for an ordinary post —
    # which is nearly all of them. Read-only here: there is no web way to SET a
    # reply target yet.
    reply_to: Optional[ReplyTargetResponse] = None
    # The user's labels on this post, by name.
    labels: list[PostLabelResponse] = []
    # The latest client review of the draft, or null when none was asked.
    client_review: Optional[ClientReviewSummary] = None


class PaginatedPostsResponse(BaseModel):
    """Schema for paginated posts list response."""

    posts: list[PostResponse]
    next_cursor: Optional[str] = None
    has_more: bool = False
