"""Connector schemas for request/response validation."""

import uuid
from datetime import datetime
from typing import Any, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.creator_settings import MAX_INSTRUCTIONS_CHARS
from app.schemas.networks import ConnectionTextLimits
from app.services.networks.base import CapState


class ThreadsCallbackRequest(BaseModel):
    """Schema for Threads OAuth callback.

    ``state`` is required: an unknown, foreign or spent one is a 400 before the code is
    exchanged (see ``connectors._consume_threads_state``).
    """

    code: str
    state: str
    entry_point: Optional[str] = None


AuthVariant = Literal["instagram_login", "facebook_login"]


class ConnectorResponse(BaseModel):
    """Schema for a single connector status response."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    platform: str
    platform_user_id: Optional[str] = None
    platform_username: Optional[str] = None
    platform_display_name: Optional[str] = None
    platform_avatar_url: Optional[str] = None
    verified_type: Optional[str] = None
    # X only: Basic / Premium / PremiumPlus, "None" when free; null until read.
    subscription_type: Optional[str] = None
    bio: Optional[str] = None
    last_posts: Optional[list[dict[str, Any]]] = None
    processing_status: Optional[str] = None
    processing_error: Optional[str] = None
    processing_error_code: Optional[str] = None
    processing_stage: Optional[str] = None
    posts_fetched_count: Optional[int] = None
    replies_fetched_count: Optional[int] = None
    new_posts_trained: Optional[int] = None
    connected_at: datetime
    # Row heartbeat: a live background analysis bumps this at least every
    # minute, so the welcome wizard's stall watchdog can tell a slow-but-alive
    # run from an orphaned one.
    updated_at: Optional[datetime] = None
    # Threads reply-scope status (True/False/None). None = unknown/non-Threads.
    reply_permission: Optional[bool] = None
    # True when this X connection is still on OAuth 1.0a and must be reconnected
    # via OAuth 2.0 before any API-usage action. Always False for non-X platforms.
    requires_reauth: bool = False
    # The account's text ceiling and capability states from the network
    # registry; null on a platform without a provider.
    text_limits: Optional[ConnectionTextLimits] = None
    media_item_limit: Optional[int] = Field(default=None, ge=0)
    capability_states: Optional[dict[str, CapState]] = None
    # Instagram only: the way the row was connected, so a
    # reconnect opens the same tile; null on every other network.
    auth_variant: Optional[AuthVariant] = None
    # An account connected on Postory Cloud and shown in this copy: the cloud's page where it is
    # reconnected or disconnected; null for an account connected here.
    manage_url: Optional[str] = None


class ConnectorListItem(BaseModel):
    """Lightweight connector for list endpoint (excludes last_posts)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    platform: str
    platform_user_id: Optional[str] = None
    platform_username: Optional[str] = None
    platform_display_name: Optional[str] = None
    platform_avatar_url: Optional[str] = None
    verified_type: Optional[str] = None
    # The account's audience as its network counts it (followers, a YouTube
    # channel's subscribers); null until a refresh read it. The post preview's
    # author line draws it.
    followers_count: Optional[int] = None
    # X only: Basic / Premium / PremiumPlus, "None" when free; null until read.
    subscription_type: Optional[str] = None
    bio: Optional[str] = None
    processing_status: Optional[str] = None
    processing_error: Optional[str] = None
    processing_error_code: Optional[str] = None
    processing_stage: Optional[str] = None
    posts_fetched_count: Optional[int] = None
    replies_fetched_count: Optional[int] = None
    new_posts_trained: Optional[int] = None
    connected_at: datetime
    # Row heartbeat: a live background analysis bumps this at least every
    # minute, so the welcome wizard's stall watchdog can tell a slow-but-alive
    # run from an orphaned one.
    updated_at: Optional[datetime] = None
    token_status: str = "valid"
    # True when this X connection is still on OAuth 1.0a and must be reconnected
    # via OAuth 2.0 before any API-usage action. Always False for non-X platforms.
    requires_reauth: bool = False
    # Threads reply-scope status (True/False/None). None = unknown/non-Threads.
    reply_permission: Optional[bool] = None
    is_plan_paused: bool = False
    # Suspended by the plan cap (over max_social_accounts). Derived per-request from
    # connect order; visible but unusable until the cap rises or a slot frees up.
    suspended: bool = False
    # X only: totals, the autoupdate schedule and the live run for the card's
    # data line. Filled from ONE aggregate over the whole list — the accounts
    # page polls this endpoint every second while a connection is processing.
    data_summary: Optional[dict] = None
    # The account's text ceiling and capability states from the network
    # registry; null on a platform without a provider.
    text_limits: Optional[ConnectionTextLimits] = None
    media_item_limit: Optional[int] = Field(default=None, ge=0)
    capability_states: Optional[dict[str, CapState]] = None
    # Instagram only: the way the row was connected, so a
    # reconnect opens the same tile; null on every other network.
    auth_variant: Optional[AuthVariant] = None
    # An account connected on Postory Cloud and shown in this copy: the cloud's page where it is
    # reconnected or disconnected; null for an account connected here.
    manage_url: Optional[str] = None
    # Telegram only: why the bot can no longer post in the chat (removed, or
    # still there without the right to post); null while it can.
    lost_reason: Optional[Literal["bot_removed", "bot_cannot_post", "connector_not_admin"]] = None
    # The account's posting slots are on (``connection_publish_prefs.slots_enabled``):
    # off, no Queue is offered for a post that targets it.
    slots_enabled: bool = True


