"""One AI image from OpenRouter: the call, its failure codes, and a clean JPEG.

``call_provider`` sends ``/chat/completions`` with the model's ``modalities``
and ``usage: {include: true}`` (plus ``image_config.aspect_ratio`` for Gemini
and Seedream, and ``image_config.image_size`` for a resolution tier other
than the model's default) and returns the first image's bytes and ``usage.cost``.
A model with ``endpoint == "images"`` (GPT Image 2.6 Flare, which answers a 404 on
``/chat/completions``, and FLUX 3.1 Image) goes to ``POST /images`` instead (:func:`images_request_body`:
``aspect_ratio``, the photos as ``input_references``, ``response_format`` ``b64_json``;
the image is ``data[0].b64_json``, the cost the same ``usage.cost``). Input
photos ride in the same user message as ``image_url`` parts (JPEG data URIs,
:func:`reference_jpeg`: a GIF's first frame, the long side at most
:data:`REFERENCE_MAX_SIDE`) after the text part; the call may take :data:`TIMEOUT_S`
(a ``slow`` model :data:`TIMEOUT_WITH_REFERENCES_S`). ``to_jpeg`` decodes the answer with Pillow
and re-encodes it as a JPEG (at a lower quality when a 4K one would pass the 8 MB image cap).

Every failure is an :class:`ImageFailure` with a code, read from structured
fields only (an HTTP status, ``finish_reason``,
``native_finish_reason``, a non-empty ``refusal``), never from text:

* ``refused_by_provider`` — OpenRouter's moderation 403, a ``content_filter``
  finish, a provider safety finish, a refusal, or a provider's policy code
  under another status (``error.metadata.provider_error_code``);
* ``timeout`` — no whole answer within :data:`TIMEOUT_S` (wall clock), or
  OpenRouter's own 408;
* ``no_image`` — an answer with no decodable image in it;
* ``provider_unavailable`` — our account cannot pay (a 402, OpenRouter's 403 with
  ``error.metadata.scope`` ``key_limit``, a stand-in's quota codes; logged): the user's
  content was never judged and a retry fails the same;
* ``provider_error`` — anything else the provider answered (logged).

While the OpenRouter key is over its own limit, or when this call gets that 403, the
picture is drawn by OpenRouter's stand-in where there is one (``openrouter_standin.draw_instead``).

``settings.images_stub_provider`` (a local stack only) returns a drawn
placeholder and a fixed cost instead of calling anyone.
"""

from __future__ import annotations

import base64
import binascii
import io
import json
import logging
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Optional, Sequence

import httpx

from app.config import settings
from app.services import ai_access
from app.services.images.models import ImageModel
from app.services.llm import openrouter_limit, openrouter_standin

logger = logging.getLogger(__name__)

#: The whole call, connect to last byte, input photos or not: every current model answers
#: well inside it (the slowest prod draw, with photos, took 36.5 s).
TIMEOUT_S = 90.0
#: The same for a ``slow`` model, and a stand-in's. ``tasks/images.py``
#: limits and ``jobs.STALE_AFTER`` sit above it.
TIMEOUT_WITH_REFERENCES_S = 180.0
#: An input photo's longest side, in pixels, as sent.
REFERENCE_MAX_SIDE = 2048
#: Its shortest side at least: FLUX 3.1 Image answers a 400 under 256 px (a 120×67 photo).
REFERENCE_MIN_SIDE = 256
REFERENCE_JPEG_QUALITY = 88
#: The most a response body may hold (a 4K PNG as base64 is ~15 MB).
MAX_RESPONSE_BYTES = 40 * 1024 * 1024
#: The most pixels a decoded image may hold (Pillow's bomb guard is ~89 MP).
MAX_PIXELS = 40_000_000
JPEG_QUALITY = 90
#: Tried in turn when a JPEG at :data:`JPEG_QUALITY` is over the media rules' image cap.
JPEG_FALLBACK_QUALITIES = (82, 72)
#: The cost the stub reports, as OpenRouter would in ``usage.cost``.
STUB_COST_USD = Decimal("0.039")

