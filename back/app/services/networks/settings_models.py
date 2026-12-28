"""Each network's per-account post settings as a pydantic model.

A model is the one validator of what ``per_connection_settings[<account>]``
may hold for its network, and its JSON Schema (``model_json_schema``) is the
contract the settings panel and the MCP tools read. Every field applies to the
first part only (``x-postory-applies-to``); a thread's later parts carry none.

The values are the platforms' own:
- X ``reply_settings``: POST /2/tweets, https://docs.x.com/x-api/posts/create-post
  (``following | mentionedUsers | subscribers | verified``; omitted = everyone).
- Threads ``reply_control``: https://developers.facebook.com/docs/threads/reply-management
  (``everyone | accounts_you_follow | mentioned_only | parent_post_author_only | followers_only``).
- Bluesky threadgate / postgate: the ``app.bsky.feed.threadgate`` and
  ``app.bsky.feed.postgate`` lexicons, https://github.com/bluesky-social/atproto/tree/main/packages/api/lexicons/app/bsky/feed
  (``allow`` = mention / follower / following rules, ``[]`` = nobody; ``disableRule`` = no quotes).
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, ValidationInfo, field_validator, model_validator
from pydantic_core import PydanticCustomError

XReplySettings = Literal["everyone", "following", "mentionedUsers", "subscribers", "verified"]
ThreadsReplyControl = Literal[
    "everyone", "accounts_you_follow", "mentioned_only", "parent_post_author_only", "followers_only",
]
BlueskyReplyGate = Literal["everyone", "nobody", "custom"]
BlueskyReplyRule = Literal["mention", "follower", "following"]

#: The code a refused settings save carries (``NetworkSettingsInvalid``).
SETTINGS_INVALID = "network_settings_invalid"

#: A library file's id (``media_assets.id``).
_ASSET_ID = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"


def _extra(*, widget: str | None = None, requires: list[str] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"x-postory-applies-to": "first_part"}
    if widget:
        out["x-postory-widget"] = widget
    if requires:
        out["x-postory-requires"] = requires
    return out


#: The ``x-postory-requires`` of a setting that means something only when part 1 holds a video (a video's cover).
VIDEO = "video"


def _cover_picture(network: str) -> Any:
    """A video's cover picture (``networks/cover_file``): a library file's id, this account's alone."""
    return Field(None, pattern=_ASSET_ID, json_schema_extra=_extra(widget="cover", requires=[VIDEO]),
                 description=f"The video's cover picture on {network}: the id of an image in the user's media "
                             "library (list_media_library type=image).")


#: On a field's schema: required with no default — the user must pick it (TikTok's
#: privacy, YouTube's title, Pinterest's board); the composer opens the panel and
#: lists it as an issue until it is set.
NO_DEFAULT = "x-postory-no-default"
#: On a field's schema: its choices are the account's own, read live from its
#: network (Pinterest's boards), never the catalog's; the value names where the
#: web composer reads them. A provider lists and makes them
#: (``NetworkProvider.account_choices`` / ``create_account_choice``).
OPTIONS = "x-postory-options"
#: On a field's schema: left unset on a post, it takes what the account's owner chose
#: the last time (``services/publish/remembered``); set at every delivery.
REMEMBERED = "x-postory-remembered"
#: The longest name of a choice a user makes (a Pinterest board's).
ACCOUNT_CHOICE_LABEL_MAX = 50


def _mark_no_default(schema: dict[str, Any], model: type[BaseModel]) -> None:
    properties = schema.get("properties") or {}
    for name, info in model.model_fields.items():
        key = info.alias or name
        if info.is_required() and key in properties:
            properties[key][NO_DEFAULT] = True


class NetworkSettings(BaseModel):
    """Base: a key no field names is refused (``extra_forbidden``); a required
    field with no default is marked ``x-postory-no-default`` in the schema."""

    model_config = ConfigDict(extra="forbid", json_schema_extra=_mark_no_default)


class XSettings(NetworkSettings):
    community_id: str | None = Field(None, json_schema_extra=_extra(widget="community_id"))
    share_with_followers: bool = Field(True, json_schema_extra=_extra(requires=["community_id"]))
    reply_settings: XReplySettings = Field("everyone", json_schema_extra=_extra())


