"""Session schemas for request/response validation."""

import uuid
from datetime import datetime
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator, model_validator

from app.schemas.images import ImageOfferGeneration, ImageReference, ImageSource
from app.schemas.media_swap import MediaSwap
from app.schemas.post import ConnectionPlatformSettingsInput, PartInput, SegmentResponse
from app.schemas.post_delivery import NextPartResponse
from app.schemas.post_media import PostMediaResponse
from app.schemas.publish_tasks import PublishTaskStatus
from app.schemas.scheduled_post import ScheduledPostResponse
from app.schemas.studio import StudioSource, StudioSurface
from app.schemas.videos import (
    VideoAudioRef,
    VideoCardElement,
    VideoCardLeftOut,
    VideoFrameRef,
    VideoReferenceRef,
)

# Hard ceiling on one inbound chat turn, in characters.
#
# The chat textarea carries no maxLength and several mode placeholders actively
# invite a paste ("Paste the text you want to format…"), so the cap has to clear
# the largest thing a real user pastes: a full long-form article to repurpose.
# 50k chars is ~8k words / ~12.5k tokens — comfortably past that, and past the
# 25,000-char X long-form ceiling that already caps `AssistantEditRequest.post_text`
# (the biggest single artifact this product handles anywhere).
#
# It exists because metering is per act (``plans.turn_price``), not per
# token: uncapped, nginx's 100 MB body limit let one request buy a ~1M-token
# prompt through the router, planner and consultant. This bounds the worst case
# to a few times a normal turn instead of three orders of magnitude.
MAX_CHAT_MESSAGE_CHARS = 50_000
#: Photos one chat message may send.
MAX_CHAT_PHOTOS_PER_TURN = 10

# Dropdown fields are slugs and labels chosen from a fixed FE list,
# never free text — but they are interpolated straight into the agent message
# and into session state, so they get a tight cap of their own.
MAX_OPTION_CHARS = 200

# Generous headroom over the 20 rows the `languages` table actually holds.
MAX_LANGUAGE_OPTIONS = 50

# The length dropdown only offers fixed presets, but the number lands in
# `resolve_char_limit` unchecked, and 0 (or a negative) means two different
# things one layer apart: `_get_char_limit_display` tests `if limit:` and shows
# "not set", while `resolve_char_limit` tests `is not None` and hands the writer
# an absolute 0-character target — which then burns the whole MAX_ATTEMPTS retry
# loop before failing. 25,000 is the X long-form ceiling, the largest single
# post this product can produce anywhere.
MIN_CHAR_LIMIT = 1
MAX_CHAR_LIMIT = 25_000


class MessageType(str, Enum):
    """Type of chat message."""

    user = "user"
    agent = "agent"      # Natural text response from agent
    post = "post"        # Generated post (JSON parsed)
    thought = "thought"  # Model's internal reasoning/thinking
    tool_call = "tool_call"  # Tool/function call by agent
    error = "error"      # Error message (e.g., model unavailable)


class DropdownOption(BaseModel):
    """Schema for a single dropdown selection."""

    slug: str = Field(max_length=MAX_OPTION_CHARS)
    name: str = Field(max_length=MAX_OPTION_CHARS)
    description: Optional[str] = Field(default=None, max_length=1000)


class ModelOption(DropdownOption):
    """A session's chat model, with whether a user chose it.

    ``picked`` is true only when the user chose the model in a picker (the
    composer's model dropdown, "Regenerate with"); the composer's pre-selected
    default, the Formatter's model, and an older client's request
    without the field are the system's choice (a route ahead of OpenRouter may
    treat the two apart: ``direct_routes.claude_model``).
    """

    picked: bool = False


class CreateSessionResponse(BaseModel):
    """Schema for instant session creation response (no agent run)."""

    id: uuid.UUID



class SessionCapture(BaseModel):
    """A page or a selection shared to Postory from Chrome, or the user's own post a
    Create image / Create video in the post editor is for (``post``, no url), the first
    turn's source (``agents/shared/browser_capture.py``). Untrusted: any site can link to
    ``/app`` with one. The limits are the start page's (``captureFragment.ts``), all
    counted in code points: a selection the browser counted in UTF-16 units fits."""

    kind: Literal["page", "selection", "post"]
    url: str = Field(default="", max_length=2048)
    title: str = Field(default="", max_length=300)
    # The selected text; empty for a page.
    text: str = Field(default="", max_length=10_000)

    @field_validator("url")
    @classmethod
    def _http_url(cls, value: str) -> str:
        from urllib.parse import urlsplit

        if not value:
            return value  # a post's: none (its kind is checked below)
        try:
            parts = urlsplit(value)
        except ValueError:
            raise ValueError("The capture URL is not a web address.")
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError("The capture URL must be an http(s) address.")
        return value

    @model_validator(mode="after")
    def _selection_has_text(self) -> "SessionCapture":
        self.title = self.title.strip()
        self.text = self.text.strip() if self.kind in ("selection", "post") else ""
        if self.kind in ("selection", "post") and not self.text:
            raise ValueError(f"A {self.kind} capture needs its text.")
        if self.kind == "post":
            self.url = ""
        elif not self.url:
            raise ValueError("The capture URL must be an http(s) address.")
        return self


class CreateSessionRequest(BaseModel):
    """Schema for creating a new AI session."""

    message: str = Field(max_length=MAX_CHAT_MESSAGE_CHARS)
    mode: Optional[DropdownOption] = None
    post_type: Optional[DropdownOption] = None
    model: Optional[ModelOption] = None
    char_limit: Optional[int] = Field(
        default=None, ge=MIN_CHAR_LIMIT, le=MAX_CHAR_LIMIT
    )
    # The dropdown offers 20 languages; the cap only stops an unbounded list
    # being written into session state and replayed into every prompt.
    languages: Optional[list[DropdownOption]] = Field(
        default=None, max_length=MAX_LANGUAGE_OPTIONS
    )
    social_connection_id: Optional[uuid.UUID] = None
    # The chat's accounts, the main one first (it wins over social_connection_id);
    # each extra network gets its own version of a post (services/sessions/accounts.py,
    # MAX_CHAT_ACCOUNTS).
    social_connection_ids: Optional[list[uuid.UUID]] = Field(default=None, max_length=10)
    source_post_id: Optional[uuid.UUID] = None
    # IANA zone name; longest real one is ~32 chars. Invalid values already
    # degrade to UTC downstream — this just keeps junk out of session state.
    timezone: Optional[str] = Field(default=None, max_length=64)
    studio_source: Optional[StudioSource] = None
    # The user's skills (their /slug chips) for the chat's first turn alone; a foreign or
    # unknown id is dropped (agents/shared/turn_skills.py).
    skill_ids: list[uuid.UUID] = Field(default_factory=list, max_length=5)
    # Which chat product this session belongs to. Fixed at creation, like `mode`;
    # SendMessageRequest deliberately has no equivalent. Only the Post Studio is
    # creatable: the Account Assistant left Postory.
    surface: Literal["posts"] = "posts"
    # A page or selection shared from Chrome: the source of the turn that sends `message`.
    capture: Optional[SessionCapture] = None


class ImageTurnTarget(BaseModel):
    """Where an image turn's image goes: a board post of this chat (its session post
    id, checked against the board) or the chat alone."""

    kind: Literal["post", "chat"]
    post_id: Optional[str] = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def _post_needs_its_id(self) -> "ImageTurnTarget":
        if self.kind == "post" and not self.post_id:
            raise ValueError("A post target needs its post_id.")
        if self.kind == "chat" and self.post_id:
            raise ValueError("A chat target takes no post_id.")
        return self


class ImageTurnRequest(BaseModel):
    """The chat composer's Generate image (``intent="generate_image"``): one image
    turn. Lengths, the model, the
    ratio, the tier and the photos are checked by the image service, whose refusals are coded
    (``prompt_required``, ``prompt_too_long``, ``unknown_model``, ``unknown_aspect``,
    ``unknown_resolution``, ``too_many_references``, ``reference_unavailable``, ``reference_not_image``)."""

    prompt: str = Field(max_length=20_000)
    model: str = Field(max_length=80)
    #: One of the dialog's ratios, or ``"match"`` with references (the first photo's shape).
    aspect: str = Field(max_length=8)
    #: One of the model's resolution tiers; omitted = its default.
    resolution: Optional[str] = Field(default=None, max_length=8)
    #: Input photos, in order: this turn's new photos, earlier chat photos, post images.
    references: list[ImageReference] = Field(default_factory=list, max_length=10)
    target: ImageTurnTarget
    #: A media of the target post the new image takes the place of (a post target only).
    replace_media_id: Optional[uuid.UUID] = None
    #: The chat photo this image is a new version of (a result's Regenerate): one of this
    #: chat's, else ignored.
    version_of: Optional[uuid.UUID] = None
    #: A media of the target post the new image goes right before (a post target, no replace):
    #: a failed carousel slide's Try again lands at its place in the deck.
    before_media_id: Optional[uuid.UUID] = None
    #: The carousel slide's generation this redraws (a failed slide's Try again): the new image
    #: is that slide — its alt the slide's words.
    slide_of: Optional[uuid.UUID] = None
    #: One per press of Generate: a resend answers the same generation, no second turn.
    idempotency_key: uuid.UUID
    #: The ``image_offer`` card this press came from, when it did.
    offer_id: Optional[str] = Field(default=None, max_length=64)
    #: Where it was asked from (analytics only); an offer press without one is ``offer_card``.
    source: Optional[ImageSource] = None

    @model_validator(mode="after")
    def _replace_only_on_a_post(self) -> "ImageTurnRequest":
        if self.replace_media_id is not None and self.target.kind != "post":
            raise ValueError("Only an image for a post can replace one of its images.")
        if self.before_media_id is not None and (self.target.kind != "post" or self.replace_media_id is not None):
            raise ValueError("Only a new image for a post goes before one of its images.")
        return self