#: Provider finish codes that mean the provider would not draw it (Gemini's
#: ``native_finish_reason``; OpenAI's land as ``content_filter``).
_SAFETY_FINISHES = frozenset({
    "SAFETY", "IMAGE_SAFETY", "PROHIBITED_CONTENT", "IMAGE_PROHIBITED_CONTENT",
    "BLOCKLIST", "SPII", "RECITATION", "IMAGE_RECITATION",
})


#: Parts of a provider's ``provider_error_code`` that mean its content policy refused
#: (ByteDance Seed: ``{Input,Output}{Image,Text}SensitiveContentDetected[.PolicyViolation]``).
_POLICY_CODE_MARKS = ("SensitiveContentDetected", "PolicyViolation")
#: What OpenRouter's 400 says when Black Forest Labs' filter refused, with no code beside it (a real call 2026-12-14:
#: "Black Forest Labs blocked this request: it was flagged for sexual or adult content."). Lets a fixed
#: provider message with no code be matched.
BLOCKED_MESSAGE = "blocked this request: it was flagged"


class ImageFailure(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ProviderImage:
    data: bytes
    cost_usd: Optional[Decimal]
    #: Who drew it and on which model (tracking): OpenRouter on the catalogue model, or a
    #: stand-in on its own (`openrouter_standin.draw_instead`).
    provider: str = "openrouter"
    model: Optional[str] = None


@dataclass(frozen=True)
class Jpeg:
    data: bytes
    width: int
    height: int


def _photos_label(first: int, count: int) -> str:
    """"Photo 2", "Photos 2–3" — attached photos by their place."""
    return f"Photo {first}" if count == 1 else f"Photos {first}–{first + count - 1}"


#: What an example photo gives the image model, and what it never does.
_FOLLOW = "take {its} look, layout and kind of humour, not {its} subject, people or words"


def _prompt_text(prompt: str, model: ImageModel, aspect: str, references: int = 0, examples: int = 0) -> str:
    """Postory's text around the prompt. ``references``: the attached photos, the last
    ``examples`` of them examples to follow (``"role": "example"``), the rest bases to change."""
    examples = max(0, min(examples, references))
    bases = references - examples
    its = "its" if examples == 1 else "their"
    if bases and examples:
        text = (
            f"Make one image for a social media post. {_photos_label(1, bases)} "
            f"{'is the image' if bases == 1 else 'are the images'} to change: work from "
            f"{'it' if bases == 1 else 'them'}, change what this request asks and keep the rest as it is. "
            f"{_photos_label(bases + 1, examples)} {'is an example' if examples == 1 else 'are examples'} of the "
            f"style and format to follow: {_FOLLOW.format(its=its)}. Request: {prompt}"
        )
    elif examples:
        photos = "the attached example photo" if examples == 1 else f"the {examples} attached example photos"
        text = (
            f"Generate one image for a social media post, following the style and format of {photos}: "
            f"{_FOLLOW.format(its=its)}. Request: {prompt}"
        )
    elif references:
        photos = "the attached photo" if references == 1 else f"the {references} attached photos (in order)"
        text = (
            f"Make one image for a social media post from {photos}. Work from the photos themselves: "
            f"change what this request asks and keep the rest as it is in them. Request: {prompt}"
        )
    else:
        text = f"Generate one image for a social media post: {prompt}"
    if model.aspect_via == "prompt":
        text += f"\n\nAspect ratio: {aspect}."
    return text


def request_body(
    prompt: str, model: ImageModel, aspect: str, images: Sequence[str] = (), resolution: Optional[str] = None,
    examples: int = 0,
) -> dict:
    """The ``/chat/completions`` body; ``images`` are the input photos' data URIs, bases
    first, the last ``examples`` of them examples to follow.
    ``resolution``: a tier of the model's (None or its default sends no ``image_size``:
    the model's own default, as before tiers; one it lacks is sent as the default)."""
    text = _prompt_text(prompt, model, aspect, len(images), examples)
    content: object = text
    if images:
        content = [{"type": "text", "text": text}] + [
            {"type": "image_url", "image_url": {"url": uri}} for uri in images
        ]
    body: dict = {
        "model": model.id,
        "messages": [{"role": "user", "content": content}],
        "modalities": list(model.modalities),
        "usage": {"include": True},
    }
    config: dict = {"aspect_ratio": aspect} if model.aspect_via == "image_config" else {}
    tier = model.resolution(resolution)
    if tier is not None and tier.id != model.default_resolution:
        config["image_size"] = tier.id
    if config:
        body["image_config"] = config
    return body


def images_request_body(
    prompt: str, model: ImageModel, aspect: str, images: Sequence[str] = (), resolution: Optional[str] = None,
    examples: int = 0,
) -> dict:
    """The ``POST /images`` body (the models with ``endpoint == "images"``): the same text and input photos as
    :func:`request_body` (the photos as ``input_references`` image parts), the shape as ``aspect_ratio``; ``resolution``
    only for a model with more than one tier (one it lacks is sent as its default), ``quality`` only for one that sets it."""
    body: dict = {
        "model": model.id,
        "prompt": _prompt_text(prompt, model, aspect, len(images), examples),
        "aspect_ratio": aspect,
        "response_format": "b64_json",
    }
    if len(model.resolutions) > 1:
        body["resolution"] = model.resolution_or_default(resolution).id
    if model.quality:
        body["quality"] = model.quality
    if images:
        body["input_references"] = [{"type": "image_url", "image_url": {"url": uri}} for uri in images]
    return body


def _images_bytes(payload: dict) -> bytes:
    """The first image of a ``POST /images`` answer (``data[0].b64_json``); a refusal or an answer with none is
    ``no_image`` (a moderation refusal comes as its own non-200 status, read in :func:`call_provider`)."""
    data = payload.get("data")
    first = data[0] if isinstance(data, list) and data and isinstance(data[0], dict) else {}
    raw = first.get("b64_json")
    if not isinstance(raw, str) or not raw:
        raise ImageFailure("no_image")
    try:
        return base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        raise ImageFailure("no_image") from None


def _read(response: httpx.Response, deadline: float) -> bytes:
    chunks: list[bytes] = []
    size = 0
    for chunk in response.iter_bytes():
        if time.monotonic() > deadline:
            raise ImageFailure("timeout")
        size += len(chunk)
        if size > MAX_RESPONSE_BYTES:
            raise ImageFailure("no_image")
        chunks.append(chunk)
    return b"".join(chunks)


def _cost(payload: dict) -> Optional[Decimal]:
    raw = (payload.get("usage") or {}).get("cost")
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        return None
    try:
        cost = Decimal(str(raw))
    except InvalidOperation:
        return None
    return cost if cost.is_finite() and cost >= 0 else None


def _image_bytes(payload: dict) -> bytes:
    choices = payload.get("choices") or []
    choice = choices[0] if choices and isinstance(choices[0], dict) else {}
    message = choice.get("message") or {}
    for image in message.get("images") or []:
        url = ((image or {}).get("image_url") or {}).get("url") or ""
        # Only an inline data URL: never fetch a URL a model answered.
        if url.startswith("data:image/") and ";base64," in url:
            try:
                return base64.b64decode(url.split(";base64,", 1)[1], validate=True)
            except (binascii.Error, ValueError):
                raise ImageFailure("no_image") from None
    if (
        message.get("refusal")
        or choice.get("finish_reason") == "content_filter"
        or str(choice.get("native_finish_reason") or "").upper() in _SAFETY_FINISHES
    ):
        raise ImageFailure("refused_by_provider")
    raise ImageFailure("no_image")


#: Our account at the image provider cannot pay for the call (out of credits, the key over
#: its spend limit): not the prompt, and a retry fails the same until it is topped up.
PROVIDER_UNAVAILABLE = "provider_unavailable"
_PAYMENT_REQUIRED = 402


def _refusal_for_status(status: int, error: object = None) -> str:
    if status == _PAYMENT_REQUIRED or openrouter_limit.is_key_limit(status, error):
        return PROVIDER_UNAVAILABLE
    if status == 403:  # OpenRouter's moderation: the input was flagged
        return "refused_by_provider"
    if status == 408:
        return "timeout"
    return "provider_error"


def _error_of(body: bytes) -> Optional[dict]:
    """The answer's ``error`` object, None when it has none."""
    try:
        payload = json.loads(body)
    except ValueError:
        return None
    error = payload.get("error") if isinstance(payload, dict) else None
    return error if isinstance(error, dict) else None


def _provider_refused(error: Optional[dict]) -> bool:
    """A provider's own policy refusal under a non-200: OpenRouter passes the provider's
    code as ``error.metadata.provider_error_code`` (Seedream 11-17, a 400:
    ``OutputImageSensitiveContentDetected.PolicyViolation``, "may be related to
    copyright restrictions"). Read from that structured code; Black Forest Labs sends none, only the fixed
    :data:`BLOCKED_MESSAGE`."""
    message = error.get("message") if isinstance(error, dict) else None
    if isinstance(message, str) and BLOCKED_MESSAGE in message.lower():
        return True
    metadata = error.get("metadata") if isinstance(error, dict) else None
    code = metadata.get("provider_error_code") if isinstance(metadata, dict) else None
    return isinstance(code, str) and any(mark in code for mark in _POLICY_CODE_MARKS)


def call_provider(
    prompt: str, model: ImageModel, aspect: str, *, images: Sequence[str] = (),
    resolution: Optional[str] = None, client: Optional[httpx.Client] = None, examples: int = 0,
) -> ProviderImage:
    """One generation (``images``: the input photos' data URIs, bases first, the last
    ``examples`` of them examples to follow; ``resolution``: the model's tier, None its
    default). Raises :class:`ImageFailure`; never charges anything."""
    if model.subscription:  # a local run's own subscription: never an API, never paid
        return _call_subscription(prompt, model, aspect, images=images, examples=examples)
    if settings.images_stub_provider:
        return ProviderImage(data=stub_png(aspect, model.resolution_or_default(resolution).side), cost_usd=STUB_COST_USD)
    options = dict(images=images, resolution=resolution, client=client, examples=examples)
    if (instead := openrouter_standin.draw_instead(prompt, model, aspect, **options)) is not None:
        return instead
    access = ai_access.openrouter_media()
    if access is None:
        logger.error("AI image: OPENROUTER_API_KEY is not set", extra={"failure_kind": "ai_image_provider"})
        raise ImageFailure(PROVIDER_UNAVAILABLE)

    timeout = TIMEOUT_WITH_REFERENCES_S if model.slow else TIMEOUT_S
    deadline = time.monotonic() + timeout
    own = client is None
    http = client or httpx.Client(timeout=httpx.Timeout(timeout, connect=10.0))
    try:
        dedicated = model.endpoint == "images"
        with http.stream(
            "POST",
            f"{access.url}{'/images' if dedicated else '/chat/completions'}",
            json=(images_request_body if dedicated else request_body)(prompt, model, aspect, images, resolution, examples),
            headers={
                "Authorization": f"Bearer {access.key}",
                "X-Title": "Postory",
                **ai_access.media_headers(),
            },
        ) as response:
            body = _read(response, deadline)
            status = response.status_code
    except httpx.TimeoutException:
        raise ImageFailure("timeout") from None
    except httpx.HTTPError:
        logger.error("AI image: OpenRouter unreachable", exc_info=True, extra={"failure_kind": "ai_image_provider"})
        raise ImageFailure("provider_error") from None
    finally:
        if own:
            http.close()

    if status != 200:
        error = _error_of(body)
        if (instead := openrouter_standin.draw_instead(prompt, model, aspect, refusal=(status, error),
                                                       **options)) is not None:
            return instead
        code = "refused_by_provider" if _provider_refused(error) else _refusal_for_status(status, error)
        if code in ("provider_error", PROVIDER_UNAVAILABLE):
            logger.error(
                "AI image: OpenRouter answered %s for %s", status, model.id,
                extra={"failure_kind": "ai_image_provider", "status": status,
                       "key_limit": openrouter_limit.is_key_limit(status, error)},
            )
        raise ImageFailure(code)
    try:
        payload = json.loads(body)
    except ValueError:
        raise ImageFailure("no_image") from None
    if not isinstance(payload, dict):
        raise ImageFailure("no_image")
    if payload.get("error"):  # an error delivered with a 200 (mid-stream failures)
        err = payload["error"] if isinstance(payload["error"], dict) else {}
        status = err.get("code")
        code = _refusal_for_status(status, err) if isinstance(status, int) else "provider_error"
        if code in ("provider_error", PROVIDER_UNAVAILABLE):
            logger.error(
                "AI image: OpenRouter answered an error with a 200 for %s", model.id,
                extra={"failure_kind": "ai_image_provider", "status": status,
                       "key_limit": openrouter_limit.is_key_limit(status, err)},
            )
        raise ImageFailure(code)
    data = _images_bytes(payload) if model.endpoint == "images" else _image_bytes(payload)
    return ProviderImage(data=data, cost_usd=_cost(payload), model=model.id)


def _call_subscription(
    prompt: str, model: ImageModel, aspect: str, *, images: Sequence[str] = (), examples: int = 0,
) -> ProviderImage:
    """The picture on the model's local subscription (``local_ai.draw_image``: the bridge's ``/image``), Postory's
    text around the prompt as for every model, the input photos as they are. A subscription that cannot draw fails
    with its own code (``local_ai.IMAGE_FAILURES``: logged out, its limit, the service down) and never falls back to
    a paid model; a run that drew nothing is ``no_image``. Cost 0."""
    from app.services.llm import local_ai

    text = _prompt_text(prompt, model, aspect, len(images), examples)
    photos = []
    for uri in images:  # "data:<mime>;base64,<data>", as every model gets them
        head, _, data = uri.partition(";base64,")
        photos.append((head.removeprefix("data:") or "image/jpeg", base64.b64decode(data)))
    # The bridge takes only the shapes its provider draws (Grok has no 4:5, live 12-05): ask the nearest one it
    # honours, then crop to the asked shape below.
    w, h = (int(x) for x in aspect.split(":"))
    drawn_aspect = aspect if aspect in model.match_aspects else model.resolve_match(w, h)
    try:
        data, drawn_by = local_ai.draw_image(model.subscription, text, drawn_aspect, photos)
    except local_ai.SubscriptionError as exc:
        logger.warning("[LOCAL_AI] image on the %s subscription failed: %s", exc.provider, exc.code)
        raise ImageFailure(local_ai.IMAGE_FAILURES.get(exc.code, "no_image")) from None
    return ProviderImage(data=_in_shape(data, aspect), cost_usd=Decimal("0"), provider=local_ai.ROW_PROVIDER,
                         model=f"{local_ai.ROUTE_PREFIX}{model.subscription}/{drawn_by}")


#: How far a drawn picture's width/height may be from the asked shape's before it is cropped to it (3%).
SHAPE_TOLERANCE = 0.03


def _in_shape(data: bytes, aspect: str) -> bytes:
    """The picture in the asked shape: Codex's image tool takes the shape only in words and drew 3:2 for a 4:5 ask
    once, so one off by more than :data:`SHAPE_TOLERANCE` is centre-cropped to it, as PNG. One already in
    shape, or bytes Pillow cannot read (``to_jpeg`` refuses them next), are returned as they are."""
    from PIL import Image, UnidentifiedImageError

    w, h = (int(x) for x in aspect.split(":"))
    want = w / h
    try:
        with Image.open(io.BytesIO(data)) as img:
            width, height = img.size
            if abs(width / height - want) <= want * SHAPE_TOLERANCE:
                return data
            if width / height > want:  # too wide: keep the full height
                new_w, new_h = round(height * want), height
            else:  # too tall: keep the full width
                new_w, new_h = width, round(width / want)
            left, top = (width - new_w) // 2, (height - new_h) // 2
            out = io.BytesIO()
            img.crop((left, top, left + new_w, top + new_h)).save(out, format="PNG")
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return data
    logger.info("[LOCAL_AI] image drawn %dx%d for %s: cropped to %dx%d", width, height, aspect, new_w, new_h)
    return out.getvalue()


def to_jpeg(data: bytes) -> Jpeg:
    """Decode with Pillow (verify, then load) and re-encode as an RGB JPEG."""
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data)) as probe:
            probe.verify()
        with Image.open(io.BytesIO(data)) as img:
            if img.width * img.height > MAX_PIXELS or img.width < 16 or img.height < 16:
                raise ImageFailure("no_image")
            rgb = img.convert("RGB")
    except ImageFailure:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise ImageFailure("no_image") from None
    from app.services.media import MAX_IMAGE_SIZE

    # A 4K image can pass the media rules' image cap at quality 90: a lower quality
    # keeps it a storable, reusable photo (the post, the library, a later base).
    for quality in (JPEG_QUALITY, *JPEG_FALLBACK_QUALITIES):
        out = io.BytesIO()
        rgb.save(out, format="JPEG", quality=quality, optimize=True)
        if out.tell() <= MAX_IMAGE_SIZE:
            break
    return Jpeg(data=out.getvalue(), width=rgb.width, height=rgb.height)


