"""The logic over the AI video cards: what a clip costs, what a model takes, and what
``GET /api/videos/models`` answers. The cards themselves — every model, upscaler and changer, what each takes, makes,
costs and how it is written for — are in ``videos/catalog/`` (one module per model, ``catalog/registry.py``); this
module reads them and never names a model.

**Price**: the shown price is the price the server gives for :func:`estimate_usd`, rounded up to whole credits
(``services/ai_prices``), no margin over the estimate (show the least); the charge is what the clip came
to, never more than shown, the shown price when no cost came back (:func:`credits_for`). A refusal,
a failure or a timeout charges nothing (the jobs' rule).

**Never beside a frame**: a model that takes references drops every ``input_references`` entry beside a
start or end frame, unsaid, and still bills — so a frame and a reference photo, video or audio the caller gave are
refused together (:func:`validate_frames_and_references`, ``frame_with_references``) on every surface.
"""

from __future__ import annotations

import math
from decimal import ROUND_CEILING, Decimal
from typing import Optional, Sequence, Union

from app.services import ai_prices
from app.services.videos.catalog.base import (  # noqa: F401 — the cards' types, read through this module
    REFERENCE_SECONDS_SLACK, UPSCALE_MAX_PARTS,
    ASPECTS, CONTINUE_BY_FRAME, CONTINUE_BY_REFERENCE, CONTINUE_TAIL_SECONDS, DEFAULT_ASPECT, FIRST_FRAME, LAST_FRAME, PROMPT_MAX,
    RESOLUTIONS, SEEDANCE_SIZES, UI_DURATIONS, UI_MIN_DURATION, Changer, PerSecondPricing, SeedanceTokenPricing, Upscaler, VideoModel,
)
from app.services.videos.catalog import registry as _registry
from app.services.videos.catalog.registry import (  # noqa: F401 — the registry, read through this module
    CHANGERS, DEFAULT_CHANGER, DEFAULT_MODEL, DEFAULT_UPSCALER, GENERATORS, RETIRED, SUBSCRIPTION_MODELS, UPSCALERS,
    VIDEO_MODELS, changer_for, changer_of, get_model, known_model, model_for, models_taking, retired,
    upscaler_of,
)

#: The ``model`` of an edit's row (``videos.edit``): the user's own clips joined, trimmed or a part replaced — copied,
#: never re-encoded, no provider, no price, never offered as a model.
EDIT_MODEL = "postory/edit"
#: About how long an edit takes, request to done (its downloads, a copy and the upload).
EDIT_EXPECTED_SECONDS = 12
#: What splitting a long video and joining its 1080p parts back adds to an upscale, about.
UPSCALE_JOIN_SECONDS = 40.0
#: The short side every upscale reaches.
UPSCALE_TARGET = 1080


def model_label(model_id: Optional[str]) -> Optional[str]:
    """The name a generation made with ``model_id`` shows: an edit's, a retired model's own, else its card's."""
    return "Edited video" if model_id == EDIT_MODEL else _registry.model_label(model_id)


class VideoChoiceError(Exception):
    """A choice the model cannot take; ``code`` is the refusal the caller shows (``model_retired``: ``replacement``
    names the model that stands in for it)."""

    def __init__(self, code: str, replacement: Optional[str] = None):
        super().__init__(code)
        self.code = code
        self.replacement = replacement



def ui_durations(model: VideoModel) -> tuple[int, ...]:
    """The dialog's lengths this model takes."""
    return tuple(d for d in UI_DURATIONS if d in model.durations and d >= UI_MIN_DURATION)


def expected_seconds(model: "VideoModel | str | None", duration_s: int, resolution: Optional[str]) -> int:
    """About how long a clip of this model, length and resolution takes from its request to done, in whole seconds:
    its card's ``expected`` (fitted to our own runs) × its ``resolution_factor``. A retired model reads as its
    stand-in; an unknown one gets a middling guess."""
    if model == EDIT_MODEL:
        return EDIT_EXPECTED_SECONDS
    tool = (upscaler_of(model) or changer_of(model)) if isinstance(model, str) else None
    if tool is not None:
        base, per_second = tool.expected
        seconds, parts = max(0, int(duration_s or 0)), 1
        if isinstance(tool, Upscaler) and (parts := tool.parts(seconds)) > 1:
            # A long video's parts are made at the same time, then joined (``videos.upscale_parts``).
            seconds, base = math.ceil(seconds / parts), base + UPSCALE_JOIN_SECONDS
        return int(round(base + per_second * seconds))
    found = model if isinstance(model, VideoModel) else known_model(model)
    base, per_second = found.expected if found is not None else (45.0, 5.0)
    seconds = base + per_second * max(0, int(duration_s or 0))
    if found is not None:
        seconds *= found.resolution_factor.get(resolution or "", 1.0)
    return int(round(seconds))