class VideoTurnRequest(BaseModel):
    """The chat composer's Generate video (``intent="generate_video"``): one
    video turn. The message's words are the prompt (its ``/slug`` and ``@slug`` as typed); the
    message is written and the generation started at the send, no agent turn runs, and its
    ``video`` card ("Video N") sits under the message (``services/sessions/video_turn``). Empty
    fields take the model's default, as the dialog's. The service's
    refusals are coded (``videos.jobs.request_generation``: ``prompt_required``,
    ``model_unknown``, ``aspect_not_supported``, ``frame_not_supported``, ``media_rules``, …)."""

    #: A model id (``GET /api/videos/models``); omitted: the default.
    model: Optional[str] = Field(default=None, max_length=80)
    aspect: Optional[str] = Field(default=None, max_length=8)
    #: Seconds; omitted: the model's default.
    duration_s: Optional[int] = None
    resolution: Optional[str] = Field(default=None, max_length=8)
    #: Omitted: on. Off only on a model whose sound is ``optional``.
    sound: Optional[bool] = None
    #: The start and end photos, when named: a photo of this message (its attachment id, ``chat_photo``), an
    #: earlier chat photo, a post's media or a library image. Neither named: the message's photos
    #: (``attachment_ids``) are the frames in order — the first the start, the second the end (refused
    #: ``frame_not_supported`` on a model that takes none); a third, or a photo past the frames named, is
    #: refused ``too_many_frames``.
    start_frame: Optional[VideoFrameRef] = None
    end_frame: Optional[VideoFrameRef] = None
    #: The chat (the default), or a board post of this chat by its session post id.
    target: ImageTurnTarget = Field(default_factory=lambda: ImageTurnTarget(kind="chat"))
    #: A post target's video the new one takes the place of (a Regenerate on a post).
    replace_media_id: Optional[uuid.UUID] = None
    #: One per press; omitted: the message's ``client_turn_id`` names it, so a resend makes one generation.
    idempotency_key: Optional[uuid.UUID] = None

    @model_validator(mode="after")
    def _replace_only_on_a_post(self) -> "VideoTurnRequest":
        if self.replace_media_id is not None and self.target.kind != "post":
            raise ValueError("Only a video for a post can replace one of its videos.")
        return self


class ImageDefaults(BaseModel):
    """The image settings the user keeps (the composer's image icon; defaults until
    changed), sent with every message: an image this turn draws because
    the user asked for one takes them — the words win where they name a model, a shape
    or a post. ``target`` absent: the usual rule (the post the words name, the selected,
    the only, the last written, else the chat). ``resolution``: the tier, when the model
    drawn has it (else its default). An unknown model, shape or tier is dropped,
    never a reason to refuse the message. ``edit_photo_id``: the chat photo the composer
    got from a result's Edit or a post card's Edit with AI (the front clears it when the
    user removes that photo); with it sent in this message the turn is an image edit of
    that photo unless the planner reads the words as about the text only."""

    model: Optional[str] = Field(default=None, max_length=80)
    aspect: Optional[str] = Field(default=None, max_length=8)
    # Whether the user picked ``aspect`` themselves (the composer's shape menu), so a
    # picked square wins as any picked shape does; absent (an older client): only a
    # shape other than square counts as picked.
    aspect_picked: Optional[bool] = None
    resolution: Optional[str] = Field(default=None, max_length=8)
    target: Optional[ImageTurnTarget] = None
    edit_photo_id: Optional[str] = Field(default=None, max_length=64)
    # A post card's Edit with AI: the post image that is edited. The new one takes that place
    # unless the words name another; code reads it, never the planner.
    replace_media_id: Optional[str] = Field(default=None, max_length=64)
    # A result's Regenerate held in the composer, its words edited: the chat photo the new image
    # is a version of.
    version_of: Optional[str] = Field(default=None, max_length=64)
    # Sent from the Create image window: an image is what the message is for, so it starts on that image's
    # price, not on a chat message's (a turn that only draws pays for the image alone), and the agent is
    # told so (``TURN_WINDOW_KEY``).
    asked: Optional[bool] = None


class VideoDefaults(BaseModel):
    """The video settings the user keeps (the composer's Video pill), sent with every message:
    a video the agent starts this turn because the user asked for one takes them — a model,
    length or shape their words name wins. A value the model does not take is its default (a length:
    the nearest, said), never a reason to refuse the message."""

    model: Optional[str] = Field(default=None, max_length=80)
    aspect: Optional[str] = Field(default=None, max_length=8)
    duration_s: Optional[int] = Field(default=None, ge=1, le=60)
    resolution: Optional[str] = Field(default=None, max_length=8)
    sound: Optional[bool] = None
    # The reference videos the clip follows (Seedance 2.x; a model that takes none leaves them out, said).
    reference_videos: list[VideoReferenceRef] = Field(default_factory=list, max_length=5)
    # The reference audio the clip follows (Seedance 2.x; a model that takes none starts nothing, said).
    reference_audios: list[VideoAudioRef] = Field(default_factory=list, max_length=5)
    # A post's video Edit: the board post (its session post id) the new clip goes on, taking the
    # place of that post's video ``replace_media_id`` — the swap the card's Regenerate made. Only the Edit's send.
    replace_post_id: Optional[str] = Field(default=None, max_length=64)
    replace_media_id: Optional[uuid.UUID] = None
    # Sent from the Create video window: a video is what the message is for, and the agent is told so.
    asked: Optional[bool] = None


class ReplySendItem(BaseModel):
    """One ticked comment of a ``reply_offer`` card's Send: the comment's id and the
    reply text as the card's field holds it (edited or not)."""

    reply_to: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=MAX_CHAT_MESSAGE_CHARS)


