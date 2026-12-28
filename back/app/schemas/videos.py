"""AI video schemas (``api/routes/videos.py``)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.schemas.post_media import PostMediaResponse
from app.services.videos.catalog.registry import DEFAULT_UPSCALER as _DEFAULT_UPSCALER

#: ``[resolution][aspect][seconds][sound "on" | "off"]`` → credits.
PriceMatrix = dict[str, dict[str, dict[str, dict[str, int]]]]


class VideoModelDefaults(BaseModel):
    aspect: str
    duration: int
    resolution: str
    sound: bool


class VideoModelResponse(BaseModel):
    #: OpenRouter's id.
    id: str
    label: str
    #: Its name where room is short (the chat's Video pill).
    short_label: str
    #: The name the chat's video action uses for it.
    chat_key: str
    #: Who makes it (``bytedance``, ``x-ai``…): its icon.
    maker: str
    #: Its family (``Seedance``, ``Grok Imagine``): models of one family share a look.
    family: str
    #: What it is for: ``main``, ``fast``, ``draft``, ``people``, ``cheap``.
    roles: list[str] = []
    #: How it carries a clip on: ``reference`` (follows its end), ``frame`` (starts on its last frame); null: never.
    continues_by: Optional[Literal["reference", "frame"]] = None
    #: The one line under the model: what it is best for.
    summary: str
    #: What it takes: ``people``, ``end_frame``, ``sound``, ``long``.
    badges: list[str]
    #: Takes a photo of a real person.
    people_ok: bool
    #: ``first_frame`` / ``last_frame`` it takes.
    frames: list[str]
    aspects: list[str]
    #: Every length (s) it takes (MCP / API); ``ui_durations`` the dialog's menu of them.
    durations: list[int]
    ui_durations: list[int]
    resolutions: list[str]
    #: The clip's frame ``[w, h]`` at ``[resolution][aspect]``, only where known (Seedance: the size its price
    #: counts; the rest as measured). A choice missing here has no size to show.
    sizes: dict[str, dict[str, list[int]]] = {}
    #: ``always``: the clip has sound; ``optional``: the user picks.
    sound: Literal["always", "optional"]
    defaults: VideoModelDefaults
    #: The shown price of each choice, in credits (no photo).
    prices: PriceMatrix
    #: Extra credits a start photo adds, in the same shape; None when a photo adds nothing.
    photo_extra: Optional[PriceMatrix] = None
    #: Takes reference videos (``reference_videos``): at most ``max_reference_videos`` clips,
    #: ``max_reference_seconds`` long together.
    takes_reference_video: bool = False
    max_reference_videos: int = 0
    max_reference_seconds: int = 0
    #: With reference videos, the shown price: ``[resolution][aspect][str(total)]`` → credits, where
    #: ``total`` = the clip's seconds + the references' seconds summed and rounded up to a whole
    #: second. None for a model that takes none.
    reference_prices: Optional[dict[str, dict[str, dict[str, int]]]] = None
    #: Takes reference photos (``reference_photos``): things that appear in the clip — a logo, a product, a
    #: character — at most ``max_reference_photos``. Priced as none.
    takes_reference_photos: bool = False
    max_reference_photos: int = 0
    #: Takes reference audio (``reference_audios``): a sound the clip follows — a beat, a voice, a song — MP3 or WAV,
    #: at most ``max_reference_audios`` files, each 2 s or longer, ``max_reference_audio_seconds`` long together.
    #: Priced as none.
    takes_reference_audio: bool = False
    max_reference_audios: int = 0
    max_reference_audio_seconds: int = 0
    #: In a chat an ask for it starts nothing: the chat offers the prompt it would send, the settings and the
    #: price, and its Generate starts it (Seedance 2.x: expensive).
    confirm_first: bool = False
    #: The longest prompt it takes.
    prompt_max: int = 2000
    #: The local subscription provider that makes it at 0 credits (a development install's mode, listed only while
    #: the user enabled it); null for an API model.
    subscription: Optional[str] = None


class VideoUpscalerResponse(BaseModel):
    """An upscaler as the chat's Video settings list it: no clip yet, so no price of one."""

    #: The id the Video pill holds and sends as ``video_defaults.model``.
    id: str
    key: str
    label: str
    summary: str
    #: Who makes it: its icon.
    maker: str
    #: ``best``: the one marked best quality; null: none.
    badge: Optional[str] = None
    #: Its colour in the list (``sky``, ``amber``).
    tone: str
    #: The longest clip it takes: one longer than ``part_seconds`` in parts, joined back into one video.
    max_seconds: int
    #: The longest clip it makes in one go.
    part_seconds: int
    #: About what a second of a clip costs.
    credits_per_second: int