def about_time(seconds: float) -> str:
    """A usual making time in a line's words: "about 40 s", "about 4 min"."""
    return f"about {round(seconds / 5) * 5 or 5} s" if seconds < 90 else f"about {round(seconds / 60)} min"


def _sound_on(model: VideoModel, sound: bool) -> bool:
    """What is billed: an ``always`` model makes sound whatever was asked."""
    return True if model.sound == "always" else bool(sound)


def reference_billed_seconds(seconds: Sequence[float]) -> int:
    """The reference clips' seconds a price counts: their sum, rounded up to a whole second."""
    total = sum((Decimal(str(s)) for s in seconds), Decimal("0"))
    return int(total.to_integral_value(ROUND_CEILING)) if total > 0 else 0


def estimate_usd(
    model: VideoModel, *, resolution: str, aspect: str, seconds: int, sound: bool, photos: int = 0,
    reference_seconds: int = 0,
) -> Decimal:
    """What OpenRouter's published prices say one clip costs us (``photos``: input images;
    ``reference_seconds``: the reference videos' whole seconds, :func:`reference_billed_seconds`)."""
    return model.pricing.usd(resolution=resolution, aspect=aspect, seconds=int(seconds),
                             sound=_sound_on(model, sound), photos=photos, reference_seconds=int(reference_seconds))


def price_credits(
    model: VideoModel, *, resolution: str, aspect: str, seconds: int, sound: bool, photos: int = 0,
    reference_seconds: int = 0,
) -> int:
    """The shown price, and the charge's cap: the price the server gives for the estimate, in whole credits."""
    return ai_prices.price(model, lambda card: estimate_usd(
        card, resolution=resolution, aspect=aspect, seconds=seconds, sound=sound, photos=photos,
        reference_seconds=reference_seconds))


def fits_list(credits: float) -> list[dict]:
    """What a video of at most ``credits`` can be, no reference videos beside it: each API model (``label``) with its
    longest clip (``seconds``) at every ``resolution`` that has one so cheap, the lowest first."""
    from app.services.videos.catalog.registry import GENERATORS

    fits = []
    for model in GENERATORS.values():
        aspect = "16:9" if "16:9" in model.aspects else model.aspects[0]
        for size in sorted(model.resolutions, key=lambda r: int(r.rstrip("p"))):
            lengths = [s for s in ui_durations(model)
                       if price_credits(model, resolution=size, aspect=aspect, seconds=s, sound=True) <= credits]
            if lengths:
                fits.append({"label": model.label, "seconds": max(lengths), "resolution": size})
    return fits


def fits_within(credits: float) -> str:
    """:func:`fits_list` in words, a model at a time, "" when no model is that cheap."""
    longest: dict[str, list[str]] = {}
    for f in fits_list(credits):
        longest.setdefault(f["label"], []).append(f"{f['seconds']} s at {f['resolution']}")
    return "; ".join(f"{label} up to {' or '.join(clips)}" for label, clips in longest.items())


#: Reference videos' own slack: a 15 s Seedance clip is stored 15.07 s (its audio runs past the picture), so
#: continuing a 15 s part was refused at 0.05. Seedance's own cap is 15 s together.
REFERENCE_VIDEO_SLACK = 0.2


def validate_references(model: VideoModel, seconds: Sequence[float]) -> None:
    """The reference videos (their lengths) this model takes; else :class:`VideoChoiceError`:
    ``reference_not_supported`` (a model that takes none), ``too_many_references``,
    ``reference_too_long`` (together past ``max_reference_seconds``)."""
    if not seconds:
        return
    if not model.takes_reference_video:
        raise VideoChoiceError("reference_not_supported")
    if len(seconds) > model.max_reference_videos:
        raise VideoChoiceError("too_many_references")
    if sum(float(s) for s in seconds) > model.max_reference_seconds + REFERENCE_VIDEO_SLACK:
        raise VideoChoiceError("reference_too_long")


def photo_reference_models() -> list[str]:
    """The ids of the models that take a reference photo, in the list's order (a refusal names them)."""
    return [m.id for m in VIDEO_MODELS.values() if m.takes_reference_photos]