class ThreadsSettings(NetworkSettings):
    topic_tag: str | None = Field(None, json_schema_extra=_extra(widget="topic_tag"))
    is_ghost: bool = Field(False, json_schema_extra=_extra(requires=["single_part", "no_media"]))
    reply_control: ThreadsReplyControl = Field("everyone", json_schema_extra=_extra())


class BlueskySettings(NetworkSettings):
    reply_gate: BlueskyReplyGate = Field("everyone", json_schema_extra=_extra())
    reply_allow: list[BlueskyReplyRule] = Field(
        default_factory=list, max_length=3, json_schema_extra=_extra(requires=["reply_gate=custom"]),
    )
    allow_quotes: bool = Field(True, json_schema_extra=_extra())

    @model_validator(mode="after")
    def _gate_rules(self) -> "BlueskySettings":
        if self.reply_gate != "custom":
            # The rules only mean something for a custom gate.
            self.reply_allow = []
        elif not self.reply_allow:
            raise PydanticCustomError(
                "reply_allow_required", "A custom reply gate names at least one group",
            )
        else:
            self.reply_allow = list(dict.fromkeys(self.reply_allow))
        return self


class LinkedInSettings(NetworkSettings):
    """A video's cover picture (Videos API ``uploadThumbnail``), its only per-account setting."""

    thumbnail_media_id: str | None = _cover_picture("LinkedIn")

    @field_validator("thumbnail_media_id", mode="before")
    @classmethod
    def _blank_is_none(cls, value: Any) -> Any:
        return (value.strip() or None) if isinstance(value, str) else value


#: Google Business Profile's kinds of local post (``google_business`` post_types
#: ids) and the ``topicType`` each sends (v4 ``LocalPostTopicType``).
GoogleBusinessPostType = Literal["update", "event", "offer"]
#: v4 ``CallToAction.actionType`` (GET_OFFER is deprecated for the OFFER topic):
#: developers.google.com/my-business/reference/rest/v4/accounts.locations.localPosts.
GoogleBusinessAction = Literal["NONE", "BOOK", "ORDER", "SHOP", "LEARN_MORE", "SIGN_UP", "CALL"]
#: A wall-clock time at the business (TimeInterval carries no zone), as a
#: ``datetime-local`` input writes it.
_LOCAL_DATETIME = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$"
_URL = r"^https?://\S+$"
_EVENT_OR_OFFER = ["post_type=event|offer"]


#: On a field's schema: its value must come after the named field's (a fixed-width
#: date-time orders as text) — the composer marks it and lists it as an issue.
AFTER = "x-postory-after"


def _gbp(requires: list[str] | None = None, *, input_type: str | None = None, widget: str | None = None,
         must_set: bool = False, after: str | None = None) -> dict[str, Any]:
    """``must_set``: refused at schedule and publish while empty where it shows
    (``connectors.google_business.settings_problem``), so the composer asks for it."""
    out = _extra(widget=widget, requires=requires)
    if input_type:
        out["x-postory-input"] = input_type
    if must_set:
        out[NO_DEFAULT] = True
    if after:
        out[AFTER] = after
    return out


class GoogleBusinessSettings(NetworkSettings):
    """A local post: an update, an event or an offer, and its button.

    An event and an offer need a title and a start and end (the API's
    ``event``, "Required for topic types EVENT and OFFER"); a draft may save
    them empty, schedule and publish refuse it. The
    button is ignored on an offer (the API's words), so it shows on the other
    two only; CALL takes no link.
    """

    post_type: GoogleBusinessPostType = Field("update", json_schema_extra=_gbp(widget="post_type"))
    call_to_action: GoogleBusinessAction = Field("NONE", json_schema_extra=_gbp(["post_type=update|event"]))
    call_to_action_url: str | None = Field(None, max_length=2048, pattern=_URL, json_schema_extra=_gbp(
        ["post_type=update|event", "call_to_action=BOOK|ORDER|SHOP|LEARN_MORE|SIGN_UP"], input_type="url",
        must_set=True))
    event_title: str | None = Field(None, max_length=200, json_schema_extra=_gbp(_EVENT_OR_OFFER, must_set=True))
    event_start: str | None = Field(None, pattern=_LOCAL_DATETIME,
                                    json_schema_extra=_gbp(_EVENT_OR_OFFER, input_type="datetime-local", must_set=True))
    event_end: str | None = Field(None, pattern=_LOCAL_DATETIME, json_schema_extra=_gbp(
        _EVENT_OR_OFFER, input_type="datetime-local", must_set=True, after="event_start"))
    offer_coupon_code: str | None = Field(None, max_length=100, json_schema_extra=_gbp(["post_type=offer"]))
    offer_redeem_url: str | None = Field(None, max_length=2048, pattern=_URL,
                                         json_schema_extra=_gbp(["post_type=offer"], input_type="url"))
    offer_terms: str | None = Field(None, max_length=5000, json_schema_extra=_gbp(["post_type=offer"]))

    @field_validator("call_to_action_url", "event_title", "event_start", "event_end", "offer_coupon_code",
                     "offer_redeem_url", "offer_terms", mode="before")
    @classmethod
    def _blank_is_none(cls, value: Any) -> Any:
        return (value.strip() or None) if isinstance(value, str) else value