class SendMessageRequest(BaseModel):
    """Schema for sending a message to an existing session.

    Config fields are tri-state, resolved by ``model_fields_set`` in
    ``send_message_route``: a key that is **absent** leaves the session's current
    value alone, and a key present as **null** (``[]`` for ``languages``) clears
    it. Both are needed — the drawer's Clear buttons and the "Accounts" option
    used to send nothing at all, so clearing a post type / length / language /
    account was silently dropped and the agent kept the stale value.
    """

    message: str = Field(max_length=MAX_CHAT_MESSAGE_CHARS)
    post_type: Optional[DropdownOption] = None
    model: Optional[ModelOption] = None
    # ``model`` is this turn's alone ("Recreate with Grok"): the chat keeps its own model,
    # put back when the turn ends (``constants.MODEL_BEFORE_ONE_OFF_KEY``).
    model_once: bool = False
    # The message is the composer's quick-action sentences alone ("Rewrite only the opening line…"), no word of the
    # user's: the reply keeps the chat's language (``constants.TURN_READY_TEXT_KEY``).
    ready_text: bool = False
    char_limit: Optional[int] = Field(
        default=None, ge=MIN_CHAR_LIMIT, le=MAX_CHAR_LIMIT
    )
    languages: Optional[list[DropdownOption]] = Field(
        default=None, max_length=MAX_LANGUAGE_OPTIONS
    )
    social_connection_id: Optional[uuid.UUID] = None
    # The chat's accounts, the main one first; tri-state like the rest ([] or null
    # clears them). Absent, a social_connection_id naming the current main account
    # keeps the extra ones (services/sessions/accounts.py).
    social_connection_ids: Optional[list[uuid.UUID]] = Field(default=None, max_length=10)
    timezone: Optional[str] = Field(default=None, max_length=64)
    # What a button asked this turn for. Per turn: a turn without it clears it.
    # "recreate": Studio's Recreate button — archive the selected post (or, with none
    # selected, every post) and write replacements. "archive_posts": the archive offer's
    # button under a reply (`offer_id`) — archive exactly the posts that reply offered and
    # that can still go. These two are the only way a Studio turn archives a post: no typed
    # text, page, paste or model output can authorize it (`agents/graph/pipeline/archive_offer.py`).
    # The agent never deletes a post forever.
    # "translate": Studio's Translate quick action with no post selected — one
    # translation of each original per `translate_languages` entry
    # (`agents/graph/pipeline/edit_planner_recovery._quick_translation_operations`).
    # "queue_post" / "offer_publish" / "save_post": the Studio post card's placing button
    # for the board post in `post_ids` — its accounts' next free slot, published
    # now (the app asks first, naming the accounts), a draft.
    # "generate_image": the chat composer's Generate image — an image turn (`image`), the
    # one button turn that takes photos (`attachment_ids`, numbered in the user bubble).
    # "reply_send": the Send button of a `reply_offer` card — send the selected `replies`
    # of the offer `offer_id`, re-checked; the only way a chat answers a comment, a typed
    # "yes" never does (`services/studio_replies.confirm`).
    # "format_post": the chat post card's Format — fix and format the one board post in
    # `post_ids` by the fast formatter, no other model (`graph/format_post.py`).
    # "connector_approval": a `connector_approval` card's Approve, Deny or Always allow
    # (`connector_decision`) for its pending connector call `offer_id` — the only way a
    # connector's write runs (`agents/graph/agent_v2/connector_approval.py`).
    # "generate_video": the chat composer's Generate video — a video turn (`video`), which takes
    # photos too; the message is written and its video started at the send, no agent turn runs.
    intent: Optional[
        Literal[
            "recreate", "archive_posts", "translate",
            "queue_post", "offer_publish", "save_post", "generate_image",
            "reply_send", "format_post", "connector_approval", "generate_video",
        ]
    ] = None
    # The image a "generate_image" turn makes; required with that intent, refused otherwise.
    image: Optional[ImageTurnRequest] = None
    # The video a "generate_video" turn makes; required with that intent, refused otherwise.
    video: Optional[VideoTurnRequest] = None
    # The image settings an image this turn draws takes (the user's kept ones, sent with
    # every message); absent, the defaults.
    image_defaults: Optional[ImageDefaults] = None
    # The video settings a video this turn's agent starts takes (the composer's Video pill, sent with
    # every message); absent, the model's defaults.
    video_defaults: Optional[VideoDefaults] = None
    # The one board post a placing-button turn acts on.
    post_ids: Optional[list[str]] = Field(default=None, max_length=100)
    # The accounts a placing-button turn acts on: the card's version tab when another
    # of its accounts is already placed or out; omitted, all the post's accounts.
    connection_ids: Optional[list[str]] = Field(default=None, max_length=20)
    # The archive offer an "archive_posts" click spends; the reply offer a "reply_send"
    # click answers from.
    offer_id: Optional[str] = Field(default=None, max_length=64)
    # A "reply_send" click's replies: the ticked comments of the card, each with its
    # (possibly edited) text; required with that intent, refused with any other.
    replies: Optional[list[ReplySendItem]] = Field(default=None, max_length=10)
    # The languages a "translate" turn adds, as the quick action picked them.
    translate_languages: Optional[list[DropdownOption]] = Field(
        default=None, max_length=MAX_LANGUAGE_OPTIONS
    )
    # The app's UI language ("en", "uk"). Optional: an older client omits it.
    # Studio uses it only to break a tie when a message reads as two languages
    # sharing a script (Ukrainian vs Russian); other surfaces
    # ignore it. A malformed value is dropped, never a reason to refuse the message.
    ui_locale: Optional[str] = Field(default=None, max_length=35)
    # Photos this turn sends: confirmed chat photos (POST /api/chat-attachments),
    # unsent or already this chat's. With photos ``message`` may be empty; a button
    # turn (``intent``) takes none, but for "generate_image" and "generate_video".
    attachment_ids: Optional[list[uuid.UUID]] = Field(default=None, max_length=MAX_CHAT_PHOTOS_PER_TURN)
    # Documents this turn sends (PDF, DOCX, TXT, MD): confirmed chat documents, their text read at
    # the confirm. Apart from ``attachment_ids``: a document is material, never a post's media. With documents
    # ``message`` may be empty; a button turn takes none.
    document_ids: Optional[list[uuid.UUID]] = Field(default=None, max_length=5)
    # The user's saved posts (draft or scheduled) this turn brings: each is put on the board linked to its post, so
    # what the chat changes is changed there (``services/sessions/attached_posts.py``). Never with a button, whose
    # card is ``post_ids``.
    draft_ids: Optional[list[uuid.UUID]] = Field(default=None, max_length=5)
    # The client's own id for this turn, echoed on its user message
    # (``ChatMessage.client_turn_id``) so the page can swap its optimistic bubble.
    client_turn_id: Optional[str] = Field(default=None, max_length=64)
    # The user's skills (their /slug chips) for this turn alone; a foreign or unknown id
    # is dropped. The router may add more by their descriptions (agents/shared/turn_skills.py).
    skill_ids: list[uuid.UUID] = Field(default_factory=list, max_length=5)
    # A "connector_approval" click: the user's answer to the approval card ``offer_id`` (its pending call).
    connector_decision: Optional[Literal["approve", "deny", "approve_always"]] = None

    @model_validator(mode="after")
    def _photos_never_with_a_button(self) -> "SendMessageRequest":
        if self.attachment_ids and self.intent and self.intent not in ("generate_image", "generate_video"):
            raise ValueError("Photos cannot be sent with a button action.")
        if self.document_ids and self.intent:
            raise ValueError("Documents cannot be sent with a button action.")
        if self.draft_ids and self.intent:
            raise ValueError("Posts cannot be sent with a button action.")
        if (self.intent == "generate_image") != (self.image is not None):
            raise ValueError("An image turn needs its image, and only an image turn takes one.")
        if (self.intent == "generate_video") != (self.video is not None):
            raise ValueError("A video turn needs its video, and only a video turn takes one.")
        if (self.intent == "reply_send") != bool(self.replies):
            raise ValueError("A reply send needs its replies, and only a reply send takes them.")
        if self.intent == "reply_send" and not self.offer_id:
            raise ValueError("A reply send needs the offer it answers from.")
        if self.intent == "format_post" and len([i for i in self.post_ids or [] if i]) != 1:
            raise ValueError("A format needs the one post it formats.")
        if (self.intent == "connector_approval") != (self.connector_decision is not None):
            raise ValueError("A connector approval needs its decision, and only it takes one.")
        if self.intent == "connector_approval" and not self.offer_id:
            raise ValueError("A connector approval needs the card it answers.")
        if self.image is not None and not self.message.strip():
            # The user's bubble is the prompt.
            self.message = self.image.prompt.strip()[:MAX_CHAT_MESSAGE_CHARS]
        return self

    @field_validator("ui_locale", mode="before")
    @classmethod
    def _primary_language_subtag(cls, value: object) -> Optional[str]:
        if not isinstance(value, str):
            return None
        primary = value.strip().split("-")[0].split("_")[0].casefold()
        return primary if primary.isascii() and primary.isalpha() and 2 <= len(primary) <= 3 else None




class UpdateSessionPostRequest(BaseModel):
    """Schema for inline editing a post directly.

    Only fields explicitly set in the request body are applied. Per-account
    fields (topic_tag/community_id/share_with_followers) are stored keyed by
    social_connection_id in the post's per_connection_settings map.
    """

    post: Optional[str] = None
    # Full ordered thread parts (part 1 first). Replace-all: when provided it
    # becomes the new set of parts. Single entry converts a thread back to one
    # post. Each part carries its own `media_ids`; when a shadow DB post exists
    # those are re-homed onto the matching part (so each part keeps its media).
    parts: Optional[list[PartInput]] = None
    topic_tag: Optional[str] = None
    community_id: Optional[str] = None
    share_with_followers: Optional[bool] = None
    is_ghost: Optional[bool] = None
    social_connection_id: Optional[str] = None
    event_date: Optional[datetime] = None
    connection_content_overrides: Optional[dict[str, Optional[str]]] = None
    connection_parts_overrides: Optional[
        dict[str, Optional[list[dict[str, str]]]]
    ] = None
    connection_platform_settings: Optional[
        dict[uuid.UUID, ConnectionPlatformSettingsInput]
    ] = Field(default=None, max_length=20)
    # Replace-all: the accounts the card is for, as the composer's ticked channels
    # (``post_variants.mark_draft_targets``: every one but the main is marked, every
    # other entry loses its mark). Omitted leaves them as they are.
    # At most MAX_DRAFT_ACCOUNTS, the one per-post cap of every surface.
    target_connection_ids: Optional[list[uuid.UUID]] = Field(default=None, max_length=10)
    # Pictures that take an attachment's place with this save (``UpdatePostRequest.media_swaps``).
    media_swaps: Optional[list[MediaSwap]] = Field(default=None, max_length=80)


class SplitToFitRequest(UpdateSessionPostRequest):
    """A card edit code made itself ("Split to fit", the chat's split fix): the post's words, split where they
    break. The account's version it writes is not the user's own text (``card_edit._mark_own_versions``), so it
    follows later agent edits of the shared text (``edit_versions.followers``). Never a request body."""


class SetChatAccountsRequest(BaseModel):
    """The chat's default accounts ("Write for"): ``social_connection_ids`` (the main one first)
    replaces it; else ``add`` / ``remove`` change it as the server holds it. No post moves."""

    social_connection_ids: Optional[list[uuid.UUID]] = Field(default=None, max_length=20)
    add: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    remove: list[uuid.UUID] = Field(default_factory=list, max_length=20)


class FitSessionPostRequest(BaseModel):
    """Split a post's parts to fit the per-post limit of the account it publishes to."""

    social_connection_id: uuid.UUID


class SelectSessionPostRequest(BaseModel):
    """The posts selected on a chat's board: ``post_ids`` the whole selection, [] none. A tab
    opened before it sends ``post_id`` (one post, None to deselect), read when ``post_ids`` is not sent."""

    post_ids: Optional[list[str]] = Field(default=None, max_length=50)
    post_id: Optional[str] = None


class EventResponse(BaseModel):
    """Schema for a session event (message in conversation)."""

    model_config = ConfigDict(from_attributes=True)

    author: str
    content: str
    timestamp: datetime


class SessionResponse(BaseModel):
    """Schema for session list item response."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    last_message: Optional[str] = None
    name: Optional[str] = None
    mode: Optional[DropdownOption] = None
    model: Optional[ModelOption] = None
    social_connection_id: Optional[str] = None
    social_connection_platform: Optional[str] = None
    social_connection_username: Optional[str] = None
    social_connection_avatar_url: Optional[str] = None
    studio_source: Optional[StudioSource] = None
    surface: StudioSurface = "posts"


class PaginatedSessionsResponse(BaseModel):
    """Schema for paginated session list response."""

    sessions: list[SessionResponse]
    next_cursor: Optional[str] = None
    has_more: bool = False


class GeneratedSessionPostResponse(BaseModel):
    """Schema for the generated post content."""

    post: str


class DeliveryTime(BaseModel):
    """One account's queued delivery time, read from the calendar."""

    connection_id: str
    at: datetime


class DeliveryOutcome(BaseModel):
    """One account of a receipt no longer queued while others still are: cancelled,
    or sent (read from the calendar, ``sessions/board_view.py``)."""

    connection_id: str
    status: Literal["cancelled", "publishing", "published", "failed"]


class StudioPaceWarning(BaseModel):
    """One account a Studio publish now would post to sooner than its pace
    (``mcp/pace_ops.pace_for``): the user is warned, never refused. ``code`` is the
    pace rule (``posting_too_often``, ``daily_post_limit``, ``duplicate_content``,
    the reply lane's two), ``next_allowed_at`` the earliest paced time, and
    ``minutes_ago`` how long ago the clashing post went out, when it is a past one."""

    connection_id: str
    code: str
    next_allowed_at: Optional[datetime] = None
    minutes_ago: Optional[int] = None


class PlacementPublish(BaseModel):
    """An account's newest Publish now of a board post: the id its status read
    takes and when it was asked for."""

    task_id: str
    connection_id: str
    at: datetime