def validate_reference_photos(model: VideoModel, count: int) -> None:
    """``count`` reference photos on this model; else :class:`VideoChoiceError`:
    ``reference_photo_not_supported`` (a model that takes none), ``too_many_reference_photos``."""
    if not count:
        return
    if not model.takes_reference_photos:
        raise VideoChoiceError("reference_photo_not_supported")
    if count > model.max_reference_photos:
        raise VideoChoiceError("too_many_reference_photos")


#: The shortest reference audio Seedance takes (it refuses under 1.8 s).
REFERENCE_AUDIO_MIN_SECONDS = 2


def audio_reference_models() -> list[str]:
    """The ids of the models that take reference audio, in the list's order (a refusal names them)."""
    return [m.id for m in VIDEO_MODELS.values() if m.takes_reference_audio]


def validate_reference_audio(model: VideoModel, seconds: Sequence[float]) -> None:
    """The reference audio (each file's length) this model takes; else :class:`VideoChoiceError`:
    ``reference_audio_not_supported`` (a model that takes none), ``too_many_reference_audios``,
    ``reference_audio_length`` (a file under :data:`REFERENCE_AUDIO_MIN_SECONDS` or past
    ``max_reference_audio_seconds``, or all of them together past it)."""
    if not seconds:
        return
    if not model.takes_reference_audio:
        raise VideoChoiceError("reference_audio_not_supported")
    if len(seconds) > model.max_reference_audios:
        raise VideoChoiceError("too_many_reference_audios")
    cap = model.max_reference_audio_seconds + REFERENCE_SECONDS_SLACK
    if any(float(s) < REFERENCE_AUDIO_MIN_SECONDS - REFERENCE_SECONDS_SLACK for s in seconds) \
            or sum(float(s) for s in seconds) > cap:
        raise VideoChoiceError("reference_audio_length")


def continues_by(model: VideoModel) -> Optional[str]:
    """How ``model`` continues a clip (its card's ``continues_by``), or None."""
    return model.continues_by


def reference_legend(model: VideoModel, *, photos: int = 0, videos: int = 0, audios: int = 0) -> str:
    """What goes before a prompt for ``model``: its name for each file sent beside ours ("Image 1 is reference photo
    1"), from the counts alone, then its card's ``prompt_lead``; "" for a model that reads our words as they are."""
    named = []
    if model.reference_names:
        for name, ours, count in zip(model.reference_names, ("photo", "video", "audio"), (photos, videos, audios)):
            named += [f"{name} {n} is reference {ours} {n}" for n in range(1, count + 1)]
    return (("References: " + ", ".join(named) + ". ") if named else "") + model.prompt_lead


def continue_models() -> list[str]:
    """The models that continue a clip (named with ``continue_not_supported``)."""
    return [m.id for m in VIDEO_MODELS.values() if continues_by(m) is not None]


def nearest_resolution(model: VideoModel, width: Optional[int], height: Optional[int]) -> Optional[str]:
    """The model's resolution whose output size at the clip's shape is closest to a ``width`` × ``height`` clip (a
    continued clip keeps its source's, so the parts join by copy: QA of saw a 480p clip's continuation
    default to 720p). By area against the model's own sizes (:attr:`VideoModel.sizes`), else Seedance's table — a
    480p square clip is 640×640 and its short side alone read it as 720p."""
    if not width or not height:
        return None
    aspect = nearest_aspect(model, width, height)
    sizes = model.sizes
    area = width * height

    def gap(resolution: str) -> float:
        size = sizes.get((resolution, aspect)) or SEEDANCE_SIZES.get((resolution, aspect))
        if size is None:  # no listed size: the short side, as a square of it
            side = int(resolution.rstrip("p"))
            return abs(side * side - min(width, height) ** 2)
        return abs(size[0] * size[1] - area)

    return min(model.resolutions, key=gap)


def nearest_aspect(model: VideoModel, width: Optional[int], height: Optional[int]) -> Optional[str]:
    """The model's shape closest to a ``width`` × ``height`` picture (a continued clip keeps its source's)."""
    if not width or not height:
        return None
    ratio = width / height

    def value(aspect: str) -> float:
        w, h = aspect.split(":")
        return int(w) / int(h)

    return min(model.aspects, key=lambda a: abs(value(a) - ratio))


def validate_frames_and_references(frames: Sequence[str], *, videos: int = 0, photos: int = 0,
                                   audios: int = 0) -> None:
    """A start or end frame with reference videos, photos or audio the caller gave: :class:`VideoChoiceError`
    ``frame_with_references`` — Seedance would drop the references unsaid (audio too), so one
    clip takes a frame or references, never both. Checked after the model takes each (its own refusal first)."""
    if frames and (videos or photos or audios):
        raise VideoChoiceError("frame_with_references")


