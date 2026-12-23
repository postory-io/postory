"""AI image dialog schemas (``api/routes/images.py``)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.schemas.post_media import PostMediaResponse


class ImageResolutionResponse(BaseModel):
    """One output size a model draws, with its prices."""

    #: "1K" | "2K" | "4K" (what ``resolution`` names on a request).
    id: str
    #: A square's side at this tier, in pixels.
    side: int
    #: The most one image at this tier costs, in credits, without and with input photos.
    price_credits: int
    price_credits_with_photos: int


class ImageModelResponse(BaseModel):
    id: str
    label: str
    #: The most one image costs at the default tier, in credits (the price the server gives, rounded up).
    price_credits: int
    #: The same with 1–``max_references`` input photos.
    price_credits_with_photos: int
    #: The tiers this model draws, smallest first, each with its own prices.
    resolutions: list[ImageResolutionResponse]
    #: The tier drawn when a request names none (the prices above are its).
    default_resolution: str
    #: Input photos one generation takes.
    max_references: int
    #: The ratios "match photo" may resolve to on this model.
    match_aspects: list[str]
    #: The local subscription provider that draws it at 0 credits (a development install's mode); null for an API
    #: model.
    subscription: Optional[str] = None


class ImageModelsResponse(BaseModel):
    models: list[ImageModelResponse]
    default_model: str
    aspects: list[str]
    #: Every ratio "match photo" (``aspect: "match"``, with photos only) may resolve to.
    match_aspects: list[str]
    prompt_max: int


class ImageReference(BaseModel):
    """One input photo: a chat photo (``chat_attachments``) or a post's media."""

    kind: Literal["chat_photo", "post_media"]
    id: uuid.UUID
    #: ``"example"``: followed as an example of the style and format, its subject and words not
    #: kept; omitted: a base the image changes. Bases are sent first.
    role: Optional[Literal["example"]] = None


#: Where a generation was asked from (the ``ai_image_generated`` / ``ai_image_failed``
#: events' ``source``; set by the web, never shown): a dialog's entry point
#: (``ai_image_opened``'s ``source``), its result's Edit or Regenerate, or an offer
#: card's Generate.
ImageSource = Literal[
    "composer_start", "composer_chat", "post_card", "post_editor", "edit_with_ai", "offer_options",
    "offer_card", "result_edit", "result_try_again", "result_regenerate", "media", "media_edit", "backdrop",
]


class GenerateImageRequest(BaseModel):
    #: Where it goes: a post (``post_id``) or the media library (``folder_id``; none: General) —
    #: the Media page's Generate image and Edit with AI.
    target: Literal["post", "library"] = "post"
    post_id: Optional[uuid.UUID] = None
    folder_id: Optional[uuid.UUID] = None
    #: A thread part other than the first; omitted = part 1 (or the replaced media's part).
    segment_id: Optional[uuid.UUID] = None
    #: A part only the composer has: the image is on no part until
    #: a save lists it. Ignored with ``segment_id``.
    unplaced: bool = False
    # Not stripped or length-checked here: an empty prompt is the service's
    # 422 ``prompt_required`` and a long one ``prompt_too_long``, both coded.
    prompt: str = Field(max_length=20_000)
    model: str = Field(max_length=80)
    #: One of ``aspects``, or ``"match"`` with references (the first photo's shape).
    aspect: str = Field(max_length=8)
    #: One of the model's ``resolutions``; omitted = its ``default_resolution``. One it
    #: lacks is 422 ``unknown_resolution``.
    resolution: Optional[str] = Field(default=None, max_length=8)
    #: One per press of Generate: a retried request answers the same generation.
    idempotency_key: uuid.UUID
    #: Input photos, in order; more than the model takes is 422 ``too_many_references``
    #: (counted by the service, so the refusal is coded).
    references: list[ImageReference] = Field(default_factory=list, max_length=10)
    #: A media of this post the new image takes the place of.
    replace_media_id: Optional[uuid.UUID] = None
    #: Where it was asked from (analytics only).
    source: Optional[ImageSource] = None
    #: The composer's current text of the part the image is for (it may be unsaved): the
    #: prompt writer reads it for the post's; omitted, the stored text.
    post_text: Optional[str] = Field(default=None, max_length=40_000)
    #: The user's general or image skills the image follows (the window's chips), as MCP's
    #: ``generate_image`` ``skill``: their text goes to the image model after the prompt; the
    #: price is the same. An unknown or foreign id is 404 ``not_found``, a video skill or one
    #: turned off 422 ``invalid_argument`` (both with ``skill_id``), before anything starts.
    skill_ids: list[uuid.UUID] = Field(default_factory=list, max_length=5)
    #: Takes of this ask ("Variants", 1-4): each its own generation at the same price, keyed by
    #: ``idempotency_key`` and keys derived from it; ``variant_ids`` answers them all. On a post, only the first
    #: takes ``replace_media_id``; the others are added beside it.
    variants: int = Field(default=1, ge=1, le=4)


class ImageChatPhoto(BaseModel):
    """A chat result: the sent chat photo the image became."""

    id: uuid.UUID
    url: str
    width: Optional[int] = None
    height: Optional[int] = None


class ImageGenerationResponse(BaseModel):
    id: uuid.UUID
    #: ``queued`` | ``running`` | ``succeeded`` | ``failed``.
    status: str
    #: When ``failed``: ``refused_by_provider`` | ``timeout`` | ``no_image`` |
    #: ``provider_error`` | ``provider_unavailable`` | ``post_unavailable`` | ``storage_unavailable`` |
    #: ``reference_unavailable`` | ``internal_error``. None of them charged anything.
    error_code: Optional[str] = None
    post_id: Optional[uuid.UUID] = None
    model: str
    #: The ratio drawn ("match" resolves to one; ``"match"`` only until the worker reads the photo).
    aspect: str
    #: The tier drawn (None on a generation from before tiers: its model's default).
    resolution: Optional[str] = None
    prompt: str
    price_credits: float
    credits_charged: float
    #: The stored image on the post, when ``succeeded``.
    media: Optional[PostMediaResponse] = None
    #: A library target: the library file made, while it is there.
    asset_id: Optional[uuid.UUID] = None
    asset_url: Optional[str] = None
    created_at: datetime
    references: list[ImageReference] = Field(default_factory=list)
    replace_media_id: Optional[uuid.UUID] = None
    #: A chat destination's session, and the chat photo made (when ``succeeded``).
    session_id: Optional[str] = None
    chat_attachment_id: Optional[uuid.UUID] = None
    chat_photo: Optional[ImageChatPhoto] = None
    #: The prompt the image model drew, when it is not ``prompt`` as typed: the writer's from
    #: the user's words and the post, or with a chat turn's skills after it.
    sent_prompt: Optional[str] = None
    #: Every generation of the start, this one first (``variants``): each polled by its id.
    variant_ids: list[uuid.UUID] = Field(default_factory=list)


class ImageOfferGeneration(BaseModel):
    """What a Studio image card's click made (``ActionCard.generation``, read on the
    session's GET: ``services/sessions/image_offers.py``)."""

    id: uuid.UUID
    #: ``queued`` | ``running`` | ``succeeded`` | ``failed`` (as ``ImageGenerationResponse``).
    status: str
    error_code: Optional[str] = None
    credits_charged: float = 0
    #: The stored image, when ``succeeded``.
    image_url: Optional[str] = None