class SessionPostPlacement(BaseModel):
    """Where the draft a board post was saved as stands: the card's status
    line. Written by the SCHEDULE branch (``graph/pipeline/schedule_board.py``) and
    refreshed from the calendar by the session's GET (``sessions/board_view.py``).
    ``published``: it went out — the card offers no Queue or Publish any more."""

    state: Literal["draft_saved", "queued", "scheduled", "publishing", "published", "failed"]
    at: Optional[datetime] = None
    connection_ids: list[str] = []
    post_id: Optional[str] = None
    # Queued: each account's own time from its delivery (accounts moved apart differ).
    times: list[DeliveryTime] = []
    # Failed: a thread that went out only in part — a fresh Queue would repeat its live
    # parts, so the card offers only the Retry that resumes it (``board_view``).
    partial: bool = False
    # Each account the card already went out to, is going out to or reached only in
    # part — as its shadow or its saved draft: that version tab reads it, never a Queue
    # (``board_view``); the other accounts' tabs offer their own.
    sent: dict[str, Literal["publishing", "published", "partial"]] = {}
    # The post that went out, the saved draft or the card's own shadow: what Open and
    # "Add a comment…" on the card act on. Null while no account is out.
    published_post_id: Optional[str] = None
    # Each account whose thread is part-way out, its next part waiting for its delay.
    waiting: dict[str, NextPartResponse] = {}
    # {connection_id: post_id} of each account whose delivery still waits and can be stopped
    # (``publish/stop_waiting``), the post being the saved draft or the card's own shadow.
    stoppable: dict[str, str] = {}
    # The post's Publish now deliveries: one sent from its card gets its line in the
    # chat, where it was sent, as one the chat itself sent has its card.
    publishes: list[PlacementPublish] = []
    # Published: Postory has since deleted every copy that went out from its platform
    # ("Delete from X") — the card says so (``board_view``).
    deleted: bool = False


class SessionPost(BaseModel):
    """Schema for a stored post in session state."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    post: str
    # When the post is a thread, all ordered parts (part 1 == `post`). None for
    # single posts.
    parts: Optional[list[str]] = None
    part_delays: Optional[list[Optional[int]]] = None
    is_thread: bool = False
    created_at: datetime
    updated_at: datetime
    archived_at: Optional[datetime] = None
    parent_id: Optional[str] = None  # ID of the original (first) post in the chain
    model: Optional[str] = None  # Model slug that generated this post
    content_platform: Optional[str] = None  # Platform intent saved by the writer
    db_post_id: Optional[str] = None
    # The draft this board post was saved as (Studio): from then on its parts and media live there.
    saved_draft_id: Optional[str] = None
    topic_tag: Optional[str] = None
    community_id: Optional[str] = None
    share_with_followers: bool = True
    is_ghost: bool = False
    social_connection_id: Optional[str] = None  # Per-post social connection override
    # The user took every account off the card (Edit & Schedule, none ticked):
    # it is for no account, not the chat's — set and cleared by the card's
    # ``target_connection_ids`` (``sessions/posts._apply_targets``).
    accounts_cleared: bool = False
    per_connection_settings: dict = {}  # Per-connection copy + platform settings
    placement: Optional[SessionPostPlacement] = None  # Its saved draft's standing (Studio)
    # Bumped when chat photos go onto the card (the agent, or the photo viewer's
    # "Add to post"): the card re-reads its media (chat_attachments/attach).
    media_rev: int = 0


class SessionPostsState(BaseModel):
    """Schema for posts state stored in session."""

    posts: list[SessionPost] = []
    selected_post_id: Optional[str] = None


class AccountSourceRef(BaseModel):
    """What account data a Studio reply read, never the data (``sessions/account_sources.py``)."""

    account_id: str
    platform: Optional[str] = None
    username: Optional[str] = None
    kind: Literal["performance", "top_posts", "received_replies"]
    days: Optional[int] = None  # days back the read covered
    # The local days (YYYY-MM-DD) of a named span ("in October"); none for a read of days back.
    since: Optional[str] = None
    until: Optional[str] = None
    count: Optional[int] = None  # items read; none for the numbers
    # When the account's data it read was last refreshed (ISO); none when never.
    refreshed_at: Optional[str] = None


class KbSourceRef(BaseModel):
    """A source an answer grounded on (web search; older chats also hold knowledge-base sources)."""

    source_id: str
    title: str = ""
    url: Optional[str] = None
    tags: list[str] = []


class PublishPreviewMedia(BaseModel):
    """One attachment of a ``publish_offer`` version's part: what the card shows as a thumbnail."""

    id: str
    url: Optional[str] = None
    mime_type: Optional[str] = None
    # Displayed size, when the file's row knows it (``mcp/publish_preview._preview``).
    width: Optional[int] = None
    height: Optional[int] = None


class PublishPreviewPart(BaseModel):
    """One part of a ``publish_offer`` version, in delivery order; ``kind`` is
    ``finisher`` or ``comment`` for the plan's extras, absent for a thread part."""

    text: str = ""
    kind: Optional[str] = None
    media: list[PublishPreviewMedia] = []


class PublishPreview(BaseModel):
    """One version a ``publish_offer`` sends: the accounts that get it
    (``connection_ids``, ``label`` "X @handle, Bluesky @handle") and its full parts."""

    connection_ids: list[str] = []
    label: str = ""
    parts: list[PublishPreviewPart] = []


class ImageCardReference(BaseModel):
    """An input photo of an ``image`` or ``image_offer`` card: a chat photo (its chat number ``n``) or a post's media."""

    kind: Literal["chat_photo", "post_media"]
    id: str
    n: Optional[int] = None
    url: Optional[str] = None
    #: ``"example"``: a photo the image followed as an example (its look and format), not changed;
    #: None: a base the image was made from.
    role: Optional[Literal["example"]] = None


class ImageOfferTarget(BaseModel):
    """Where an ``image_offer`` card's image goes: a board post (``session_post_id``) or the chat."""

    kind: Literal["post", "chat"]
    session_post_id: Optional[str] = None


class ImageOfferReplacePlace(BaseModel):
    """Which of its post's images an ``image_offer`` replaces, when it was offered: the
    ``index``-th of the post's ``count`` images (both 1-based, in the post's order)."""

    index: int
    count: int


class CarouselSlideNow(BaseModel):
    """A carousel slide as it stands on its post (read on the GET): the image there
    now — the slide's own draw or a later redo of it — and its place among the post's media (0-based)."""

    media_id: str
    position: Optional[int] = None
    chat_photo_id: Optional[str] = None
    photo_n: Optional[int] = None
    image_url: Optional[str] = None


class ImageCardElement(BaseModel):
    """The user's element an ``image`` card's photo is a file of (read on the GET): the card's Edit element."""

    id: str
    slug: str
    name: str


class ImageCardPlacement(BaseModel):
    """Where an ``image`` card's image went: the board post (``session_post_id``, its
    number on the board then) and the media it became there; ``replaced_media_id`` the
    image it took the place of; ``part`` the thread part it is on (1-based; None on a
    single post: ``images.chat_turn.thread_part``)."""

    session_post_id: str
    number: Optional[int] = None
    media_id: Optional[str] = None
    replaced_media_id: Optional[str] = None
    part: Optional[int] = None


class VideoCardGeneration(BaseModel):
    """The generation a ``video_offer`` card's click made, or a ``video`` card's (read on the GET,
    ``sessions/video_offers``): its ``status`` (``queued`` | ``running`` | ``finalizing`` |
    ``succeeded`` | ``failed``), a failure's ``error_code`` (none charged), the price shown and what
    it was charged."""

    id: str
    status: str
    error_code: Optional[str] = None
    price_credits: float = 0
    credits_charged: float = 0
    #: When it was asked for: the card's timer counts from it, a reload mid-make too (none on a
    #: start refused before any row, or a card from before it).
    created_at: Optional[datetime] = None
    #: About how long it takes from ``created_at`` to done, in seconds (``videos.models.expected_seconds``):
    #: the progress bar's full length (none on a refused start or an older card).
    expected_seconds: Optional[int] = None
    #: A video edit refused by its hourly limit (``error_code`` ``rate_limited``): when the next one can start.
    retry_at: Optional[datetime] = None


class VideoCardFrame(BaseModel):
    """A start or end photo of a video card: a chat photo (``n`` its chat number), a post's media or a
    library file — the reference ``POST /api/videos/generate`` takes back (``kind``, ``id``)."""

    kind: Literal["chat_photo", "post_media", "library"]
    id: str
    n: Optional[int] = None
    url: Optional[str] = None


class VideoCardReference(BaseModel):
    """A reference video of a video card — what ``POST /api/videos/generate`` takes back (``kind``, ``id``) —
    with its length as priced (``seconds``; none before the start); a chat video's chat number ``n`` ("Video 6")."""

    kind: Literal["library", "post_media", "chat_video"]
    id: str
    seconds: Optional[float] = None
    n: Optional[int] = None
    #: An edit's part (``videos.edit``): the seconds of that video it keeps; none: its start / its end.
    start: Optional[float] = None
    end: Optional[float] = None
    #: An upscale's clip: its frame before, so the card says "480p → 1080p".
    width: Optional[int] = None
    height: Optional[int] = None
    #: Where it plays, read on the GET (``sessions/video_offers``); none once the file is gone.
    url: Optional[str] = None


class VideoCardSeries(BaseModel):
    """A video made in parts: its short title and which part of how many this card is — a made part
    offers the next one, the last a join."""

    title: str = ""
    part: int
    of: int


class VideoCardAudio(BaseModel):
    """A reference audio of a video card — what ``POST /api/videos/generate`` takes back (``kind``, ``id``) — with
    its length and file name once read; an audio sent in the chat (``chat_audio``) with its chat number ``n``
    ("Audio 7")."""

    kind: Literal["library", "post_media", "chat_audio"]
    id: str
    seconds: Optional[float] = None
    name: Optional[str] = None
    n: Optional[int] = None
    #: Where it plays, read on the GET; none once the file is gone.
    url: Optional[str] = None