#: Instagram's kinds of post (``instagram.InstagramProvider.post_types`` ids).
InstagramPostType = Literal["post", "carousel", "reel", "story"]
#: A trial reel (``trial_params.graduation_strategy``): shown to non-followers only,
#: then shared with followers by Instagram when it performs well (``auto``,
#: SS_PERFORMANCE) or by the user in the Instagram app (``manual``, MANUAL).
InstagramTrialReel = Literal["off", "auto", "manual"]
#: Facebook Page's kinds of post (``facebook.FacebookProvider.post_types`` ids).
FacebookPostType = Literal["post", "reel"]
#: An Instagram username: 1-30 letters, digits, dots and underscores.
_IG_USERNAME = r"^[A-Za-z0-9._]{1,30}$"


class InstagramSettings(NetworkSettings):
    """The kind of post, up to three collaborators (invited by username; not on a
    story), whether a reel also shows in the feed and whether it is a trial reel.
    A trial needs ``post_type`` "reel" set, else it is refused: sent as anything
    else it would reach the followers it was kept from. Publishing reads them (S3).

    A reel's cover (Meta's IG User Media ``cover_url`` and
    ``thumb_offset``): a picture of the user's library (``thumbnail_media_id``,
    ``networks/cover_file``: this account's alone, never the post's shared media),
    else a frame of the video (``video_cover_timestamp_ms``); the picture wins."""

    post_type: InstagramPostType = Field("post", json_schema_extra=_extra(widget="post_type"))
    collaborators: list[Annotated[str, Field(pattern=_IG_USERNAME)]] = Field(
        default_factory=list, max_length=3, json_schema_extra=_extra(widget="usernames"),
    )
    share_to_feed: bool = Field(True, json_schema_extra=_extra(requires=["post_type=reel"]))
    trial_reel: InstagramTrialReel = Field(
        "off", json_schema_extra=_extra(requires=["post_type=reel"]),
        description="A trial reel is shown only to people who do not follow the account (public, 200+ followers). "
                    "auto: Instagram shares it with followers if it performs well; manual: the user shares it in the "
                    "Instagram app; off: an ordinary reel.",
    )

    thumbnail_media_id: str | None = Field(
        None, pattern=_ASSET_ID, json_schema_extra=_extra(widget="cover", requires=["post_type=reel"]),
        description="The reel's cover picture: the id of a JPEG, PNG or WebP in the user's media library (9:16 looks "
                    "best). It wins over the cover frame.",
    )
    video_cover_timestamp_ms: int = Field(
        0, ge=0, json_schema_extra=_extra(widget="cover_frame", requires=["post_type=reel"]),
        description="The frame of the video shown as the reel's cover, in milliseconds from its start (0: the first "
                    "frame); used when no cover picture is set.",
    )

    @field_validator("thumbnail_media_id", mode="before")
    @classmethod
    def _blank_cover_is_none(cls, value: Any) -> Any:
        return (value.strip() or None) if isinstance(value, str) else value

    @field_validator("trial_reel")
    @classmethod
    def _trial_is_a_reel(cls, value: str, info: ValidationInfo) -> str:
        if value != "off" and info.data.get("post_type") != "reel":
            raise PydanticCustomError("trial_needs_reel", "A trial reel needs the post type Reel")
        return value

    @field_validator("collaborators", mode="before")
    @classmethod
    def _bare_usernames(cls, value: Any) -> Any:
        """"@name" is "name"; a name given twice counts once."""
        if not isinstance(value, list):
            return value
        if not all(isinstance(v, str) for v in value):
            return value  # the item type refuses it
        return list(dict.fromkeys(v.strip().removeprefix("@") for v in value))


