"""The shape every network provider has: its text rules, media rules and capabilities.

A provider is the one owner of its network's numbers. How a text is
counted stays in ``services/post_length`` (the one counter); a provider names
which counting it uses and the limits to apply. Nothing here imports a
connector or the ORM, so ``post_length`` and the connectors can read a
provider's numbers at import time.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID

from pydantic import ValidationError

from app.services.cloud_accounts import on_cloud
from app.services.networks.transfer import AsyncTransfer
from app.services.networks.validation import NetworkValidation
from app.services.networks.settings_models import (
    OPTIONS,
    REMEMBERED,
    NetworkSettings,
    NetworkSettingsInvalid,
)

logger = logging.getLogger(__name__)

Counting = Literal["x_weighted", "graphemes", "mastodon_weighted", "code_points", "utf16"]
CapState = Literal["available", "needs_reconnect", "not_available_yet", "unsupported"]
#: How a post's later parts go out: a chained thread, comments under part 1, or not at all.
ThreadMode = Literal["thread", "comment", "none"]
#: Whether the network shows Unicode-styled letters (𝗯𝗼𝗹𝗱) as written, or takes plain text only.
Formatting = Literal["unicode", "plain"]
#: Who may see and use the network: everyone, or (``preview``, before the platform
#: approves the app) admins and app reviewers only (``registry.network_available``).
Release = Literal["public", "preview"]
#: How the composer draws a post on the network: its text first, then media and
#: comments (X, Facebook), or its media on top with the caption under it (Instagram).
PreviewLayout = Literal["feed_text", "media_first"]
#: How the feed shows a post's several images: one at a time to swipe (Instagram), laid
#: out together (LinkedIn), or together in a ~16:9 box (X, Bluesky: a 4:5 slide loses
#: its top and bottom there, so Studio draws a carousel's slides 16:9).
MultiImage = Literal["swipe", "grid", "wide_grid"]
#: The frame a post type's media shows in: as the network fits it, or 9:16 (a reel, a story).
MediaFrame = Literal["auto", "vertical"]
MediaKind = Literal["image", "gif", "video", "audio"]
#: What calls the network with the account's own token: not offered here for an account connected on
#: Postory Cloud, which sends its posts but does not lend its token.
HELD_BY_TOKEN = frozenset({"delete", "mention_search", "replies", "archive", "analytics", "edit_published"})

CAP_STATES: tuple[CapState, ...] = ("available", "needs_reconnect", "not_available_yet", "unsupported")

MB = 1024 * 1024
GB = 1024 * MB


def size_label(n: int) -> str:
    """A byte limit as people read it: whole MB rounded down ("286 MB"), or GB
    to one decimal at most ("4 GB", "1.5 GB"). Binary units, as the composer shows them."""
    if n >= GB:
        return f"{int(n * 10 // GB) / 10:g} GB"
    return f"{n // MB} MB"


def duration_label(seconds: int) -> str:
    """A duration limit in its largest whole unit: "90 seconds", "10 minutes", "4 hours"."""
    for unit, size in (("hour", 3600), ("minute", 60)):
        if seconds >= size and seconds % size == 0:
            count = seconds // size
            return f"{count} {unit}{'s' if count != 1 else ''}"
    return f"{seconds} second{'s' if seconds != 1 else ''}"


class UnsupportedPlatform(ValueError):
    """No provider publishes for this platform."""


class UnsupportedCapability(NotImplementedError):
    """The provider declares this operation unavailable (its capability state says why)."""


def account_tier(account: Any) -> tuple[str | None, str | None]:
    """(verified_type, subscription_type) of a connection, a stand-in or a state dict."""
    if account is None:
        return None, None
    if isinstance(account, Mapping):
        return account.get("verified_type"), account.get("subscription_type")
    return getattr(account, "verified_type", None), getattr(account, "subscription_type", None)


@dataclass(frozen=True)
class TextRules:
    """A part's text ceiling. ``premium_limit`` is X's long-post tier (25,000).

    ``advise_limit`` is what to write for (``post_length.account_limit``: the
    base limit unless the account is known paid); ``publish_limit`` is what a
    delivery is refused past (``post_length.publish_limit``: the base limit
    only for an account the network told us is free). The tier predicates are
    ``post_length``'s.
    """

    counting: Counting
    limit: int
    premium_limit: int | None = None
    max_links: int | None = None
    #: Hashtags one post's first part takes (Instagram's 30); None: no cap.
    max_hashtags: int | None = None

    @property
    def unit(self) -> Literal["graphemes", "characters"]:
        return "graphemes" if self.counting in ("graphemes", "mastodon_weighted") else "characters"

    def advise_limit(self, account: Any = None) -> int:
        if self.premium_limit is None:
            return self.limit
        from app.services.post_length import is_x_premium

        return self.premium_limit if is_x_premium(*account_tier(account)) else self.limit

    def publish_limit(self, account: Any = None) -> int:
        if self.premium_limit is None:
            return self.limit
        from app.services.post_length import is_x_known_free

        return self.limit if is_x_known_free(*account_tier(account)) else self.premium_limit


@dataclass(frozen=True)
class MediaRules:
    """What one part may carry. ``None`` = the network sets no limit we enforce."""

    max_items_per_part: int
    max_images: int
    max_videos: int
    max_gifs: int
    mix_images_and_video: bool
    image_mimes: frozenset[str] | None = None
    max_image_bytes: int | None = None
    max_gif_bytes: int | None = None
    max_video_bytes: int | None = None
    max_video_seconds: int | None = None
    alt_text_max: int | None = None
    #: Audio files a part takes, alone (0: none — a network takes no audio until
    #: its provider says so), their types (None: every type an upload takes) and size.
    max_audios: int = 0
    audio_mimes: frozenset[str] | None = None
    max_audio_bytes: int | None = None
    #: The image types a video's cover takes where they are fewer than the images' (None: the images', never
    #: a GIF; ``networks/cover_file``).
    cover_mimes: frozenset[str] | None = None


@dataclass(frozen=True)
class CommentMediaRules:
    """What one comment part may carry where later parts go out as comments
    (``thread_mode == "comment"``) and the network holds a comment to less than
    a post (Facebook's one photo, no video). A post answering a received comment
    is a comment itself, from part 1."""

    max_images: int
    max_videos: int


@dataclass(frozen=True)
class Capabilities:
    """Each capability's platform-wide state; ``capability_state`` refines it per account.

    Every one but ``repeat`` is ``unsupported`` until its network enables it: a new network
    does nothing it did not say it does, so a forgotten line can never open an
    act its API refuses. What each one is and how a refusal reads:
    ``capability_copy.CAPABILITY_COPY``.
    """

    thread: CapState = "unsupported"
    first_comment: CapState = "unsupported"
    part_delay: CapState = "unsupported"
    finisher: CapState = "unsupported"
    delete: CapState = "unsupported"
    alt_text: CapState = "unsupported"
    reply_control: CapState = "unsupported"
    mention_search: CapState = "unsupported"
    ghost: CapState = "unsupported"
    topic_tag: CapState = "unsupported"
    community: CapState = "unsupported"
    #: Answer the replies its own walk stored (the inbox, ``reply_to_platform_post_id``).
    replies: CapState = "unsupported"
    #: Postory reads its posts back: the archive, import, write-back, the voice.
    archive: CapState = "unsupported"
    #: A published post's numbers (Stats).
    analytics: CapState = "unsupported"
    #: Edit a post already live on the network (an edit changes Postory's copy only).
    edit_published: CapState = "unsupported"
    #: Auto-plug (``services/plugs``): read a published post's likes and, past
    #: the threshold, reply under it / repost it.
    auto_plug_reply: CapState = "unsupported"
    auto_plug_repost: CapState = "unsupported"
    #: A repeating post (``services/posts/repeat``). No act of the network's API, so on unless
    #: the network forbids the same post again (YouTube's spam policy; TikTok).
    repeat: CapState = "available"


@dataclass(frozen=True)
class PostType:
    """One kind of post a network takes (a post, a reel, a story, a pin…).

    ``media_required``: it cannot go out as text alone. ``media_kinds``: what it
    may carry. ``max_items``: attachments per part. ``title_field``: the
    settings field that holds its title, when it has one (YouTube's ``title``).
    ``min_items``: the fewest attachments it goes out with, when it has any (a
    carousel's 2). ``caption``: its text shows with it (a story shows none).
    ``comments``: later parts and a first comment may go under it.
    ``frame``: how its media is framed. ``image_aspect``: the (width / height)
    range a photo must fit, when the network refuses others (Instagram's feed).
    ``required_kind``: the kind it never goes out without (YouTube's video: a
    cover photo alone is no post). The composer draws the preview and lists its problems from these alone.
    """

    id: str
    label: str
    media_required: bool
    media_kinds: tuple[MediaKind, ...]
    max_items: int
    title_field: str | None = None
    min_items: int = 0
    caption: bool = True
    comments: bool = True
    frame: MediaFrame = "auto"
    image_aspect: tuple[float, float] | None = None
    max_video_bytes: int | None = None
    max_video_seconds: int | None = None
    required_kind: MediaKind | None = None


@dataclass(frozen=True)
class PartRequest:
    """One resolved part to send. ``settings`` holds the first-part options the
    caller resolved (``topic_tag``, ``community_id``, ``share_with_followers``,
    ``is_ghost``); a provider applies them on the first part only. The other
    fields of its settings model it reads from the post (``stored_settings``)."""

    user_id: UUID | str
    connection_id: UUID | str
    text: str
    post_id: UUID | str | None
    media_ids: list[UUID] | None
    reply_to: str | None
    is_first: bool
    settings: Mapping[str, Any] = field(default_factory=dict)
    before_send: Callable[[], None] | None = None
    finish_prepare: Callable[[], None] | None = None
    #: The part's frozen alt texts (``post_plan.PlannedPart.alt_texts``); None
    #: sends each attachment's live alt text.
    alt_texts: dict | None = None

    def common(self, db: Any) -> dict[str, Any]:
        """The arguments every connector facade takes."""
        return {
            "db": db,
            "user_id": self.user_id,
            "text": self.text,
            "connection_id": self.connection_id,
            "post_id": self.post_id if self.is_first else None,
            "topic_tag": self.settings.get("topic_tag") if self.is_first else None,
        }

    def prepare_kwargs(self) -> dict[str, Any]:
        return {"finish_prepare": self.finish_prepare} if self.finish_prepare else {}

    def media_kwargs(self) -> dict[str, Any]:
        """``media_ids`` and, on a confirmed delivery, its frozen ``alt_texts``."""
        if self.alt_texts is None:
            return {"media_ids": self.media_ids}
        return {"media_ids": self.media_ids, "alt_texts": self.alt_texts}

    @property
    def is_root(self) -> bool:
        """The first part of a post that starts its own thread (not a reply)."""
        return self.is_first and not self.reply_to


class NetworkProvider(NetworkValidation, AsyncTransfer):
    """One network. Subclasses set the class attributes and ``publish_part``."""

    platform: str = ""
    label: str = ""
    paused: bool = False
    #: ``preview``: in the registry but visible and usable only by admins and app
    #: reviewers until the platform approves the app.
    release: Release = "public"
    #: The settings its app's keys are in, for an installation that offers a network by them
    #: (``registry.open_to_everyone``). Empty: it needs no app of one's own.
    app_settings: tuple[str, ...] = ()
    #: Where the network stands in every list of networks (lower first).
    order: int = 100
    #: How a post's later parts go out; a new network takes no parts until it says so.
    thread_mode: ThreadMode = "none"
    #: How the composer's preview draws a post (``PreviewLayout``).
    preview_layout: PreviewLayout = "feed_text"
    #: Plain text until a network is known to show Unicode-styled letters as written.
    formatting: Formatting = "plain"
    #: How its feed shows several images (``MultiImage``): Studio's carousel reads it.
    multi_image: MultiImage = "grid"
    #: Its ``publish_part`` may span several publish-task runs: it gets the
    #: delivery row and answers ``{"delivery_pending": True, "retry_in": s}``
    #: until the network takes the post (``services/publish/async_delivery``).
    async_delivery: bool = False
    #: Its API data is under a limited-use policy (Google's for YouTube; privacy §14k):
    #: no webhook event carries its handle, post id or link, and no publish cache
    #: Disconnect cannot clear holds them: the delivery row is the one copy.
    limited_use: bool = False
    #: Its captions end with hashtags (Instagram, TikTok): Studio's caption asks for 3-5.
    caption_hashtags: bool = False
    text: TextRules
    media: MediaRules
    #: A comment part's media where it is held to less than ``media``; None: a
    #: comment takes what a post takes (``publish_media_meta``, the composer).
    comment_media: CommentMediaRules | None = None
    capabilities: Capabilities
    settings_model: type[NetworkSettings]

    # How the network is named, shown and linked (the MCP surface
    # and its cards read only these, so a new network needs its entry and one
    # icon in the card kit, nothing else in MCP). The defaults fit a network
    # that sets none of them.
    #: Its own name in a sentence ("LinkedIn") where ``label`` is a product name.
    brand: str = ""
    #: Other spellings a stored row or a caller may use for it ("twitter").
    aliases: tuple[str, ...] = ()
    #: Shown before a handle: "@", or "" where the "handle" is the member's name.
    handle_prefix: str = "@"
    #: A regex (Python and JavaScript alike) a handle must match whole to be
    #: shown; None: any short plain text (a name).
    handle_pattern: str | None = None
    #: Handles are domains, shown lower-case (Bluesky).
    handle_lowercase: bool = False
    #: Hosts of its own post pages: a card's "View on …" link lands on one.
    web_hosts: frozenset[str] = frozenset()
    #: https origins of its media CDN (avatars, imported media) a card may load.
    media_origins: tuple[str, ...] = ()
    #: Postory reads a view count for its posts.
    post_views: bool = True
    # May Studio offer writing-only drafts before the channel opens to this user?
    preview_writing: bool = True
    caption_optional_with_media: bool = False
    archive_media_expires: bool = False
    archive_prune_by_date: bool = False
    #: A link may stand in part 1.
    link_in_first_part: bool = True
    #: A writer's rules no number here states (X's one cashtag per part).
    writing_notes: tuple[str, ...] = ()
    #: A regex over a post link's path whose group 1 is the post's author
    #: (``/<who>/status/<id>``); None: its links do not name one.
    post_author_path: str | None = None

    def post_url(self, post_id: str) -> str | None:
        """The public link to a post or comment we hold only the id of, or None.

        None by default: a network whose ids are not its URLs (a Threads media
        id, an Instagram or Facebook Graph id) links only by the permalink it
        sent, never a guessed one."""
        return None

    @property
    def network_name(self) -> str:
        """The network's name in a sentence: ``brand``, else ``label``."""
        return self.brand or self.label

    @property
    def first_comment(self) -> bool:
        """Whether the network can take a first comment under the post (its capability)."""
        return self.offers("first_comment")

    def offers(self, name: str) -> bool:
        """Whether ``name`` is available on the network as a whole (an account
        may still need a reconnect: ``capability_state``)."""
        state = getattr(self.capabilities, name, None)
        if state is None:
            raise KeyError(f"Unknown capability: {name}")
        return state == "available"

    def auth_variants(self) -> dict[str, bool]:
        """A network with several ways to sign in: each, and whether this installation holds its keys. One is
        enough to open it (``registry.auth_variants_here``). Empty: one way, by ``app_settings``."""
        return {}

    def post_types(self) -> tuple[PostType, ...]:
        """The kinds of post it takes: one plain post carrying what its media rules allow.

        A network with several kinds (Instagram's post, reel and story) overrides this.
        """
        m = self.media
        kinds: tuple[MediaKind, ...] = tuple(
            kind for kind, count in (("image", m.max_images), ("gif", m.max_gifs), ("video", m.max_videos),
                                     ("audio", m.max_audios))
            if count > 0
        )
        return (PostType(id="post", label="Post", media_required=False, media_kinds=kinds,
                         max_items=m.max_items_per_part),)

    def effective_post_type(self, chosen: Any, item_count: int = 0, media_kind: str | None = None) -> str:
        """The kind of post a delivery is: ``chosen`` (the account's ``post_type``
        setting on the post) when it names one of ``post_types``, else the one
        an unset choice falls to (``auto_post_type``). Every reader — preflight,
        the publisher, the calendar's label — asks this, never the default alone."""
        types = self.post_types()
        if chosen in {t.id for t in types}:
            return chosen
        auto = self.auto_post_type(item_count)
        if media_kind and not any(t.id == auto and media_kind in t.media_kinds for t in types):
            return next((t.id for t in types if media_kind in t.media_kinds), auto)
        return auto

    def auto_post_type(self, item_count: int) -> str:
        """The kind of post when the user chose none: the settings default (the first type)."""
        field = self.settings_model.model_fields.get("post_type")
        default = field.default if field is not None else None
        return default if isinstance(default, str) else self.post_types()[0].id

    def settings_schema(self) -> dict[str, Any]:
        """The settings model's JSON Schema: the contract of the panel and the MCP tools.

        A required field with no default carries ``x-postory-no-default``
        (``NetworkSettings``): the user must pick it before the post can go out.
        """
        return self.settings_model.model_json_schema()

    def setting_keys(self) -> frozenset[str]:
        return frozenset(self.settings_model.model_fields)

    def _schema_keys(self, marker: str) -> tuple[str, ...]:
        props = self.settings_schema().get("properties") or {}
        return tuple(k for k, v in props.items() if isinstance(v, Mapping) and v.get(marker))

    def remembered_keys(self) -> tuple[str, ...]:
        """The settings that start at the account owner's last choice
        (``x-postory-remembered``, ``services/publish/remembered``)."""
        return self._schema_keys(REMEMBERED)

    def setting_applies(self, name: str, values: Mapping[str, Any], post_type: str) -> bool:
        """Whether ``name``'s ``x-postory-requires`` (``field=a|b``) hold with ``values`` set on a
        post of ``post_type``. A rule on the post itself (``no_media``) is its own gate's."""
        properties = self.settings_schema().get("properties") or {}
        for rule in (properties.get(name) or {}).get("x-postory-requires") or []:
            field_name, _, wanted = rule.partition("=")
            if not wanted:
                continue
            have = post_type if field_name == "post_type" else values.get(
                field_name, (properties.get(field_name) or {}).get("default"))
            if str(have) not in wanted.split("|"):
                return False
        return True

    def account_choice_fields(self) -> tuple[str, ...]:
        """The settings whose choices are the account's own (``x-postory-options``),
        read live through :meth:`account_choices`."""
        return self._schema_keys(OPTIONS)

    def creatable_choice(self, field: str) -> bool:
        """Whether the user can make a new choice of ``field`` (:meth:`create_account_choice`)."""
        return False

    async def account_choices(self, db: Any, account: Any, field: str) -> list[dict]:
        """``field``'s choices on ``account``, ``[{value, label, detail}]`` read from the
        network; its refusal is the connector's ``CodedHTTPException`` (401: reconnect)."""
        raise UnsupportedCapability(f"{self.platform}: {field} has no account choices")

    async def create_account_choice(self, db: Any, account: Any, field: str, label: str) -> dict:
        """A new choice of ``field`` made on ``account`` (visible there), as ``{value, label, detail}``."""
        raise UnsupportedCapability(f"{self.platform}: no new {field} can be made")

    def stale_settings(self, update: Mapping[str, Any]) -> frozenset[str]:
        """Stored settings ``update`` leaves without meaning: dropped from the entry it merges into."""
        return frozenset()

    def validate_settings(self, values: Mapping[str, Any]) -> NetworkSettings:
        """``values`` as the model, or ``NetworkSettingsInvalid`` (field + error code)."""
        try:
            return self.settings_model.model_validate(dict(values))
        except ValidationError as exc:
            raise NetworkSettingsInvalid.from_validation(self.platform, exc) from exc

    def stored_settings(self, db: Any, req: PartRequest) -> NetworkSettings:
        """The settings stored for ``req``'s account on its post (defaults when none).

        Save validates through the same model (``post_variants.merge_platform_settings``);
        a value that still fails here (written past it) falls back to its default
        rather than failing the delivery.
        """
        entry: Mapping[str, Any] = {}
        if req.post_id is not None:
            from app.models.post import Post

            try:
                post_id = req.post_id if isinstance(req.post_id, UUID) else UUID(str(req.post_id))
            except ValueError:  # not a saved post's id: nothing stored
                post_id = None
            post = db.get(Post, post_id) if post_id is not None else None
            settings = (getattr(post, "per_connection_settings", None) or {}) if post is not None else {}
            entry = settings.get(str(req.connection_id)) or {}
        values = {key: entry[key] for key in self.setting_keys() if key in entry}
        try:
            return self.validate_settings(values)
        except NetworkSettingsInvalid as exc:
            logger.warning("Stored %s settings refused, using defaults for %s", self.platform, exc.errors)
            bad = {err["field"].split(".")[0] for err in exc.errors}
            try:
                return self.validate_settings({k: v for k, v in values.items() if k not in bad})
            except NetworkSettingsInvalid:
                return self.settings_model()

    def delivery_settings(self, db: Any, req: PartRequest) -> NetworkSettings:
        """The settings this send applies: the delivery's frozen ones when the
        publisher passes them (``settings["network_settings"]``, part 1 of the
        resolved plan — ``services/post_plan.py``: what differs from the
        defaults, plus ``post_type`` whenever the user set it, even at its
        default, so ``{}`` is "all defaults" and an unset type follows the
        media), else what the post stores now.
        Frozen, an approved delivery sends what was approved, not a later edit."""
        frozen = req.settings.get("network_settings")
        if frozen is None:
            return self.stored_settings(db, req)
        try:
            return self.validate_settings(frozen)
        except NetworkSettingsInvalid as exc:
            logger.warning("Frozen %s settings refused, using defaults for %s", self.platform, exc.errors)
            return self.settings_model()

    def capability_state(self, account: Any, name: str) -> CapState:
        """``name``'s state for one account (``account`` may be None: the platform's)."""
        state = getattr(self.capabilities, name, None)
        if state is None:
            raise KeyError(f"Unknown capability: {name}")
        if state == "available" and name in HELD_BY_TOKEN and on_cloud(account):
            return "not_available_yet"
        return state

    def media_rule_line(self) -> str:
        """One English line for the model and the upload card: what a part may carry."""
        raise NotImplementedError

    async def publish_part(self, db: Any, req: PartRequest) -> dict:
        raise UnsupportedCapability(f"{self.platform} does not publish")

    def takes_delete(self, platform_post_id: str) -> bool:
        """Whether the network has a delete call for this kind of post at all."""
        return True

    async def delete_post(self, db: Any, account: Any, platform_post_id: str, *, is_first: bool = False) -> str:
        """Delete one part from the platform: ``deletion.DELETED`` or ``ALREADY_GONE``,
        else ``deletion.DeleteFailed``. ``is_first``: the delivery's first part."""
        raise UnsupportedCapability(f"{self.platform}: delete is {self.capability_state(account, 'delete')}")

    async def edit_post(
        self, db: Any, account: Any, platform_post_id: str, text: str, *, settings: NetworkSettings | None = None,
    ) -> None:
        """Replace the text of a post already live on the network (``edit_published``).
        ``settings``: the ones the post went out with, for a network whose edit states them again.
        Returns when the network took it; raises an ``HTTPException`` when it refused."""
        raise UnsupportedCapability(
            f"{self.platform}: editing a published post is {self.capability_state(account, 'edit_published')}"
        )

    async def search_mentions(
        self, db: Any, account: Any, query: str, limit: int, *, exact_lookup: bool = True,
    ) -> list:
        raise UnsupportedCapability(
            f"{self.platform}: mention search is {self.capability_state(account, 'mention_search')}"
        )

    async def repost(self, db: Any, account: Any, platform_post_id: str, *, cid: str | None = None) -> str | None:
        """Repost one of the account's own posts (Auto-plug): the repost's id on
        the network, or None when it gives none; else ``plugs.codes.ActionFailed``.
        ``cid``: the post's content id where the network needs one (Bluesky)."""
        raise UnsupportedCapability(
            f"{self.platform}: repost is {self.capability_state(account, 'auto_plug_repost')}"
        )