class VideoChangerResponse(BaseModel):
    """A changer as the chat's Video settings list it: it changes something inside a video the
    message sends or names, its motion and sound kept; no clip yet, so no price of one."""

    #: The id the Video pill holds and sends as ``video_defaults.model``.
    id: str
    key: str
    label: str
    #: What it is for.
    summary: str
    #: Who makes it: its icon.
    maker: str
    #: The shortest clip it takes.
    min_seconds: int
    #: The longest clip it takes.
    max_seconds: int
    #: The photos of a person or thing it puts in (0: words only).
    max_photos: int
    #: What it makes: `720p` (Kling); none: the video's own size and shape kept (FLUX).
    resolution: Optional[str] = None
    #: About what a second of the clip costs.
    credits_per_second: int


class RetiredVideoModel(BaseModel):
    #: Its old name, for the rows made with it.
    label: str
    #: The id (or an upscaler's key) that stands in for it: a request naming it is refused ``model_retired``.
    replacement: str


class VideoModelsResponse(BaseModel):
    models: list[VideoModelResponse]
    default_model: str
    #: The model a photo of a real person goes to.
    people_model: str
    #: Models and tools taken off the list, by id.
    retired: dict[str, RetiredVideoModel] = {}
    default_upscaler: str
    default_aspect: str
    ui_durations: list[int]
    prompt_max: int
    upscalers: list[VideoUpscalerResponse]
    changers: list[VideoChangerResponse]


class VideoFrameRef(BaseModel):
    """A start or end photo: a chat photo, a post's media or a library file (an image)."""

    kind: Literal["chat_photo", "post_media", "library"]
    id: uuid.UUID


class VideoReferenceRef(BaseModel):
    """A reference video: a library file, a post's media or a chat's video."""

    kind: Literal["library", "post_media", "chat_video"]
    id: uuid.UUID


class VideoReferenceUsed(VideoReferenceRef):
    #: Its length, as priced.
    seconds: float


class VideoAudioRef(BaseModel):
    """A reference audio: a library file, a post's media or an audio sent in the chat (an MP3 or WAV)."""

    kind: Literal["library", "post_media", "chat_audio"]
    id: uuid.UUID


class VideoAudioUsed(VideoAudioRef):
    #: Its length (s).
    seconds: float
    #: Its file name.
    name: Optional[str] = None


class VideoSkillUsed(BaseModel):
    """A skill the clip was made with: ``auto`` when the chat's router picked it."""

    id: uuid.UUID
    slug: str
    name: str
    auto: bool = False