TikTokPostType = Literal["video", "photo"]
TikTokPostMode = Literal["DIRECT_POST", "MEDIA_UPLOAD"]
TikTokPrivacy = Literal["PUBLIC_TO_EVERYONE", "MUTUAL_FOLLOW_FRIENDS", "FOLLOWER_OF_CREATOR", "SELF_ONLY"]
#: Where the composer reads what a TikTok account allows (``connectors_tiktok.py``).
TIKTOK_CREATOR_PATH = "/api/accounts/tiktok/{connection_id}/creator"
#: TikTok's ceiling on a photo post's title, in UTF-16 units.
TIKTOK_PHOTO_TITLE_MAX = 90
_DIRECT = "post_mode=DIRECT_POST"
_VIDEO, _PHOTO = "post_type=video", "post_type=photo"


def _remembered(widget: str | None = None, requires: list[str] | None = None, **extra: Any) -> dict[str, Any]:
    return {**_extra(widget=widget, requires=requires), REMEMBERED: True, **extra}


class TikTokSettings(NetworkSettings):
    """How a post goes out on TikTok (Content Posting API), by its Content Sharing
    Guidelines (read 2026-12-25): the owner picks who can view it (no default) from
    what the account allows; comments, Duet and Stitch start off; the commercial
    disclosure starts off. The guidelines ask for the choice, not for a page of its
    own. The first five are remembered per account; a post's own facts (disclosure,
    AI label, title, cover) never are."""

    post_type: TikTokPostType = Field("video", json_schema_extra=_extra(widget="post_type"))
    post_mode: TikTokPostMode = Field(
        "DIRECT_POST", json_schema_extra=_remembered("tiktok_post_mode"),
        description="DIRECT_POST: published on the profile. MEDIA_UPLOAD: sent to the account's TikTok inbox, where "
                    "its owner finishes and posts it in the TikTok app; the settings that need DIRECT_POST are then "
                    "chosen there.",
    )
    privacy_level: TikTokPrivacy | None = Field(
        None, json_schema_extra=_remembered(
            "tiktok_privacy", [_DIRECT], **{NO_DEFAULT: True, OPTIONS: TIKTOK_CREATOR_PATH}),
        description="Who can view the post. The account's owner chooses it: ask them, never pick it for them. Left "
                    "out, the account's last choice is used.",
    )
    allow_comment: bool = Field(
        False, json_schema_extra=_remembered("tiktok_interactions", [_DIRECT]),
        description="Off unless the owner turns it on; left out, the account's last choice is used.",
    )
    allow_duet: bool = Field(False, json_schema_extra=_remembered("tiktok_interactions", [_DIRECT, _VIDEO]))
    allow_stitch: bool = Field(False, json_schema_extra=_remembered("tiktok_interactions", [_DIRECT, _VIDEO]))
    brand_organic_toggle: bool = Field(
        False, json_schema_extra=_extra(widget="tiktok_disclosure", requires=[_DIRECT]),
        description="The post promotes the owner's own brand or business.",
    )
    brand_content_toggle: bool = Field(
        False, json_schema_extra=_extra(widget="tiktok_disclosure", requires=[_DIRECT]),
        description="Branded content: a paid partnership with another brand. It cannot be private.",
    )
    is_aigc: bool | None = Field(
        None, json_schema_extra=_extra(widget="tiktok_aigc"),
        description="TikTok's AI-generated label. Left out: on for a video made with AI in Postory, else off.",
    )
    photo_title: str | None = Field(None, max_length=TIKTOK_PHOTO_TITLE_MAX, json_schema_extra=_extra(requires=[_PHOTO]))
    photo_cover_index: int = Field(
        0, ge=0, le=34, json_schema_extra=_extra(widget="tiktok_cover", requires=[_PHOTO]))
    video_cover_timestamp_ms: int = Field(
        0, ge=0, json_schema_extra=_extra(widget="tiktok_cover", requires=[_DIRECT, _VIDEO]))

    @field_validator("photo_title", mode="before")
    @classmethod
    def _blank_is_none(cls, value: Any) -> Any:
        return (value.strip() or None) if isinstance(value, str) else value

    @field_validator("photo_title")
    @classmethod
    def _title_fits(cls, value: str | None) -> str | None:
        if value and len(value.encode("utf-16-le")) // 2 > TIKTOK_PHOTO_TITLE_MAX:
            raise PydanticCustomError("string_too_long", "A TikTok photo title takes up to 90 characters")
        return value