class ConnectorsListResponse(BaseModel):
    """Schema for listing all connectors and their status."""

    connectors: list[ConnectorListItem]


class ThreadsAuthUrlResponse(BaseModel):
    """Schema for Threads OAuth URL response."""

    auth_url: str
    state: str


class RetryAnalysisRequest(BaseModel):
    """Schema for retrying analysis on a specific connection."""

    connection_id: uuid.UUID


class ThreadsPublishRequest(BaseModel):
    """Schema for publishing a post to Threads."""

    text: str
    connection_id: uuid.UUID
    post_id: Optional[uuid.UUID] = None
    topic_tag: Optional[str] = None
    is_ghost: bool = False


class ThreadsPublishResponse(BaseModel):
    """Schema for Threads publish response."""

    thread_id: Optional[str] = None
    permalink: Optional[str] = None


class ThreadsProfileInsights(BaseModel):
    """Schema for Threads profile-level insights (last 30d window)."""

    followers_count: int = 0
    views: int = 0
    likes: int = 0
    replies: int = 0
    reposts: int = 0
    quotes: int = 0
    # Threads exposes `shares` only at the per-post level — this field is the
    # 30d sum we aggregate from stored last_posts. Pydantic was silently
    # dropping it before this field existed, which made the detail show
    # "0 shares" even when the underlying data had real values.
    shares: int = 0


#: The cap on the user's edit of the voice profile: the built text runs past the
#: instructions cap (three example posts). The account page cites this name.
MAX_VOICE_PROFILE_CHARS = 4000


class AccountSettingsResponse(BaseModel):
    """Per-account settings with auto/override/toggle fields."""

    model_config = ConfigDict(from_attributes=True)

    bio: Optional[str] = None
    enriched_bio: Optional[str] = None
    bio_override: Optional[str] = None
    bio_auto_enabled: bool = True

    writer_instructions: Optional[str] = None

    voice_matching_enabled: bool = True
    # The voice: the built style profile, its text, the user's
    # edit and which of the two the writer reads (`voice_profile_auto`).
    voice_profile: Optional[dict[str, Any]] = None
    voice_profile_text: str = ""
    voice_profile_override: Optional[str] = None
    voice_profile_auto: bool = True
    voice_refreshed_at: Optional[datetime] = None
    # Archive posts and replies with text; `voice_ready` = the user's own profile or
    # posts >= `voice_min_posts` (`voice_profile.voice_ready`), the gate the writer and
    # the matching toggle share.
    voice_post_count: int = 0
    voice_reply_count: int = 0
    voice_ready: bool = False
    voice_min_posts: int = 0
    # Postory reads this network's posts (the registry's `archive` capability), so it
    # can build the profile; false (LinkedIn): only the user's own profile, by hand.
    voice_buildable: bool = True
    # A paid "Refresh writing profile" run is in flight (`POST /accounts/{id}/voice/refresh`),
    # and its price (`x_data.pricing.VOICE_PRICE`, the one owner of the number).
    voice_refresh_active: bool = False
    voice_refresh_price: float = 0
    # A data refresh (or another non-style run) holds the connection: "Refresh
    # style" would be refused 409 `refresh_active` until it ends.
    data_refresh_active: bool = False
    # The language the account posts in: read from its posts with the
    # voice ("" = read, no clear majority; NULL = not read yet), or set by the user
    # (`posting_language_source` "user", never re-read). New posts are written in it
    # unless a request names another language. `posting_language_reading`: a read
    # was started by this request; the card reads the settings again for its answer.
    posting_language: Optional[str] = None
    posting_language_source: Optional[str] = None
    posting_language_at: Optional[datetime] = None
    posting_language_reading: bool = False