class GenerateVideoRequest(BaseModel):
    #: The fixed UI entry point (analytics only); independent of the output destination.
    source: Optional[Literal["library", "post_editor", "thread_part", "chat_card", "chat_offer", "media", "media_edit"]] = None
    #: A model id (``GET /api/videos/models``); omitted: the default.
    model: Optional[str] = Field(default=None, max_length=80)
    # Not stripped or length-checked here: the service's coded 422s (prompt_required, prompt_too_long).
    prompt: str = Field(default="", max_length=20_000)
    #: The ``prompt`` goes to the model as it is: no prompt writer, no skill router, no skills' instructions
    #: added, no ``@slug`` Elements videos (a chat offer card's checked prompt). ``skill_ids`` are still kept.
    prompt_as_is: bool = False
    #: Off: the ``@slug`` elements the words and skills name add no files — the dialog sends the set its
    #: ``POST /api/videos/quote`` showed, as it is.
    element_references: bool = True
    #: Omitted: the model's default (9:16 where it takes it).
    aspect: Optional[str] = Field(default=None, max_length=8)
    #: Seconds; omitted: the model's default.
    duration_s: Optional[int] = None
    resolution: Optional[str] = Field(default=None, max_length=8)
    #: Omitted: on. Off only on a model whose sound is ``optional``.
    sound: Optional[bool] = None
    start_frame: Optional[VideoFrameRef] = None
    end_frame: Optional[VideoFrameRef] = None
    #: Clips the model follows (a model with ``takes_reference_video``): refused
    #: ``reference_not_supported``, ``too_many_references``, ``reference_too_long``,
    #: ``reference_not_video``, ``reference_unavailable``. An ``@slug`` element's videos join them.
    reference_videos: list[VideoReferenceRef] = Field(default_factory=list, max_length=5)
    #: The clip this one continues from its end, one video in parts: with no ``model``, the clip's own;
    #: its shape. A ``reference`` model extends it (reference video 1, its seconds within the model's), a ``frame`` one starts on its
    #: last frame. Refused ``continue_not_supported`` (with ``models``), ``continue_with_start_frame``, a frame
    #: beside it ``frame_with_references``, ``reference_too_long``, ``reference_unavailable``.
    continue_video: Optional[VideoReferenceRef] = None
    #: Photos of things that appear IN the clip — a logo, a product, a character (a model with
    #: ``takes_reference_photos``; never cropped): refused ``reference_photo_not_supported`` (with ``models``,
    #: those that take one), ``too_many_reference_photos``, ``reference_not_image``, ``reference_unavailable``.
    #: Either kind beside ``start_frame`` / ``end_frame``: ``frame_with_references`` (the model would drop them).
    reference_photos: list[VideoFrameRef] = Field(default_factory=list, max_length=12)
    #: Audio the clip's sound and motion follow — a beat, a voice, a song (a model with ``takes_reference_audio``;
    #: MP3 or WAV): refused ``reference_audio_not_supported`` (with
    #: ``models``), ``too_many_reference_audios`` (with ``max``), ``reference_audio_length`` (with ``min`` / ``max``),
    #: ``reference_audio_format``, ``reference_not_audio``, ``reference_unavailable``;
    #: beside a frame ``frame_with_references``. Same price.
    reference_audios: list[VideoAudioRef] = Field(default_factory=list, max_length=5)
    #: The user's general or video skills the clip follows (the composer's chips), beside the
    #: ``/slug``s typed in ``prompt``; another kind, or one off, is dropped.
    skill_ids: list[uuid.UUID] = Field(default_factory=list, max_length=5)
    #: ``library``, ``post`` or ``chat`` (with ``session_id``: a video of that chat, "Video N", and a
    #: library file).
    target: str = Field(default="library", max_length=16)
    #: A library target's folder; omitted: the root.
    folder_id: Optional[uuid.UUID] = None
    #: A post target: the draft (the user's, editable).
    post_id: Optional[uuid.UUID] = None
    #: A saved thread part other than the first; omitted: part 1 (or a replaced video's part).
    segment_id: Optional[uuid.UUID] = None
    #: A thread part only the composer has (not saved yet): the video lands on no part
    #: until the next save lists it.
    target_unplaced: bool = False
    session_id: Optional[str] = Field(default=None, max_length=128)
    #: The chat whose made video this is a new take of (its card's Edit), whatever the target: the new video's own
    #: card goes to that chat's end at once — "making" with its progress, then the video in its place.
    card_session_id: Optional[str] = Field(default=None, max_length=128)
    #: Regenerate: the post's video the new one replaces (its part and place).
    replace_media_id: Optional[uuid.UUID] = None
    #: A post target: the composer's unsaved text of the part, for the prompt writer
    #: (omitted: the stored text). Never stored.
    post_text: Optional[str] = Field(default=None, max_length=40_000)
    #: One per press of Generate (or the ``Idempotency-Key`` header): a retry answers the same generation.
    #: Omitted with ``offer_id``: the offer's id is the key (the chat card's Generate, pressed twice, makes one).
    idempotency_key: Optional[uuid.UUID] = None
    #: The chat ``video_offer`` card this press came from (its ``offer_id``): the card shows what it made.
    offer_id: Optional[uuid.UUID] = None
    #: Takes of this ask ("Variants", 1-4): each its own generation at the quoted price, keyed by
    #: the key and keys derived from it; ``variant_ids`` answers them all. On a post only the first replaces
    #: ``replace_media_id``. Ignored with ``offer_id`` (a chat card is one take).
    variants: int = Field(default=1, ge=1, le=4)