class VideoCard(BaseModel):
    """A ``video_offer`` or ``video`` card's clip (``graph/pipeline/video_offer_card``,
    ``services/videos/chat``).

    The inputs — what the offer's Generate starts and a Regenerate starts again: ``prompt``,
    ``model``, ``aspect``, ``duration_s``, ``resolution``, ``sound``, ``start_frame`` /
    ``end_frame``, ``target`` (``chat``, or ``post`` with ``post_id`` — the draft — and the board's
    ``session_post_id``) and ``price_credits``, the most it charges. Read on the GET: ``generation``
    (the offer's newest click, or the card's own), and once made the chat's video it became
    (``chat_attachment_id``, ``video_n``: "Video N"), its file (``url``, ``poster_url`` — none yet —,
    ``duration_seconds``, ``width``, ``height``; no ``url`` once deleted), a post target's outcome
    (``placed``, ``place_reason``: ``post_unavailable`` | ``part_gone`` | ``media_rules`` |
    ``replace_gone`` | ``replace_failed``) and ``placed_on``, every board post holding it now."""

    prompt: str = ""
    model: str
    aspect: str
    duration_s: int
    resolution: str
    sound: bool = True
    start_frame: Optional[VideoCardFrame] = None
    end_frame: Optional[VideoCardFrame] = None
    # The reference videos it follows (Seedance 2.x), as made — a Regenerate sends them back (kind, id).
    reference_videos: list[VideoCardReference] = Field(default_factory=list)
    # The chat video it continues from its end: its Generate and Regenerate send it back (kind, id).
    continue_video: Optional[VideoCardReference] = None
    # The photos of things it shows — a logo, a product (Seedance 2.x), never frames: a Generate or
    # Regenerate sends them back (kind, id).
    reference_photos: list[VideoCardFrame] = Field(default_factory=list)
    # The audio it follows (Seedance 2.x): a Generate or Regenerate sends it back (kind, id).
    reference_audios: list[VideoCardAudio] = Field(default_factory=list)
    # A checked offer's set, frozen when it was made: who is who among its reference photos and videos
    # (the user's Elements), and the elements' files it leaves out. Its Generate sends exactly that set.
    element_map: list[VideoCardElement] = Field(default_factory=list)
    left_out: list[VideoCardLeftOut] = Field(default_factory=list)
    target: Literal["chat", "post"] = "chat"
    post_id: Optional[str] = None
    session_post_id: Optional[str] = None
    # A post target's video the new one takes the place of (a post video's Edit): its Generate sends it.
    replace_media_id: Optional[str] = None
    price_credits: int = 0
    # A part of a video in parts: the agent's ``video`` action names it.
    series: Optional[VideoCardSeries] = None
    # A ``video_offer`` of a ``confirm_first`` model (Seedance 2.x): nothing started on the ask. Its
    # ``sent_prompt`` is the prompt the model would get, written at the ask (the writer, the skills); its Generate
    # sends it (or the user's edit of it) with ``prompt_as_is`` and the ``skill_ids`` it was written with.
    confirm: bool = False
    sent_prompt: Optional[str] = None
    skill_ids: list[str] = Field(default_factory=list)
    generation: Optional[VideoCardGeneration] = None
    chat_attachment_id: Optional[str] = None
    video_n: Optional[int] = None
    url: Optional[str] = None
    poster_url: Optional[str] = None
    duration_seconds: Optional[float] = None
    width: Optional[int] = None
    height: Optional[int] = None
    placed: Optional[bool] = None
    place_reason: Optional[str] = None
    placed_on: list[ImageCardPlacement] = []


class ReplyCardItem(BaseModel):
    """One comment of a ``reply_offer`` card, or one reply of a ``reply_status`` card.

    ``reply_offer``: ``reply_to`` (the comment's id), ``author`` (handle),
    ``author_name``, ``comment`` (its text), ``parent_id`` / ``parent_preview`` (our post
    it answers, ≤200 chars), ``draft`` (our reply), ``answered`` (it already has an
    answer: no checkbox), ``issue`` (null, or why this reply cannot go as it is).
    ``reply_status``: ``reply_to``, ``post_id``, ``scheduled_post_id`` (a queued one's
    ``scheduled_posts`` row, what its cancel takes), ``status``, ``at`` (a queued
    one's time), ``url`` (when known), ``code`` (a failure's)."""

    reply_to: str
    author: Optional[str] = None
    author_name: Optional[str] = None
    comment: Optional[str] = None
    parent_id: Optional[str] = None
    parent_preview: Optional[str] = None
    draft: Optional[str] = None
    answered: bool = False
    issue: Optional[str] = None
    post_id: Optional[str] = None
    scheduled_post_id: Optional[str] = None
    status: Optional[Literal["publishing", "published", "queued", "failed"]] = None
    at: Optional[datetime] = None
    url: Optional[str] = None
    code: Optional[str] = None


class SettingSkill(BaseModel):
    """A saved skill as a ``settings_change`` card shows it (and its Undo restores it)."""

    id: Optional[str] = None
    slug: str = ""
    name: str = ""
    description: str = ""
    instructions: str = ""
    kind: str = "general"
    # Use automatically; null on a card before it.
    auto_apply: Optional[bool] = None
    always: bool = False
    # On or off (the chat turns it); null on a card from before.
    enabled: Optional[bool] = None
    # Its cover's library file.
    cover_asset_id: Optional[str] = None


class SettingElement(BaseModel):
    """An element as a ``settings_change`` card shows it (and its Undo restores it)."""

    id: Optional[str] = None
    slug: str = ""
    name: str = ""
    #: None on a card saved before categories.
    category: Optional[str] = None
    text: str = ""
    asset_ids: list[str] = []


class SettingChange(BaseModel):
    """What a typed ask changed in the user's settings (
    ``services/settings_changes``): ``what`` — ``instructions`` (``section`` writer ·
    assistant · account, its text ``before_text`` → ``after_text``; ``before_on`` the
    section's switch before), ``voice`` (writing in the user's style on ``account``:
    ``before_on`` → ``after_on``) or ``skill`` (``skill_before`` → ``skill_after``: a new
    skill has no before, a deleted one no after), ``element`` (an element, ``element_before`` →
    ``element_after`` likewise), ``posting_times`` (an account's posting
    times, their switch and finisher, said plainly in ``before_text`` → ``after_text``); an
    account's ``bio`` · ``writing_profile`` · ``posting_language`` are ``instructions``
    sections; ``media`` (the media library, ``media_op`` folder_made ·
    folder_renamed · folder_deleted · files · settings · photos_saved, ``name`` the folder or files, said in
    ``before_text`` → ``after_text``; ``undoable`` false: no Undo). ``undone`` once its Undo restored it."""

    what: Literal["instructions", "voice", "skill", "element", "posting_times", "media"]
    media_op: Optional[Literal["folder_made", "folder_renamed", "folder_deleted", "files", "settings",
                               "photos_saved"]] = None
    name: Optional[str] = None
    undoable: Optional[bool] = None
    section: Optional[Literal["writer", "assistant", "account", "bio", "writing_profile", "posting_language"]] = None
    connection_id: Optional[str] = None
    account: Optional[str] = None
    before_text: Optional[str] = None
    after_text: Optional[str] = None
    before_on: Optional[bool] = None
    after_on: Optional[bool] = None
    skill_before: Optional[SettingSkill] = None
    skill_after: Optional[SettingSkill] = None
    element_before: Optional[SettingElement] = None
    element_after: Optional[SettingElement] = None
    undone: bool = False

    @model_validator(mode="before")
    @classmethod
    def _legacy_brand(cls, data: Any) -> Any:
        """A card saved before Elements says ``brand``, ``brand_before``, ``brand_after``."""
        if isinstance(data, dict) and data.get("what") == "brand":
            data = {**data, "what": "element", "element_before": data.get("brand_before"),
                    "element_after": data.get("brand_after")}
        return data


class SetupChangeRow(BaseModel):
    """One account's change on a ``setup_change`` card (``pipeline/setup_receipt``):
    ``added`` · ``removed`` (``cancelled_at``: the queued delivery it cancelled) · ``own_text`` ·
    ``shared_text`` · ``settings`` (``keys``: the network settings set or cleared)."""

    connection_id: str
    change: Literal["added", "removed", "own_text", "shared_text", "settings"]
    keys: list[str] = []
    cancelled_at: Optional[datetime] = None


class CardFocus(BaseModel):
    """Where a turn's change lands on the board: the work panel brings card ``post_id``
    into view, flashes it and opens ``account_id``'s tab — its settings strip for ``panel="settings"``."""

    post_id: str
    account_id: Optional[str] = None
    panel: Literal["settings", "text", "accounts"]


class ConnectorVoice(BaseModel):
    """The named voice a connector's speech was made in (its text_to_speech's ``voice_id``): a voice
    Element made of the file says it in its text, so a later chat speaks in it again."""

    connector: str = Field(description="The connection's name, e.g. MiniMax.")
    voice_id: str = Field(description="The connector's own voice id, e.g. English_CalmWoman.")


class SavedMediaFile(BaseModel):
    """One file a ``media_saved`` card shows: saved to the user's Media from a connector, or a video's
    still that is only the chat's (``asset_id`` None: no library file)."""

    asset_id: Optional[str] = None
    name: str
    media_type: str
    duration_seconds: Optional[float] = None
    url: Optional[str] = None
    #: A file that is also a chat photo (a video's saved frame): its id and "Photo N", for the work panel's Media tab.
    chat_photo_id: Optional[str] = None
    photo_n: Optional[int] = None
    #: An audio's number in the chat, "Audio N" (``chat_attachments.library_audio``).
    audio_n: Optional[int] = None
    width: Optional[int] = None
    height: Optional[int] = None
    #: An image shown at its own shape, not as a row: a picture put on a background or a video's still is the reply itself.
    large: bool = False
    #: The named voice it was spoken in, when a connector's text_to_speech made it.
    voice: Optional[ConnectorVoice] = None