def credits_for(shown: int, usage_cost: Optional[Decimal]) -> int:
    """What one made clip is charged: what its billed cost comes to at the price the server gives
    (``ai_prices.charged``), never more than ``shown``; ``shown`` when no (usable) cost came back."""
    if usage_cost is None:
        return int(shown)
    try:
        cost = Decimal(usage_cost)
    except (ArithmeticError, ValueError, TypeError):
        return int(shown)
    if not cost.is_finite() or cost < 0:
        return int(shown)
    return min(ai_prices.charged(cost), int(shown))


def validate_choice(
    model: Union[VideoModel, str, None], *, aspect: str, seconds: int, resolution: str, sound: bool,
    frames: Sequence[str] = (),
) -> VideoModel:
    """The model when it takes this choice; else :class:`VideoChoiceError` with the first
    refusal: ``model_retired`` (taken off the list: ``replacement`` names the stand-in; never made on it unasked, its
    price unshown), ``model_unknown``, ``aspect_not_supported``, ``duration_not_supported``,
    ``resolution_not_supported``, ``sound_not_supported`` (sound off on an ``always``
    model), ``frame_not_supported`` (a role it lacks, or one role twice)."""
    if isinstance(model, str) and retired(model) is not None:
        raise VideoChoiceError("model_retired", replacement=retired(model)[1])
    row = get_model(model) if isinstance(model, str) or model is None else model
    if row is None or row.id not in VIDEO_MODELS:
        raise VideoChoiceError("model_unknown")
    if aspect not in row.aspects:
        raise VideoChoiceError("aspect_not_supported")
    if isinstance(seconds, bool) or not isinstance(seconds, int) or seconds not in row.durations:
        raise VideoChoiceError("duration_not_supported")
    if resolution not in row.resolutions:
        raise VideoChoiceError("resolution_not_supported")
    if not sound and row.sound == "always":
        raise VideoChoiceError("sound_not_supported")
    if any(f not in row.frames for f in frames) or len(set(frames)) != len(frames):
        raise VideoChoiceError("frame_not_supported")
    return row


def _sound_key(sound: bool) -> str:
    return "on" if sound else "off"


def _matrix(model: VideoModel, photos: int) -> dict:
    """``[resolution][aspect][str(seconds)][sound "on"/"off"] = credits``."""
    return {
        res: {
            aspect: {
                str(sec): {
                    _sound_key(s): price_credits(model, resolution=res, aspect=aspect, seconds=sec,
                                                 sound=s, photos=photos)
                    for s in model.sound_options
                }
                for sec in model.durations
            }
            for aspect in model.aspects
        }
        for res in model.resolutions
    }


def _photo_extra(model: VideoModel, prices: dict) -> Optional[dict]:
    """Where a start photo changes the price (Grok's per-image fee): the extra credits per
    cell, in the price matrix's shape; None when a photo costs nothing more."""
    with_photo = _matrix(model, photos=1)
    extra = {
        res: {
            aspect: {
                sec: {s: with_photo[res][aspect][sec][s] - credits for s, credits in cells.items()}
                for sec, cells in by_sec.items()
            }
            for aspect, by_sec in by_aspect.items()
        }
        for res, by_aspect in prices.items()
    }
    changed = any(v for a in extra.values() for b in a.values() for c in b.values() for v in c.values())
    return extra if changed else None


def _reference_matrix(model: VideoModel) -> Optional[dict]:
    """A model that takes reference videos: ``[resolution][aspect][str(total)] = credits`` with
    ``total`` = the clip's seconds + the references' whole seconds (:func:`reference_billed_seconds`):
    with a reference, Seedance bills both at one rate, so the sum alone sets the price."""
    if not model.takes_reference_video:
        return None
    # +1: references a hair past the cap (``REFERENCE_SECONDS_SLACK``) bill one more whole second.
    totals = range(min(model.durations) + 1, max(model.durations) + model.max_reference_seconds + 2)
    return {
        res: {
            aspect: {
                str(total): price_credits(model, resolution=res, aspect=aspect, seconds=total - 1, sound=True,
                                          reference_seconds=1)
                for total in totals
            }
            for aspect in model.aspects
        }
        for res in model.resolutions
    }