class VideoCardElement(BaseModel):
    """Who is who among a clip's references (``videos.element_refs``): an element of the user's whose
    files the clip takes — its ``photos``, ``videos`` and ``audios`` the 1-based places in ``reference_photos`` /
    ``reference_videos`` / ``reference_audios`` (a voice's sample). On a chat video card and in
    ``POST /api/videos/quote``."""

    slug: str
    name: str
    category: str
    photos: list[int] = Field(default_factory=list)
    videos: list[int] = Field(default_factory=list)
    audios: list[int] = Field(default_factory=list)


class VideoCardLeftOut(BaseModel):
    """An element's files a clip leaves out: ``kind`` ``photo`` | ``video`` | ``audio`` (a voice's sample), ``count``
    of them, and ``reason`` ``frame`` (it starts or ends on a photo) | ``model`` (its model takes none)
    | ``limit`` (past the model's count) | ``alone`` (a voice with no photo or video beside it, on a model that takes
    audio only so) | ``unread`` (a sample whose length is not read yet)."""

    slug: str
    name: str
    kind: Literal["photo", "video", "audio"]
    count: int = 1
    reason: Literal["frame", "model", "limit", "alone", "unread"]


class VideoQuotePhoto(VideoFrameRef):
    """A reference photo of a quoted clip, with its URL when it is a library file (an element's photo)."""

    url: Optional[str] = None


class VideoQuoteResponse(BaseModel):
    """``POST /api/videos/quote``: the set a Generate would send — the request's own references, then
    the files of the ``@slug`` elements its words and skills name, within the model's limits — and its price.
    Nothing is written or charged; the Generate sends ``reference_photos`` / ``reference_videos`` /
    ``reference_audios`` back with
    ``element_references`` off, so nothing joins after the user saw it."""

    model: str
    price_credits: float
    reference_photos: list[VideoQuotePhoto] = Field(default_factory=list)
    reference_videos: list[VideoReferenceUsed] = Field(default_factory=list)
    #: The request's own reference audio, then the voices' samples its ``@slug`` elements bring.
    reference_audios: list[VideoAudioUsed] = Field(default_factory=list)
    element_map: list[VideoCardElement] = Field(default_factory=list)
    left_out: list[VideoCardLeftOut] = Field(default_factory=list)
    #: The model's most reference photos (0: it takes none).
    max_reference_photos: int = 0


class VideoReferenceSet(BaseModel):
    """A checked clip's references: its files in the order they are sent, and the ``@slug`` elements some of them are."""

    reference_photos: list[VideoFrameRef] = Field(default_factory=list, max_length=12)
    reference_videos: list[VideoReferenceRef] = Field(default_factory=list, max_length=5)
    reference_audios: list[VideoAudioRef] = Field(default_factory=list, max_length=5)
    elements: list[str] = Field(default_factory=list, max_length=20)
    #: The photos the clip starts and ends on, which no reference stands beside.
    start_frame: Optional[VideoFrameRef] = None
    end_frame: Optional[VideoFrameRef] = None