#: Where the composer reads a Pinterest account's boards (and makes one):
#: ``api/routes/connectors_pinterest.py``; ``{connection_id}`` is the account's.
PINTEREST_BOARDS_PATH = "/api/accounts/pinterest/{connection_id}/boards"


class PinterestSettings(NetworkSettings):
    """A Pin's board, title, destination link (``POST /v5/pins``: title ≤ 100,
    link ≤ 2048) and a video Pin's cover: a picture (``cover_image_url``) or a frame
    (``cover_image_key_frame_time``). The board is the user's to pick (no default): saved empty on a
    draft, refused at schedule and publish until set. Its choices are the
    account's own boards (``x-postory-options``), never the catalog's."""

    board_id: str | None = Field(None, pattern=r"^\d+$", json_schema_extra={
        **_extra(widget="account_choice"), NO_DEFAULT: True, OPTIONS: PINTEREST_BOARDS_PATH,
    })
    title: str | None = Field(None, max_length=100, json_schema_extra=_extra())
    link: str | None = Field(None, max_length=2048, pattern=r"^https?://\S+$", json_schema_extra=_extra())
    thumbnail_media_id: str | None = _cover_picture("Pinterest")
    video_cover_timestamp_ms: int = Field(
        0, ge=0, json_schema_extra=_extra(widget="cover_frame", requires=[VIDEO]),
        description="The frame of the video shown as the Pin's cover, in milliseconds from its start (Pinterest "
                    "takes whole seconds; 0: the first frame); used when no cover picture is set.",
    )

    @field_validator("title", "link", "thumbnail_media_id", mode="before")
    @classmethod
    def _blank_is_none(cls, value: Any) -> Any:
        return (value.strip() or None) if isinstance(value, str) else value


#: Snapchat's kinds of post (``snapchat.SnapchatProvider.post_types`` ids).
SnapchatPostType = Literal["spotlight", "story", "saved_story"]
#: How long a Story stays up (``customized_ttl.ttl``).
SnapchatStoryDuration = Literal["ONE_DAY", "TWO_DAYS", "THREE_DAYS", "ONE_WEEK"]
#: A Spotlight's language and country (``locale``, required by the API): the
#: languages Postory speaks.
SnapchatLocale = Literal[
    "en_US", "es_ES", "de_DE", "fr_FR", "it_IT", "pt_BR", "nl_NL", "pl_PL", "cs_CZ", "uk_UA", "ru_RU", "tr_TR",
    "he_IL", "ar_SA", "id_ID", "vi_VN", "th_TH", "zh_CN", "ja_JP", "ko_KR",
]


class SnapchatSettings(NetworkSettings):
    """The kind of post; a Saved Story's title (45 characters, the user's to give:
    saved empty on a draft, refused at schedule and publish until set); a
    Spotlight's or Story's link; how long a Story stays up; a Spotlight's language."""

    post_type: SnapchatPostType = Field("spotlight", json_schema_extra=_extra(widget="post_type"))
    title: str | None = Field(None, max_length=45, json_schema_extra={
        **_extra(requires=["post_type=saved_story"]), NO_DEFAULT: True})
    link: str | None = Field(None, max_length=2048, pattern=_URL, json_schema_extra={
        **_extra(requires=["post_type=spotlight|story"]), "x-postory-input": "url"})
    story_duration: SnapchatStoryDuration = Field("ONE_DAY", json_schema_extra=_extra(requires=["post_type=story"]))
    locale: SnapchatLocale = Field("en_US", json_schema_extra=_extra(requires=["post_type=spotlight"]))

    @field_validator("title", "link", mode="before")
    @classmethod
    def _blank_is_none(cls, value: Any) -> Any:
        return (value.strip() or None) if isinstance(value, str) else value


