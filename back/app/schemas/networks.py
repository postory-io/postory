"""The network registry as the API serves it (``GET /api/networks``)."""

from typing import Any, Literal, Optional

from pydantic import BaseModel

from app.services.networks.base import (
    CapState,
    Counting,
    Formatting,
    MediaFrame,
    MediaKind,
    PreviewLayout,
    Release,
    ThreadMode,
)


class NetworkLimits(BaseModel):
    """A part's text ceiling: ``premium`` is X's long-post tier, ``links`` a link
    cap, ``hashtags`` the most hashtags part 1 takes (Instagram's caption)."""

    base: int
    premium: Optional[int] = None
    links: Optional[int] = None
    hashtags: Optional[int] = None


class NetworkMediaRules(BaseModel):
    """What one part may carry; null = no limit we enforce."""

    max_items_per_part: int
    max_images: int
    max_videos: int
    max_gifs: int
    mix_images_and_video: bool
    image_mimes: Optional[list[str]] = None
    # A video cover's types where they are fewer than image_mimes (null: image_mimes, never a GIF).
    cover_mimes: Optional[list[str]] = None
    max_image_bytes: Optional[int] = None
    max_gif_bytes: Optional[int] = None
    max_video_bytes: Optional[int] = None
    max_video_seconds: Optional[int] = None
    alt_text_max: Optional[int] = None
    # Audio files a part takes, alone (0: none), their types (null: every type an upload takes) and size.
    max_audios: int = 0
    audio_mimes: Optional[list[str]] = None
    max_audio_bytes: Optional[int] = None


class NetworkCommentMediaRules(BaseModel):
    """What one comment part takes where it is less than a post (Facebook's one
    photo, no video); a post answering a received comment is one from part 1."""

    max_images: int
    max_videos: int


class NetworkPostType(BaseModel):
    """One kind of post a network takes (a post, a reel, a story, a pin…)."""

    id: str
    label: str
    # It cannot go out as text alone.
    media_required: bool
    media_kinds: list[MediaKind]
    # Attachments per part.
    max_items: int
    # The settings field holding its title, when it has one.
    title_field: Optional[str] = None
    # The fewest attachments it goes out with (a carousel's 2); 0: no floor.
    min_items: int = 0
    # Its text shows with it (a story shows none).
    caption: bool = True
    # Later parts and a first comment may go under it.
    comments: bool = True
    # ``vertical``: its media shows in a 9:16 frame (a reel, a story).
    frame: MediaFrame = "auto"
    # [min, max] width / height a photo must fit; null: any shape.
    image_aspect: Optional[list[float]] = None
    max_video_bytes: Optional[int] = None
    max_video_seconds: Optional[int] = None
    # The kind it never goes out without (YouTube's video: a cover photo alone is no post).
    required_kind: Optional[MediaKind] = None


class AutoPostType(BaseModel):
    """One step of what an unchosen post type falls to: from ``min_items``
    attachments in part 1 on, ``post_type`` (Instagram's 2+ a carousel)."""

    min_items: int
    post_type: str


class NetworkDescriptor(BaseModel):
    """One network: how it counts, its limits, media, capabilities and settings schema."""

    platform: str
    label: str
    # Its name inside a sentence ("LinkedIn" where ``label`` is "LinkedIn Personal").
    name: str
    paused: bool
    # ``preview``: open to admins and app reviewers only until the platform approves it.
    release: Release
    # Where its accounts are connected when not here: Postory Cloud's Channels page, for a copy linked to it.
    connect_page: Optional[str] = None
    # The ways to sign in that work here, when only some of the network's do; null: all of them (or it has one).
    auth_variants: Optional[list[str]] = None
    # Its place in every list of networks (lower first).
    order: int
    # Shown before an account's handle: "@", or "" where the handle is a name (a Facebook Page, a LinkedIn member).
    handle_prefix: str
    # How a post's later parts go out: a chained thread, comments under part 1, or none.
    thread_mode: ThreadMode
    # How the composer's preview draws a post: text first (``feed_text``) or media on top (``media_first``).
    preview_layout: PreviewLayout
    # It takes a first comment under the post.
    first_comment: bool
    caption_optional_with_media: bool = False
    post_types: list[NetworkPostType]
    # What a post with no post type chosen goes out as, by part 1's attachment
    # count (``effective_post_type``): the last step whose ``min_items`` it reaches.
    auto_post_types: list[AutoPostType]
    # ``unicode``: Unicode-styled letters (𝗯𝗼𝗹𝗱) show as written; ``plain``: plain text only.
    formatting: Formatting
    counting: Counting
    limits: NetworkLimits
    media: NetworkMediaRules
    # A comment part's media where it is held to less than ``media``; null: as a post.
    comment_media: Optional[NetworkCommentMediaRules] = None
    # Platform-wide state per capability; ``ConnectorResponse.capability_states``
    # refines it per account.
    capabilities: dict[str, CapState]
    # JSON Schema of the per-account post settings (``x-postory-*`` hints).
    settings_schema: dict[str, Any]


class CapabilityWords(BaseModel):
    """One capability's words per locale: ``label`` alone, ``noun`` inside a sentence."""

    label: dict[str, str]
    noun: dict[str, str]


class CapabilitiesCopy(BaseModel):
    """How a capability and its refusal read (``services/networks/capability_copy``).

    ``states[state][locale]`` is a template over ``{network}``, ``{label}`` and
    ``{noun}``; ``available`` has none (nothing is refused).
    """

    capabilities: dict[str, CapabilityWords]
    states: dict[str, dict[str, str]]


class CloudOffer(BaseModel):
    """Networks this copy has no app for that the user could connect by linking it to Postory Cloud
    (``services/cloud_link/offer``): the open edition, for a user not linked yet."""

    networks: list[str]
    #: The days of the trial a new Postory Cloud account starts with, as the cloud says; None: none to tell.
    trial_days: Optional[int] = None
    #: Settings → Postory Cloud of this copy.
    settings_url: str


class NetworksResponse(BaseModel):
    networks: list[NetworkDescriptor]
    # Networks Studio writes for that this user may not connect or publish to
    # (a preview network not open to them): text limit only.
    writing_only_limits: dict[str, int]
    capabilities_copy: CapabilitiesCopy
    # Only in an open copy, for a user who could link it to Postory Cloud: what that would let them connect.
    cloud_offer: Optional[CloudOffer] = None


class ConnectionTextLimits(BaseModel):
    """One account's text ceiling: ``limit`` to write for, ``publish_limit`` refused past.

    ``tier`` is set for a network with a paid tier (X): ``premium``, ``free``, or
    ``unknown`` while the subscription is not read.
    """

    limit: int
    publish_limit: int
    tier: Optional[Literal["premium", "free", "unknown"]] = None
    #: What a link counts as on the account's own server (Mastodon); None: the network's own rule.
    url_chars: Optional[int] = None