class ConnectorApproval(BaseModel):
    """A ``connector_approval`` card's call: what the agent asked a connector to do.

    ``connection_id`` and ``connector`` (its name) say where; ``tool`` the server's own tool name; ``args``
    the call's arguments as the model gave them (a write runs exactly these, once). ``destructive``: the
    tool may delete or overwrite — its "Always allow" is never offered (``can_always``). ``status`` as it
    stands now (re-read on the GET): ``pending`` · ``approved`` · ``executing`` · ``done`` · ``denied`` ·
    ``expired`` · ``stale`` (the tool or the sign-in changed since: ask again)."""

    connection_id: str
    connector: str
    provider_slug: Optional[str] = None
    tool: str
    args: dict = {}
    destructive: bool = False
    can_always: bool = True
    status: str = "pending"


class ActionCard(BaseModel):
    """What a Studio action did, under the reply that did it (``ChatMessage.cards``).

    Written by the SCHEDULE branch from its structured results, never from the reply's
    words (``agents/graph/schedule_finalize.py``); the chat shows each as one receipt
    line. ``kind``:

    * ``receipt`` — ``action`` happened to ``post_id`` (the saved draft) for
      ``connection_ids``: ``draft_saved`` · ``scheduled`` (a time the user named) ·
      ``queued`` (the account's next free slot) · ``moved`` · ``cancelled`` ·
      ``archived`` · ``restored`` · ``opened`` (put on the board); ``scheduled_post_ids``
      are its deliveries, ``at`` their time; ``preview`` the post's start and ``status``
      where it stands now (``draft`` · ``scheduled`` · ``archived``): the chat shows the
      post as a compact card, and the side panel opens on it at the turn's end — its plan
      item, its board card (``session_post_id``: restored, opened) or, archived, the chat's
      archive;
    * ``plan`` — the user asked to see their calendar (``focus="calendar"``) or free
      slots (``"slots"``) for ``range_from``..``range_to``: the work panel's Plan tab
      opens there, not a card in the feed;
    * ``failure`` — ``code`` refused ``action`` on ``post_id``; a pace refusal carries
      ``next_allowed_at`` (the "schedule then" button), a preflight its ``issues``;
    * ``image_offer`` — an image the agent offers (``graph/pipeline/image_offer_card``):
      ``prompt`` with ``model`` for at most ``price_credits`` (the with-photos price
      when it has ``references``), shaped ``aspect`` ("match" with photos), going to
      ``target`` (a board post — also ``session_post_id`` — or the chat), in place of
      ``replace_media_id`` when set (``replace_place``: which of the post's images);
      ``offer_id`` keys the click. Its button sends the
      image turn with these fields; "Options…" opens the AI image dialog prefilled.
      An older card has no ``target``: its ``session_post_id`` is the target.
    * ``publish_offer`` — only in chats from before 2026-12-23, when a publish asked first
      by this card: what it offered (``preview`` or each version in ``previews``,
      ``connection_ids``, ``credits``), read-only now;
    * ``publish_status`` — the post went out to be published now
      (``services/studio_publish``); ``task_ids`` are what ``GET /api/publish-tasks/status`` polls.
    * ``image`` — an image turn's result (the composer's Generate image,
      ``agents/graph/pipeline/image_run.py``): ``generation`` (re-read on the GET),
      the chat photo it became (``chat_photo_id``, ``photo_n``), ``prompt``, ``model``,
      ``aspect``, ``references``, ``price_credits``; ``placed`` while it is on a post
      (re-read on the GET), ``replaced_on`` once a newer image took its place there; the
      turn's ``reason_code`` when it did not put it on one: ``no_target`` (the chat was the target) · ``post_full`` ·
      ``media_mix`` (the post's media must go alone) · ``post_unavailable`` (being
      published, or the copy failed) · ``post_gone`` (left the board, or its draft
      was deleted or published) · ``stopped`` (the turn was stopped or failed first).
      An image a turn was asked for and could not start has no ``generation`` and the
      refusal as its ``reason_code`` (nothing charged, its ``prompt``,
      ``model``, ``aspect``, ``references``, ``price_credits`` and ``target`` as it would
      have been drawn): ``credit_limit`` (the balance is short of ``price_credits``: Buy
      credits) · ``rate_limited`` (the hourly limit) · ``reference_unavailable`` (a base
      photo is gone) · ``not_started`` (another refusal).
    * ``video_offer`` — an AI video the agent offers (``graph/pipeline/video_offer_card``):
      ``video`` (:class:`VideoCard`) holds what one click makes and its price; ``offer_id`` keys the
      click — its Generate is ``POST /api/videos/generate`` with those inputs and ``offer_id`` (the
      idempotency key), "Options…" opens the AI video dialog prefilled. Nothing is made until then;
      on the GET ``video.generation`` is what the click made.
    * ``video`` — a finished AI video of the chat ("Video N"), a message of its own
      (``images.chat_turn.late``): ``video`` with its file, generation and where it is.

    * ``reply_offer`` — drafted answers to the user's comments on one channel
      (``services/studio_replies``), sent only by the card's Send
      (``intent="reply_send"`` with ``offer_id`` and the ticked ``replies`` with their
      texts): ``connection_id``, ``platform``, ``account`` ("Bluesky @handle"),
      ``max_chars`` (the network's reply limit), ``credits_per_reply``, ``credits`` (for
      the replies not ``answered``), ``expires_at`` (10 minutes); ``code`` null, or why a
      click sent nothing and refreshed the card (``credit_limit``, ``daily_cap``,
      ``too_long``, ``changed``, ``not_under_your_post``, …); ``needs_credit`` → Buy
      credits, with ``covers`` (how many replies the balance pays for: the card ticks only
      the first ``covers``; a fresh offer short of credit has ``code`` null); ``dismissed``
      once its Cancel deleted the drafts. ``replies``: per comment
      ``reply_to``, ``author``, ``author_name``, ``comment``, ``parent_id``,
      ``parent_preview`` (our post, ≤200 chars), ``draft`` (our reply), ``answered``
      (already has an answer: no checkbox) and ``issue`` (null or that reply's code);
    * ``settings_change`` — a setting this reply changed at the user's typed ask
      (``setting``: :class:`SettingChange`), its Undo ``POST
      /api/sessions/{id}/settings-changes/{offer_id}/undo``;
    * ``setup_change`` — what a turn changed in board post ``session_post_id``'s accounts, text
      versions or network settings (``setup_changes``, one row per account and kind), and
      ``card_focus``, where the work panel opens at the turn's end; its Undo ``POST
      /api/sessions/{id}/setup-changes/{offer_id}/undo`` takes back exactly that change
      (``undone`` once it ran, ``undo_note`` what did not come back,
      ``services/sessions/setup_card_undo``);
    * ``reply_status`` — what the Send did for the offer ``offer_id`` on ``connection_id``
      (``account``): ``credits`` charged, ``task_ids`` for ``GET /api/publish-tasks/status``,
      ``replies`` per reply ``reply_to``, ``post_id``, ``scheduled_post_id``, ``status`` (``publishing`` ·
      ``published`` · ``queued`` · ``failed``), ``at`` (a queued one's time), ``url``,
      ``code`` (a failure's). A queued reply is cancelled as a scheduled post (``scheduled_post_id``).
    * ``connector_approval`` — a write the agent asked a connected tool for (``connector``: the
      connection, the tool, its ``args``), which runs only on its Approve: ``intent="connector_approval"``
      with ``offer_id`` (the pending call) and ``connector_decision`` (``approve`` · ``deny`` ·
      ``approve_always``: the tool always runs from now on, then this call); ``expires_at`` (an hour).
    * ``media_saved`` — files this reply saved to the user's Media from a connector (``saved_files``: a
      connector's own file, or ``save_file`` on a link it gave): an audio plays in the chat.

    A ``failure`` with ``action="publish_now"`` is a refused publish (a preflight, an account
    to reconnect);
    with ``action="reply_send"``, a Send on an offer past its 10 minutes
    (``offer_expired``) or no longer live (``offer_spent``).
    """

    kind: Literal[
        "receipt", "plan", "failure", "publish_offer", "publish_status", "image_offer", "image",
        "reply_offer", "reply_status", "settings_change", "setup_change", "connector_approval", "media_saved",
        "video_offer", "video",
    ]
    action: Optional[str] = None
    code: Optional[str] = None
    # The saved draft (a ``posts`` row) and the board's session post it came from.
    post_id: Optional[str] = None
    session_post_id: Optional[str] = None
    scheduled_post_ids: list[str] = []
    connection_ids: list[str] = []
    at: Optional[datetime] = None
    next_allowed_at: Optional[datetime] = None
    focus: Optional[Literal["calendar", "slots"]] = None
    range_from: Optional[datetime] = None
    range_to: Optional[datetime] = None
    issues: list[str] = []
    # ``failure``: the account must be reconnected first (a Reconnect link under the reply).
    reconnect: bool = False
    # ``receipt``: where its post stands after the action.
    status: Optional[Literal["draft", "scheduled", "archived"]] = None
    # ``publish_offer`` (and an older ``publish_status``): the offer it is or answered;
    # ``image_offer``: its id, the idempotency key of its click.
    offer_id: Optional[str] = None
    preview: Optional[str] = None
    # ``publish_offer``: each version, when the accounts get different ones.
    previews: list[PublishPreview] = []
    credits: Optional[float] = None
    expires_at: Optional[datetime] = None
    task_ids: list[str] = []
    # ``publish_offer``: the accounts it would post to sooner than their pace.
    pace_warnings: list[StudioPaceWarning] = []
    prompt: Optional[str] = None  # ``image_offer``: what the user asked an image of
    # ``image``: the exact text the image model got beyond Postory's fixed template — the prompt
    # with the skills and post words sent after it; None on an older card: ``prompt``.
    sent_prompt: Optional[str] = None
    # ``image``: the user's own prompt, sent as they wrote it (no rewrite, no skills).
    verbatim: Optional[bool] = None
    # ``image_offer``: the model one click generates with and the most it charges.
    model: Optional[str] = None
    price_credits: Optional[int] = None
    # ``image_offer``: where its image goes, and the post media it takes the place of.
    target: Optional[ImageOfferTarget] = None
    replace_media_id: Optional[str] = None
    # ``image_offer`` with ``replace_media_id``: which of the post's images that is.
    replace_place: Optional[ImageOfferReplacePlace] = None
    # ``image_offer``, read on the GET: what its click made (``sessions/image_offers.py``);
    # ``image``: its generation, re-read on the GET the same way.
    generation: Optional[ImageOfferGeneration] = None
    # ``image``: the chat photo it became and that photo's chat number ("photo 3").
    chat_photo_id: Optional[str] = None
    photo_n: Optional[int] = None
    aspect: Optional[str] = None
    # ``image_offer``, ``image``: the resolution tier drawn (None on an older card: the model's default).
    resolution: Optional[str] = None
    # ``image`` refused ``credit_limit``: the cheaper tier of its model the balance covered then,
    # and its price (none: no tier fits — Buy credits only).
    affordable_resolution: Optional[str] = None
    affordable_price_credits: Optional[int] = None
    # ``image`` refused ``rate_limited``: when the hour's limit lets the next one start.
    retry_at: Optional[datetime] = None
    # ``image``, a carousel slide (``graph/pipeline/carousel_draw``): the deck it
    # belongs to (the chat shows a deck's cards as one strip), its 1-based place, and the
    # board post it was drawn for (a reload reads its copy on that post only).
    carousel_id: Optional[str] = None
    slide: Optional[int] = None
    carousel_post_id: Optional[str] = None
    # A slide as it stands on that post now (a redo's image, its place): the strip shows the deck so.
    slide_now: Optional[CarouselSlideNow] = None
    # ``image`` refused for a whole carousel: the slides it would have drawn.
    slides: Optional[int] = None
    references: list[ImageCardReference] = []
    # ``image``: where its image is now (read on the GET, ``sessions/image_offers``) —
    # the first board post holding it, put there by its turn or later (the agent, "Add
    # to post"); ``replaced_on`` the post a newer image took its place on, now on none.
    placed: Optional[ImageCardPlacement] = None
    replaced_on: Optional[ImageCardPlacement] = None
    # ``image``: every place it is on now; the board posts another version of it stands on and it does
    # not, that can still change (their ``media_id`` the version there); the chat photo it redraws or
    # changes; the chat photos that are versions of it, its own among them.
    placed_on: list[ImageCardPlacement] = []
    replaces_on: list[ImageCardPlacement] = []
    version_of: Optional[str] = None
    versions: list[str] = []
    # ``image``: drawn by the Create character or Create location skill — the card offers to save it as a Character
    # or Location element, and its line says so.
    save_as: Optional[Literal["character", "location"]] = None
    # ``image``, read on the GET: the element its photo is a file of — Edit element in place of Add.
    element: Optional[ImageCardElement] = None
    reason_code: Optional[
        Literal[
            "no_target", "post_full", "media_mix", "post_unavailable", "post_gone", "stopped",
            "credit_limit", "trial_limit", "rate_limited", "reference_unavailable", "not_started",
        ]
    ] = None
    # ``receipt``: where its deliveries stand now when that is no longer what it
    # said (read on the session's GET, ``sessions/board_view.py``) — a Cancel is
    # offered only while they are still queued; ``current_at`` the time they now go.
    # A ``publish_offer`` or pace ``failure`` reads ``scheduled`` / ``publishing`` /
    # ``published`` once its post is placed since (``board_view._placed_since``).
    current: Optional[Literal["cancelled", "moved", "scheduled", "publishing", "published", "failed"]] = None
    current_at: Optional[datetime] = None
    # ``receipt``, read on the GET: its deliveries still queued at the time it gave
    # them (what its Cancel takes back — one moved since by another action is that
    # action's), and each still-queued account's time now.
    standing_ids: Optional[list[str]] = None
    current_times: list[DeliveryTime] = []
    # Settled while some of its accounts moved away to another action: the accounts
    # it still reports on.
    current_connection_ids: Optional[list[str]] = None
    # ``setup_change``: each account's change, and where the card opens.
    setup_changes: list[SetupChangeRow] = []
    card_focus: Optional[CardFocus] = None
    # ``setup_change``: its own Undo ran, and what of it did not come back.
    undone: Optional[bool] = None
    undo_note: Optional[str] = None
    # ``connector_approval``: the call it asks the user to approve.
    connector: Optional[ConnectorApproval] = None
    # ``media_saved``: the files saved.
    saved_files: list[SavedMediaFile] = []
    # ``receipt``, read on the GET while some of its accounts still stand: the
    # others' outcome ("cancelled on X"), so the line never lists them as queued.
    settled_accounts: list[DeliveryOutcome] = []
    # ``reply_offer`` / ``reply_status``: the channel, its label, the
    # network's reply limit, the price per reply, Buy credits, Cancel, the comments.
    connection_id: Optional[str] = None
    platform: Optional[str] = None
    account: Optional[str] = None
    max_chars: Optional[int] = None
    credits_per_reply: Optional[float] = None
    needs_credit: bool = False
    covers: Optional[int] = None
    dismissed: bool = False
    replies: list[ReplyCardItem] = []
    # ``settings_change``: what changed, from what, and whether its Undo ran.
    setting: Optional[SettingChange] = None
    # ``video_offer`` / ``video``: the clip, its inputs and, read on the GET, what came of it.
    video: Optional[VideoCard] = None