class RefitVideoPromptRequest(VideoReferenceSet):
    """A chat offer's finished prompt to fit to changed references: this set is the new one, ``before``
    the one the ``prompt`` was written for."""

    model: str = Field(max_length=80)
    prompt: str = Field(min_length=1, max_length=20_000)
    continue_video: Optional[VideoReferenceRef] = None
    before: VideoReferenceSet


class RefitVideoPromptResponse(BaseModel):
    """``prompt`` fitted to the new set; null when it could not be updated (the card keeps its words and says so)."""

    prompt: Optional[str] = None


class VideoResult(BaseModel):
    """The stored clip, playable."""

    asset_id: uuid.UUID
    url: str
    #: A still to show before it plays, when the library file has one.
    poster_url: Optional[str] = None
    mime_type: str
    file_size: int
    width: Optional[int] = None
    height: Optional[int] = None
    duration_seconds: Optional[float] = None


class VideoGenerationResponse(BaseModel):
    id: uuid.UUID
    #: ``queued`` | ``running`` | ``finalizing`` | ``succeeded`` | ``failed``.
    status: str
    #: When ``failed``: ``real_person_refused`` | ``refused_by_provider`` | ``timeout`` |
    #: ``output_flagged`` | ``provider_failed`` | ``provider_error`` | ``provider_unavailable`` | ``request_rejected`` |
    #: ``reference_unavailable`` | ``frame_unreadable`` | ``video_too_large`` | ``library_full`` |
    #: ``storage_unavailable`` | ``internal_error`` | a subscription model's ``subscription_logged_out`` |
    #: ``subscription_limited`` | ``subscription_unavailable`` | ``subscription_lost``. None of them
    #: charged anything.
    error_code: Optional[str] = None
    model: str
    prompt: str
    #: The motion prompt the model got (the writer's, or the words as they are).
    sent_prompt: Optional[str] = None
    aspect: str
    duration_s: int
    resolution: str
    sound: bool
    target: str
    folder_id: Optional[uuid.UUID] = None
    start_frame: Optional[VideoFrameRef] = None
    end_frame: Optional[VideoFrameRef] = None
    #: The clips it follows, with their seconds as priced.
    reference_videos: list[VideoReferenceUsed] = Field(default_factory=list)
    #: The photos of things it shows (a logo, a product), sent as they are.
    reference_photos: list[VideoFrameRef] = Field(default_factory=list)
    #: The audio it follows, with each file's seconds.
    reference_audios: list[VideoAudioUsed] = Field(default_factory=list)
    #: The skills it was made with (the chat's router's picks join once it is submitted).
    skills: list[VideoSkillUsed] = Field(default_factory=list)
    #: The shown price (the most it is charged) and what it was charged.
    price_credits: float
    credits_charged: float
    #: A post target: the draft, the part asked (``segment_id``; None: part 1, or
    #: ``target_unplaced``) and the video a regenerate replaces.
    post_id: Optional[uuid.UUID] = None
    segment_id: Optional[uuid.UUID] = None
    target_unplaced: bool = False
    replace_media_id: Optional[uuid.UUID] = None
    #: A post target, once ``succeeded``: True — on the post (``media``; a regenerate's
    #: swap done); False — in the library instead (``video``), ``place_reason`` saying why:
    #: ``post_unavailable`` | ``part_gone`` | ``media_rules`` | ``replace_gone`` |
    #: ``replace_failed``. None for a library target or while open.
    placed: Optional[bool] = None
    place_reason: Optional[str] = None
    media_id: Optional[uuid.UUID] = None
    asset_id: Optional[uuid.UUID] = None
    #: The video on its post (``placed``), while it is there.
    media: Optional[PostMediaResponse] = None
    #: The clip's library file, when ``succeeded`` and still in the library (a post's
    #: video has one too).
    video: Optional[VideoResult] = None
    #: A chat target's chat, and the chat offer card it came from.
    session_id: Optional[str] = None
    offer_id: Optional[uuid.UUID] = None
    #: Once ``succeeded``: the chat's video it became (a chat target's; a post's on a chat's board too).
    chat_attachment_id: Optional[uuid.UUID] = None
    created_at: datetime
    finished_at: Optional[datetime] = None
    #: About how long it takes from ``created_at`` to done, in seconds (``models.expected_seconds``,
    #: fitted to our own runs): the progress bar's full length.
    expected_seconds: int
    #: Every generation of the start, this one first (``variants``): each polled by its id.
    variant_ids: list[uuid.UUID] = Field(default_factory=list)