#: Who sees a YouTube video (``status.privacyStatus``).
YouTubePrivacy = Literal["public", "unlisted", "private"]
#: The video categories a channel can pick (``snippet.categoryId``): the
#: assignable ones of ``videoCategories.list`` (regionCode US, read 2026-11-25).
YouTubeCategory = Literal["1", "2", "10", "15", "17", "19", "20", "22", "23", "24", "25", "26", "27", "28", "29"]
#: YouTube's ceiling on a video's tags, counted as it counts them (``tags_length``).
YOUTUBE_TAGS_MAX = 500
_NO_ANGLES = r"^[^<>]*$"


def youtube_tags_length(tags: list[str]) -> int:
    """The tags as YouTube counts them against its 500: a comma between two, and
    a tag with a space inside quotes (two more)."""
    return sum(len(tag) + (2 if " " in tag else 0) for tag in tags) + max(len(tags) - 1, 0)


class YouTubeSettings(NetworkSettings):
    """A video's title, who sees it, its audience and paid-promotion declarations,
    tags, category and whether subscribers hear of it (``videos.insert``:
    ``snippet`` and ``status``), and its cover. The title, privacy and "made for
    kids" are the user's to pick (no default): saved empty on a draft, refused at
    schedule and publish until set. The title takes no ``<`` or ``>`` (YouTube's
    ``invalidTitle``). Paid product placement is always sent (YouTube has no
    default for it since 2026-11-16). The cover (``thumbnail_media_id``) is one of
    the user's library files (``media_assets.id``, a JPEG or PNG up to 50 MB,
    ``thumbnails.set``): this account's alone, never the post's shared media, so
    no other network gets it."""

    title: str | None = Field(None, max_length=100, pattern=_NO_ANGLES,
                              json_schema_extra={**_extra(), NO_DEFAULT: True})
    privacy_status: YouTubePrivacy | None = Field(None, json_schema_extra={**_extra(), NO_DEFAULT: True})
    made_for_kids: bool | None = Field(None, json_schema_extra={**_extra(), NO_DEFAULT: True})
    has_paid_product_placement: bool = Field(False, json_schema_extra=_extra())
    tags: list[Annotated[str, Field(min_length=1, max_length=YOUTUBE_TAGS_MAX, pattern=_NO_ANGLES)]] = Field(
        default_factory=list, json_schema_extra=_extra(widget="tags"),
    )
    category_id: YouTubeCategory = Field("22", json_schema_extra=_extra())
    notify_subscribers: bool = Field(True, json_schema_extra=_extra())
    thumbnail_media_id: str | None = Field(None, pattern=_ASSET_ID, json_schema_extra=_extra(widget="cover"))

    @field_validator("title", "thumbnail_media_id", mode="before")
    @classmethod
    def _blank_is_none(cls, value: Any) -> Any:
        return (value.strip() or None) if isinstance(value, str) else value

    @field_validator("tags", mode="before")
    @classmethod
    def _clean_tags(cls, value: Any) -> Any:
        """Trimmed, a leading "#" dropped, blanks out, a tag given twice counted once."""
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            return value  # the item type refuses it
        tags = (v.strip().lstrip("#").strip() for v in value)
        return list(dict.fromkeys(tag for tag in tags if tag))

    @model_validator(mode="after")
    def _tags_fit(self) -> "YouTubeSettings":
        if youtube_tags_length(self.tags) > YOUTUBE_TAGS_MAX:
            raise PydanticCustomError("tags_too_long", "YouTube takes up to 500 characters of tags")
        return self


class FacebookSettings(NetworkSettings):
    """A Page post or a reel, and a video's cover picture (``POST /{video-id}/thumbnails``).
    Publishing reads it."""

    post_type: FacebookPostType = Field("post", json_schema_extra=_extra(widget="post_type"))
    thumbnail_media_id: str | None = _cover_picture("Facebook")

    @field_validator("thumbnail_media_id", mode="before")
    @classmethod
    def _blank_is_none(cls, value: Any) -> Any:
        return (value.strip() or None) if isinstance(value, str) else value