class ChatPhotoElement(BaseModel):
    """The element a chat photo is an image of, as it was when it came into the chat."""

    slug: str
    name: str


class ChatDocumentRef(BaseModel):
    """A document in a user message: its chat number ``n`` ("document 1"), name and size; its text is
    ``GET /api/chat-attachments/{id}/text``. ``expired``: past its days, the text is gone."""

    id: str
    n: int
    name: str
    pages: Optional[int] = None
    chars: int = 0
    expired: bool = False


class ChatPhotoRef(BaseModel):
    """A photo in a user message: its chat number ``n`` ("photo 2") and where it is.

    ``expired``: past its 30 days, the file is gone and ``url`` is null."""

    id: str
    n: int
    url: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    expired: bool = False
    media_type: Literal["image", "video", "audio"] = "image"
    # A video's or an audio's length (s), when known; an audio's file name.
    seconds: Optional[float] = None
    name: Optional[str] = None
    # An element brought it (``@slug`` in the words), the user did not attach it.
    element: Optional[ChatPhotoElement] = None


class ImageRequestView(BaseModel):
    """A user message that is an image turn's request (the Generate image dialog, a
    card's Generate or Regenerate), not typed words: its generation, and the input
    photos it was drawn from — its ``image`` card's, once the card is in the chat."""

    generation_id: str
    references: list[ImageCardReference] = []


class SkillUsedRef(BaseModel):
    """A skill a reply applied: the user's chip, or one the router picked by its
    description (``auto``)."""

    id: str
    slug: str
    name: str
    auto: bool = False


class ElementUsedRef(BaseModel):
    """An element a user message named by ``@slug``, as it was at that send: the
    bubble colours its token after the item is renamed or deleted."""

    id: str
    slug: str
    name: str


class AttachedPostRef(BaseModel):
    """A saved post a user message brought, as it was at that send."""

    id: str
    # Its card on the chat's board.
    board_post_id: str
    text: str = ""
    media_url: Optional[str] = None
    media_type: Optional[str] = None


class ChatMessage(BaseModel):
    """Schema for a chat message in the conversation."""

    model_config = ConfigDict(from_attributes=True)

    type: MessageType
    content: str
    timestamp: datetime
    # Account data this reply read: the quiet source chip (sessions/account_sources.py).
    account_sources: Optional[list[AccountSourceRef]] = None
    generated_post: Optional[GeneratedSessionPostResponse] = None
    tool_name: Optional[str] = None  # Raw tool/function name for tool_call messages
    # True when the tool's response was a refusal ({"success": false} / "error"),
    # so the chip can say it failed instead of the past-tense success label.
    tool_failed: Optional[bool] = None
    # The refusal's own error code (the response's ``error`` string), set with
    # ``tool_failed``. Lets the chat stay silent on a refusal that is not a
    # failure to the user.
    tool_error: Optional[str] = None
    # Set on a tool chip whose call brought outside content into the turn (a web search, a read link, a
    # connector's answer or write): the chat's owner reads it at
    # ``GET /api/sessions/{id}/tool-sources/{source_call_id}`` (``services/sessions/tool_sources.py``).
    source_call_id: Optional[str] = None
    # The connector's own card of this call's answer is to be drawn under the chip, for the chat's owner:
    # ``GET /api/sessions/{id}/tool-sources/{source_call_id}/widget``.
    has_widget: Optional[bool] = None
    # A custom connector's call: the connection's saved name ("DeepWiki"), the chip's name for it (a catalog
    # one's comes from its slug); ``tool_sources.attach_connector_names``.
    connector_name: Optional[str] = None
    # Sources this specific answer grounded on (the "Sources" pill; web search).
    # Bound to the message it belongs to so it persists across later turns.
    kb_sources: Optional[list[KbSourceRef]] = None
    # What this reply's Studio actions did (scheduled, queued, moved…): one receipt
    # line each. Bound by timestamp like ``kb_sources`` (``services/sessions/detail.py``).
    cards: Optional[list[ActionCard]] = None
    # Stable identity for a message that is NOT an ADK event. Null for every
    # transcript message.
    id: Optional[str] = None
    # A user message's photos, numbered for the chat; a deleted one leaves the list
    # (bound in ``services/sessions/detail.py`` from the chat's photo registry).
    attachments: Optional[list[ChatPhotoRef]] = None
    # A user message's documents, bound like ``attachments`` from the chat's document registry.
    documents: Optional[list[ChatDocumentRef]] = None
    # The saved posts a user message brought (``draft_ids``, or links in its text).
    attached_posts: Optional[list[AttachedPostRef]] = None
    # The ``client_turn_id`` the send carried, on its user message.
    client_turn_id: Optional[str] = None
    # A user message an image turn sent: shown as an image request, never as typed words
    # (``_turn_meta.image_generation_id``, messages.py; its photos bound in detail.py).
    image_request: Optional[ImageRequestView] = None
    # A user message that shared a page or selection from Chrome: its source, shown under
    # the words from this data; the turn read it as a delimited block (messages.SHOWN_CAPTURE_KEY).
    capture: Optional[SessionCapture] = None
    # The skills this reply applied ("Applied: Hook first"), bound by its turn's id
    # (``services/sessions/skills_used.py``).
    skills_used: Optional[list[SkillUsedRef]] = None
    # A user message's elements: the ``@slug``s in its text that were the user's.
    elements_used: Optional[list[ElementUsedRef]] = None

    # Server-side only (PrivateAttr: never serialized, not in the OpenAPI schema).
    # `services/sessions/messages.py` pairs a tool chip with ITS function
    # response by these, so a refused call and its successful retry are not
    # swapped. `_call_id` is the ADK function-call id ("" when the event had
    # none); None means the chip is not a function call (progress/internal).
    _call_id: Optional[str] = PrivateAttr(default=None)
    _answered: bool = PrivateAttr(default=False)
    # A user message's photo ids, from its event's ``_turn_meta`` (messages.py);
    # resolved into ``attachments`` per response, never on the cached message.
    _photo_ids: Optional[list[str]] = PrivateAttr(default=None)
    _document_ids: Optional[list[str]] = PrivateAttr(default=None)
    # The ADK invocation the message's event belongs to (a turn's user message and its
    # replies share it), and on a user message its turn's id (``_turn_meta.turn_id``):
    # what a turn logged binds to its own reply by them (``sessions/skills_used.py``).
    _invocation_id: Optional[str] = PrivateAttr(default=None)
    _turn_id: Optional[str] = PrivateAttr(default=None)