def _sizes(model: VideoModel) -> dict:
    """``[resolution][aspect]`` → ``[w, h]``, only the sizes known (:attr:`VideoModel.sizes`)."""
    out: dict = {}
    for (res, aspect), (w, h) in model.sizes.items():
        out.setdefault(res, {})[aspect] = [w, h]
    return out


def model_entry(model: VideoModel) -> dict:
    prices = _matrix(model, photos=0)
    return {
        "id": model.id,
        "label": model.label,
        "short_label": model.short_label,
        "chat_key": model.chat_key,
        "maker": model.maker,
        "family": model.family,
        "roles": list(model.roles),
        "continues_by": model.continues_by,
        "summary": model.summary,
        "badges": list(model.badges),
        "people_ok": model.people_ok,
        "frames": list(model.frames),
        "aspects": list(model.aspects),
        "durations": list(model.durations),
        "ui_durations": list(model.ui_durations),
        "resolutions": list(model.resolutions),
        "sizes": _sizes(model),
        "sound": model.sound,
        "defaults": {
            "aspect": model.default_aspect,
            "duration": model.default_duration,
            "resolution": model.default_resolution,
            "sound": True,
        },
        "prices": prices,
        "photo_extra": _photo_extra(model, prices),
        "takes_reference_video": model.takes_reference_video,
        "max_reference_videos": model.max_reference_videos,
        "max_reference_seconds": model.max_reference_seconds,
        "reference_prices": _reference_matrix(model),
        "takes_reference_photos": model.takes_reference_photos,
        "max_reference_photos": model.max_reference_photos,
        "takes_reference_audio": model.takes_reference_audio,
        "max_reference_audios": model.max_reference_audios,
        "max_reference_audio_seconds": model.max_reference_audio_seconds,
        "confirm_first": model.confirm_first,
        "subscription": model.subscription,
        "prompt_max": model.prompt_max,
    }


def longest_prompt() -> int:
    """The longest prompt any model takes: the bound a request's words meet before its model is known."""
    return max([PROMPT_MAX, *(m.prompt_max for m in VIDEO_MODELS.values())])


def catalogue() -> dict:
    """What ``GET /api/videos/models`` answers: every model with its price matrix and the
    defaults."""
    return {
        "models": [model_entry(m) for m in VIDEO_MODELS.values()],
        "default_model": DEFAULT_MODEL,
        "people_model": model_for("people").id,
        "retired": {mid: {"label": name, "replacement": stand} for mid, (name, stand) in RETIRED.items()},
        "default_upscaler": DEFAULT_UPSCALER,
        "default_aspect": DEFAULT_ASPECT,
        "ui_durations": list(UI_DURATIONS),
        "prompt_max": longest_prompt(),
        "upscalers": [upscaler_entry(u) for u in UPSCALERS.values()],
        "changers": [changer_entry(c) for c in CHANGERS.values()],
    }


def _rate(ten_seconds: int, per_second) -> int:
    """Credits a second from the price of ten, at least 1 — 0 only when it is free here (an own key pays it: the open
    edition named "≈ 1 credit/s" for nothing)."""
    return max(1, per_second(ten_seconds)) if ten_seconds > 0 else 0


def upscaler_entry(upscaler: Upscaler) -> dict:
    """An upscaler in the catalogue: its rate told as credits for a second of a 480p clip made 1080p (the usual one;
    Flux is priced by the frame it makes)."""
    from app.services.videos.upscale import price_credits

    return {"id": upscaler.id, "key": upscaler.key, "label": upscaler.label, "summary": upscaler.summary,
            "maker": upscaler.maker, "badge": upscaler.badge or None, "tone": upscaler.tone,
            "max_seconds": upscaler.max_seconds, "part_seconds": upscaler.part_seconds,
            "credits_per_second": _rate(price_credits(upscaler, 480, 854, 10), lambda ten: round(ten / 10))}


def changer_entry(changer: Changer) -> dict:
    """A changer in the catalogue (listed with the models, what it is for said): its rate told as
    credits for a second of the clip it changes."""
    from app.services.videos.change import price_credits

    return {"id": changer.id, "key": changer.key, "label": changer.label, "summary": changer.summary,
            "maker": changer.maker,
            "min_seconds": changer.min_seconds, "max_seconds": changer.max_seconds, "max_photos": changer.max_photos,
            # What it makes: Kling 720p (its min_side scale-up); FLUX keeps the clip's own frame (None).
            "resolution": "720p" if changer.min_side else None,
            "credits_per_second": _rate(price_credits(changer, 10), lambda ten: -(-ten // 10))}