def reference_jpeg(data: bytes) -> bytes:
    """An input photo as sent: the first frame (a GIF's), RGB on white, the long
    side at most :data:`REFERENCE_MAX_SIDE`, a photo under :data:`REFERENCE_MIN_SIDE` on its
    short side enlarged to it, a JPEG. Raises
    ``ImageFailure("reference_unavailable")`` for bytes that are no image."""
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data)) as img:
            if img.width * img.height > MAX_PIXELS:
                raise ImageFailure("reference_unavailable")
            img.seek(0)
            frame = img.convert("RGBA")
    except ImageFailure:
        raise
    except (UnidentifiedImageError, OSError, ValueError, EOFError, Image.DecompressionBombError):
        raise ImageFailure("reference_unavailable") from None
    flat = Image.new("RGB", frame.size, (255, 255, 255))
    flat.paste(frame, mask=frame.getchannel("A"))
    flat.thumbnail((REFERENCE_MAX_SIDE, REFERENCE_MAX_SIDE), Image.Resampling.LANCZOS)
    short = min(flat.size)
    if short < REFERENCE_MIN_SIDE:
        flat = flat.resize(tuple(max(REFERENCE_MIN_SIDE, round(side * REFERENCE_MIN_SIDE / short)) for side in flat.size),
                           Image.Resampling.LANCZOS)
    out = io.BytesIO()
    flat.save(out, format="JPEG", quality=REFERENCE_JPEG_QUALITY, optimize=True)
    return out.getvalue()


def data_uri(jpeg: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")


def stub_png(aspect: str, side: int = 1024) -> bytes:
    """The local stack's placeholder: a flat lime card in the asked aspect, ``side`` on its long side."""
    from PIL import Image, ImageDraw

    try:
        aw, ah = (int(x) for x in aspect.split(":"))
    except ValueError:
        aw, ah = 1, 1
    w, h = (side, round(side * ah / aw)) if aw >= ah else (round(side * aw / ah), side)
    img = Image.new("RGB", (w, h), (214, 240, 120))
    draw = ImageDraw.Draw(img)
    draw.rectangle((w // 8, h // 8, w - w // 8, h - h // 8), outline=(40, 40, 40), width=8)
    draw.line((w // 8, h // 8, w - w // 8, h - h // 8), fill=(40, 40, 40), width=8)
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()