class ArchiveOfferPost(BaseModel):
    """One post an archive offer names: a board post (``session_post_id``) or one of the
    user's calendar posts (``post_id``), with its start, accounts, standing and time."""

    post_id: Optional[str] = None
    session_post_id: Optional[str] = None
    preview: str = ""
    connection_ids: list[str] = []
    status: Optional[str] = None
    at: Optional[datetime] = None


class ArchiveOffer(BaseModel):
    """The archive the last Studio reply offers: every archive the user asks
    for in words lists its posts and waits for this click. "Archive N posts" sends
    ``intent="archive_posts"`` with ``offer_id``; Cancel posts the dismiss route, and the
    card shows ``dismissed``."""

    offer_id: str
    # "create": new posts were added alongside these; "manage": nothing was written.
    kind: Literal["create", "manage"]
    posts: list[ArchiveOfferPost] = []
    dismissed: bool = False


class RestoreOutcome(BaseModel):
    """What a Restore of a card its Remove unscheduled did to those publishes: each list the accounts
    (connection ids) re-armed, whose time passed, or that could not be scheduled again (credits, a limit)."""

    rearmed: list[str] = []
    passed: list[str] = []
    refused: list[str] = []


class BoardPostMedia(BaseModel):
    """A board post's media and deliveries as its owner's card reads them, for a read-only view of another user's chat.

    ``media`` is what ``GET /api/posts/{id}/media`` gives the owner; ``content``, ``part_media`` and
    ``segments`` what ``GET /api/posts/{id}`` gives for a thread's parts; ``scheduled_posts`` what
    ``GET /api/v1/scheduled-posts?post_id={id}`` gives. Those reads stay owner-only."""

    post_id: str
    media: list[PostMediaResponse] = []
    content: str = ""
    part_media: list[PostMediaResponse] = []
    segments: list[SegmentResponse] = []
    scheduled_posts: list[ScheduledPostResponse] = []


class BoardConnection(BaseModel):
    """An account a chat names, its display fields only, for a read-only view of another user's chat:
    the board's cards name their account by it (``sessions/board_media.read_board_connections``)."""

    id: str
    platform: str
    platform_user_id: Optional[str] = None
    platform_username: Optional[str] = None
    platform_display_name: Optional[str] = None
    platform_avatar_url: Optional[str] = None
    verified_type: Optional[str] = None


class BoardCover(BaseModel):
    """A library file a board post names as its YouTube cover, for a read-only view of another user's chat: the card's own
    read (``GET /api/media-library/{id}``) stays owner-only (``sessions/board_media.read_board_covers``)."""

    id: str
    url: str
    file_name: str


class SessionDetailResponse(BaseModel):
    """Schema for detailed session response with messages."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    # The chat's stored name (``session_name``), as the chats list shows it; null for an untitled chat.
    title: Optional[str] = None
    messages: list[ChatMessage] = []
    latest_post: Optional[GeneratedSessionPostResponse] = None
    posts: list[SessionPost] = []
    archived_posts: list[SessionPost] = []
    selected_post_id: Optional[str] = None  # one post selected; null with several (selected_post_ids)
    selected_post_ids: list[str] = []  # every selected board post, in board order
    parsed_content: Optional[str] = None
    web_search_result: Optional[str] = None
    web_search_sources: Optional[list[str]] = None
    kb_sources: Optional[list[KbSourceRef]] = None
    # The archive the latest reply offers (its posts, Archive and Cancel), or null.
    archive_offer: Optional[ArchiveOffer] = None
    mode: Optional[DropdownOption] = None
    post_type: Optional[DropdownOption] = None
    model: Optional[ModelOption] = None
    char_limit: Optional[int] = None
    languages: Optional[list[DropdownOption]] = None
    social_connection_id: Optional[str] = None
    # The chat's default accounts ("Write for": what a new post is written for), the main one
    # (social_connection_id) first.
    social_connection_ids: list[str] = []
    # Every account the board's posts go to, in board order (each post owns its accounts):
    # the Plan tab shows the default and these.
    posts_connection_ids: list[str] = []
    social_connection_platform: Optional[str] = None
    social_connection_username: Optional[str] = None
    social_connection_avatar_url: Optional[str] = None
    studio_source: Optional[StudioSource] = None
    surface: StudioSurface = "posts"
    # An AI app's chat (MCP generate_post): "mcp" | "api"; else null.
    created_via: Optional[str] = None
    # Whether its agent can use the user's connectors (every connected one, on in Settings,
    # is there in every such chat): every turn of a Home chat and a card's chat after its first turn
    # (``agent_runner.agent_v2_turn``).
    connectors_available: bool = False
    # The chat number the next file attached takes: one past the highest given; the send numbers the
    # message's files from it in the order of ``attachment_ids``, before its turn's Elements photos and AI images.
    next_attachment_n: int = 1
    is_owner: bool = True
    owner_name: Optional[str] = None
    owner_avatar_url: Optional[str] = None
    # A non-owner read only: where each delivery this chat's Publish now receipts name stands,
    # read as its owner (``sessions/publish_outcomes``); the line shows these instead of polling
    # owner-only reads. Null on the owner's own read.
    publish_outcomes: Optional[list[PublishTaskStatus]] = None
    # A non-owner read only: the owner's media and delivery rows on each post this chat's board
    # names, read as its owner (``sessions/board_media``) — the cards show these instead of the owner-only
    # media, post and scheduled-post reads. Null on the owner's own read.
    board_media: Optional[list[BoardPostMedia]] = None
    # A non-owner read only: the owner's accounts this chat and its board name, display fields only,
    # read as its owner — the cards name their accounts by these, never the viewer's.
    # Null on the owner's own read.
    board_connections: Optional[list[BoardConnection]] = None
    # A non-owner read only: the owner's library files the board's posts name as a YouTube cover,
    # read as its owner — the cards show these instead of the owner-only library read. Null on the owner's read.
    board_covers: Optional[list[BoardCover]] = None
    # The first message of a chat that never ran (refused by the credit or
    # concurrency gate before any event was written), so the page can show what
    # was typed instead of "No messages yet"; or a later message the credit gate
    # refused (``unsent_reason`` "plan_limit"), so a reload keeps its text.
    unsent_message: Optional[str] = None
    # Why it never ran, when that is known: "plan_limit" — the credit or case
    # bundle gate refused it. Null otherwise; only then may the page say
    # "out of credits".
    unsent_reason: Optional[Literal["plan_limit"]] = None
    # The page or selection shared from Chrome that rides with the unsent first message:
    # no turn has read it, so the chat's first send carries it (``browser_capture.unsent_capture``).
    unsent_capture: Optional[SessionCapture] = None
    # The Restore route only: what the restore did to the publishes the card's Remove cancelled
    # (null when it had none) — the page's "back as a draft" notice reads it.
    restore: Optional[RestoreOutcome] = None


class SendMessageTaskResponse(BaseModel):
    """Response from sending a message — returns task ID and session state with user message."""

    task_id: str
    session: SessionDetailResponse


class TaskStatusResponse(BaseModel):
    """Response from checking task status."""

    status: Literal["none", "processing", "completed", "failed"]
    task_id: str | None = None
    error: str | None = None
    # A stopped or dead run is still writing its closing line (and the user's
    # message, if the runner never did) into the transcript: keep polling, the
    # turn is not over yet even when `status` already is.
    rescue_pending: bool = False
    # The transcript already closes this turn: its rescue recorded the closing
    # line (`mark_task_rescued` — a failed run's own, or a rescue a waiting read
    # held through). The page reads that line and shows no second error
    # bubble from `error`.
    rescued: bool = False
    # ``processing`` and not started yet: the turn waits in the queue for a free worker
    # (Celery PENDING). The page says it waits, never a step it has not begun.
    queued: bool = False


class CancelTaskResponse(BaseModel):
    """Response from cancelling a task."""

    status: Literal["cancelled", "no_task"]


class ActiveTaskItem(BaseModel):
    """One running chat task for a user."""

    session_id: str
    task_id: str


class ActiveTasksResponse(BaseModel):
    """Snapshot of all currently running chat tasks for the user."""

    sessions: list[ActiveTaskItem]
    limit: int