class AccountSettingsUpdate(BaseModel):
    """Partial update for per-account settings.

    Every field is optional so an omitted key means "leave it alone" — the route
    applies `model_dump(exclude_unset=True)`. The booleans below back NOT NULL
    columns, though, so an *explicit* ``null`` would be written through and blow up
    on commit as a 500 IntegrityError. Reject it as a 422 instead. Text overrides
    stay nullable: ``null`` there legitimately clears the override.

    The bio and instructions go into every writer brief, so they take the instructions cap
    (``MAX_INSTRUCTIONS_CHARS``); ``AccountSettingsResponse`` has none, so a value
    stored before it still loads and is edited down.
    """

    bio_override: Optional[str] = Field(None, max_length=MAX_INSTRUCTIONS_CHARS)
    bio_auto_enabled: Optional[bool] = None

    writer_instructions: Optional[str] = Field(None, max_length=MAX_INSTRUCTIONS_CHARS)

    voice_matching_enabled: Optional[bool] = None

    voice_profile_override: Optional[str] = Field(None, max_length=MAX_VOICE_PROFILE_CHARS)
    voice_profile_auto: Optional[bool] = None

    # The language new posts are written in, set by the user; ``null`` or
    # "" puts the account back on the language read from its posts.
    posting_language: Optional[str] = Field(None, max_length=64)

    @field_validator("bio_auto_enabled", "voice_matching_enabled", "voice_profile_auto")
    @classmethod
    def _no_explicit_null(cls, value: Optional[bool]) -> Optional[bool]:
        # Only runs for keys actually present in the payload (defaults are not
        # validated), so this cannot reject a partial update that omits the field.
        if value is None:
            raise ValueError("must be true or false, not null")
        return value


class VoiceRefreshResponse(BaseModel):
    """The paid "Refresh writing profile" run: poll the settings' ``voice_refresh_active``."""

    run_id: uuid.UUID
    status: str


class XCallbackRequest(BaseModel):
    """Schema for the X OAuth 2.0 (PKCE) callback."""

    code: str
    state: str
    entry_point: Optional[str] = None


class XAuthUrlResponse(BaseModel):
    """Schema for X OAuth URL response."""

    auth_url: str
    state: str


class XPublishRequest(BaseModel):
    """Schema for publishing a tweet to X."""

    text: str
    connection_id: uuid.UUID
    post_id: Optional[uuid.UUID] = None
    topic_tag: Optional[str] = None


class XPublishResponse(BaseModel):
    """Schema for X publish response."""

    tweet_id: Optional[str] = None
    permalink: Optional[str] = None


class XProfileInsights(BaseModel):
    """Schema for X profile-level insights."""

    followers_count: int = 0
    following_count: int = 0
    tweet_count: int = 0
    views: int = 0
    likes: int = 0
    replies: int = 0
    reposts: int = 0
    quotes: int = 0


class LinkedInAuthUrlResponse(BaseModel):
    """Schema for LinkedIn OAuth URL response."""

    auth_url: str
    state: str


class LinkedInCallbackRequest(BaseModel):
    """Schema for LinkedIn OAuth 2.0 callback."""

    code: str
    state: Optional[str] = None
    entry_point: Optional[str] = None


class LinkedInPublishRequest(BaseModel):
    """Schema for publishing a post to LinkedIn."""

    text: str
    connection_id: uuid.UUID
    post_id: Optional[uuid.UUID] = None
    topic_tag: Optional[str] = None


class LinkedInPublishResponse(BaseModel):
    """Schema for LinkedIn publish response."""

    post_id: Optional[str] = None
    permalink: Optional[str] = None