#: Who sees a Mastodon post (``POST /api/v1/statuses`` ``visibility``; a direct
#: message is no post, so not offered).
MastodonVisibility = Literal["public", "unlisted", "private"]
#: Mastodon applies these to every part: a reply in a followers-only thread stays
#: followers-only, and the warning covers each part.
_EVERY_PART = {"x-postory-applies-to": "every_part"}


class MastodonSettings(NetworkSettings):
    """Who sees the post and its content warning (``spoiler_text``), on every
    part of a thread (docs.joinmastodon.org/methods/statuses/#create), and the
    first video's cover picture (``POST /api/v2/media`` ``thumbnail``)."""

    visibility: MastodonVisibility = Field("public", json_schema_extra=_EVERY_PART)
    spoiler_text: str | None = Field(None, max_length=500, json_schema_extra=_EVERY_PART)
    thumbnail_media_id: str | None = _cover_picture("Mastodon")

    @field_validator("spoiler_text", "thumbnail_media_id", mode="before")
    @classmethod
    def _blank_is_none(cls, value: Any) -> Any:
        return (value.strip() or None) if isinstance(value, str) else value


class TelegramSettings(NetworkSettings):
    """How a Telegram message goes out (Bot API ``sendMessage`` and the media
    calls): ``disable_notification``, ``link_preview_options.is_disabled`` (a
    text message only) and ``protect_content`` — on every part of a thread
    (core.telegram.org/bots/api#sendmessage) — and the first video's cover
    picture (``sendVideo`` / ``InputMediaVideo`` ``cover``)."""

    silent: bool = Field(False, json_schema_extra={"x-postory-applies-to": "every_part"})
    disable_link_preview: bool = Field(False, json_schema_extra={"x-postory-applies-to": "every_part"})
    protect_content: bool = Field(False, json_schema_extra={"x-postory-applies-to": "every_part"})
    thumbnail_media_id: str | None = _cover_picture("Telegram")

    @field_validator("thumbnail_media_id", mode="before")
    @classmethod
    def _blank_is_none(cls, value: Any) -> Any:
        return (value.strip() or None) if isinstance(value, str) else value


#: Where the composer reads a Discord server's channels (``api/routes/connectors_discord.py``).
DISCORD_CHANNELS_PATH = "/api/accounts/discord/{connection_id}/channels"


class DiscordSettings(NetworkSettings):
    """The channel a post goes to (the user's to pick, no default: saved empty on a
    draft, refused at schedule and publish until set; its choices are the server's
    own), and how each message goes out (message flags ``SUPPRESS_NOTIFICATIONS``
    and ``SUPPRESS_EMBEDS``). A thread's later part replies in the same channel."""

    channel_id: str | None = Field(None, pattern=r"^\d+$", json_schema_extra={
        **_extra(widget="account_choice"), NO_DEFAULT: True, OPTIONS: DISCORD_CHANNELS_PATH,
    })
    silent: bool = Field(False, json_schema_extra={"x-postory-applies-to": "every_part"})
    disable_link_preview: bool = Field(False, json_schema_extra={"x-postory-applies-to": "every_part"})


class NetworkSettingsInvalid(ValueError):
    """A settings save the provider model refused.

    ``errors`` is ``[{"field", "code"}]``: ``code`` is pydantic's error type
    (``literal_error``, ``extra_forbidden``, ``bool_type``, …) or ours
    (``reply_allow_required``), never prose.
    """

    code = SETTINGS_INVALID

    def __init__(self, platform: str, errors: list[dict[str, str]]):
        self.platform = platform
        self.errors = errors
        super().__init__(f"{SETTINGS_INVALID}: {platform}: {errors}")

    def as_detail(self) -> dict[str, Any]:
        return {"code": self.code, "platform": self.platform, "errors": self.errors}

    @classmethod
    def from_validation(cls, platform: str, exc: ValidationError) -> "NetworkSettingsInvalid":
        return cls(platform, [
            {"field": ".".join(str(p) for p in err["loc"]) or "__root__", "code": err["type"]}
            for err in exc.errors()
        ])