class VideoGenerationsResponse(BaseModel):
    generations: list[VideoGenerationResponse]


# --------------------------------------------------------------------------- upscale


class UpscaleOptionsRequest(BaseModel):
    """The video to recreate in 1080p."""

    video: VideoReferenceRef


class UpscaleVideo(VideoReferenceRef):
    seconds: float
    width: int
    height: int
    #: Its short side, as the models name it (``480p``).
    resolution: str


class UpscalerOption(BaseModel):
    #: Its key (``GET /api/videos/models`` → ``upscalers``).
    key: str
    label: str
    summary: str
    #: The most the upscale can be charged.
    price_credits: int
    #: About how long it takes, request to the stored clip.
    expected_seconds: int
    #: The longest clip it takes.
    max_seconds: int
    #: The longest clip it makes in one go.
    part_seconds: int
    #: In how many parts this video is made (over 1: it is split, each part made 1080p, and joined back into one);
    #: the price is the whole video's.
    parts: int = 1
    #: The frame it makes, about.
    width: int
    height: int
    #: Why it can't take this video (``upscale_not_needed``, ``upscale_too_long``); null when it can.
    refusal: Optional[str] = None


class UpscaleOptionsResponse(BaseModel):
    video: UpscaleVideo
    #: Below 1080p: the only videos an upscale is offered on.
    needs_upscale: bool
    upscalers: list[UpscalerOption]
    default: str


class UpscaleVideoRequest(BaseModel):
    """Recreate a video in 1080p with one upscaler: the result goes to that chat (``session_id``) as its next video,
    or to the library (``folder_id`` optional)."""

    video: VideoReferenceRef
    #: A plain string: an unknown one is refused ``upscaler_unknown`` by the service, as every surface's.
    upscaler: str = _DEFAULT_UPSCALER
    session_id: Optional[str] = Field(default=None, max_length=128)
    folder_id: Optional[uuid.UUID] = None
    idempotency_key: Optional[uuid.UUID] = None
    #: The chat ``video_offer`` card this press came from: the card shows what it made.
    offer_id: Optional[uuid.UUID] = None


class ChangeOptionsRequest(BaseModel):
    """The video to change, and how many reference photos the change would take (they decide the model)."""

    video: VideoReferenceRef
    photos: int = Field(default=0, ge=0, le=12)


class ChangerOption(BaseModel):
    #: ``flux`` (words only) or ``kling`` (words and photos).
    key: str
    label: str
    summary: str
    #: The most the change can be charged.
    price_credits: int
    #: About how long it takes, request to the stored clip.
    expected_seconds: int
    #: The most reference photos it takes (0: words only).
    max_photos: int
    #: The clip lengths it takes.
    min_seconds: int
    max_seconds: int
    #: Why it can't take this video with these photos (``change_too_long``, ``change_too_short``,
    #: ``change_photos_not_supported``, ``too_many_reference_photos``); null when it can.
    refusal: Optional[str] = None


class ChangeOptionsResponse(BaseModel):
    video: UpscaleVideo
    changers: list[ChangerOption]
    #: The model picked when none is named: Kling with photos, else FLUX.
    default: str