class BlueskyAuthUrlRequest(BaseModel):
    """Start Bluesky OAuth.

    ``handle`` is optional. Omit it to open the default bsky.social entryway
    (user picks their account there). Pass a handle for custom-domain PDS accounts.
    """

    handle: Optional[str] = None


class BlueskyAuthUrlResponse(BaseModel):
    auth_url: str
    state: str


class BlueskyCallbackRequest(BaseModel):
    code: str
    state: str
    iss: Optional[str] = None
    entry_point: Optional[str] = None


class BlueskyPublishRequest(BaseModel):
    text: str
    connection_id: uuid.UUID
    post_id: Optional[uuid.UUID] = None
    topic_tag: Optional[str] = None


class BlueskyPublishResponse(BaseModel):
    uri: Optional[str] = None
    permalink: Optional[str] = None
    tweet_id: Optional[str] = None  # AT URI — aliases for publisher/FE compat


class BlueskyProfileInsights(BaseModel):
    followers_count: int = 0
    following_count: int = 0
    posts_count: int = 0
    views: int = 0
    likes: int = 0
    replies: int = 0
    reposts: int = 0
    quotes: int = 0


class ChannelProfileInsights(BaseModel):
    """The profile counts the channel refresh stored for a network outside X,
    Threads and Bluesky (Instagram, Facebook Pages): every one it read, None
    for one the network does not give."""

    followers_count: Optional[int] = None
    following_count: Optional[int] = None
    posts_count: Optional[int] = None
    total_likes: Optional[int] = None
    profile_url: Optional[str] = None
    #: TikTok's ``profile_web_link`` (user.info.profile): the profile's web page.
    profile_web_url: Optional[str] = None


def profile_insights_for(
    platform: Optional[str], raw: Optional[dict]
) -> Optional[Union[ThreadsProfileInsights, XProfileInsights, BlueskyProfileInsights, ChannelProfileInsights]]:
    """The detail's ``profile_insights`` in its network's shape — every detail
    route alike (``connectors.read.get_connection_detail``
    builds ``raw``); None when it stored none."""
    if not raw:
        return None
    if platform == "x":
        return XProfileInsights(**raw)
    if platform == "bluesky":
        return BlueskyProfileInsights(**raw)
    if platform == "threads":
        return ThreadsProfileInsights(**raw)
    return ChannelProfileInsights(**raw)


class ConnectorDetailResponse(BaseModel):
    """Schema for detailed connector response with live profile insights."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    platform: str
    platform_user_id: Optional[str] = None
    platform_username: Optional[str] = None
    platform_display_name: Optional[str] = None
    platform_avatar_url: Optional[str] = None
    verified_type: Optional[str] = None
    bio: Optional[str] = None
    last_posts: Optional[list[dict[str, Any]]] = None
    last_replies: Optional[list[dict[str, Any]]] = None
    processing_status: Optional[str] = None
    processing_error: Optional[str] = None
    processing_error_code: Optional[str] = None
    connected_at: datetime
    profile_insights: Optional[
        Union[ThreadsProfileInsights, XProfileInsights, BlueskyProfileInsights, ChannelProfileInsights]
    ] = None
    token_status: str = "valid"
    # True when this X connection is still on OAuth 1.0a and must be reconnected
    # via OAuth 2.0 before any API-usage action. Always False for non-X platforms.
    requires_reauth: bool = False
    # Threads reply-scope status (True/False/None). None = unknown/non-Threads.
    reply_permission: Optional[bool] = None


def connector_detail_response(data: dict) -> ConnectorDetailResponse:
    """The connection detail from ``connectors.read.get_connection_detail``'s
    ``data`` — one payload for every route that reads it."""
    connection = data["connection"]
    return ConnectorDetailResponse(
        id=connection.id,
        platform=connection.platform,
        platform_user_id=connection.platform_user_id,
        platform_username=connection.platform_username,
        platform_display_name=connection.platform_display_name,
        platform_avatar_url=connection.platform_avatar_url,
        verified_type=connection.verified_type,
        bio=connection.bio,
        last_posts=connection.last_posts,
        last_replies=connection.last_replies,
        processing_status=connection.processing_status,
        processing_error=connection.processing_error,
        processing_error_code=connection.processing_error_code,
        connected_at=connection.created_at,
        profile_insights=profile_insights_for(connection.platform, data["profile_insights"]),
        token_status=data.get("token_status", "valid"),
        reply_permission=connection.reply_permission,
    )
