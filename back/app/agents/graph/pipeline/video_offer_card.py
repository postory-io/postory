"""The ``video_offer`` card: an AI video the agent's ``video`` action asks for, priced.

The user asks for a video in words with the composer's Video pill showing its price before the send, so the
ask is the confirmation: the agent's ``video`` action (``agent_v2/video_adapters``)
becomes this card and its generation starts in the turn, with the card's ``offer_id`` (``video_offers.read``
follows it: running, then Video N, or failed with its code). Its Regenerate, or a press after a failure, is
``POST /api/videos/generate`` with the card's inputs and that ``offer_id``; "Options…" opens the AI video
dialog with them.

Not for a ``confirm_first`` model (Seedance and HappyWan —, "generation
is really expensive"; it reverses 12-02's rule for those alone): nothing starts on the ask. The card carries
``confirm`` and ``sent_prompt`` — the prompt the model would get, written at the ask with the skills
(``sessions.video_turn.confirm_card``) — and ``skill_ids``; the reply says it is ready to check
(:data:`CONFIRM_LINE`) and its Generate sends that prompt, or the user's edit of it, with ``prompt_as_is``.

:func:`build_card` resolves the choice as ``videos.jobs.request_generation`` does — the model named, else
``models.DEFAULT_MODEL``; the length named (the model's nearest when it takes not that one,
said; a model nobody fixed gives way to the cheapest that makes it and takes the frames), else the model's; the shape named when the model takes it; the resolution named when the model
makes it, else the model's; sound as named where the model lets the user pick, else on — and prices it
(``models.price_credits``, the frames counted). An end frame on a model that takes none stays on the card:
its start is refused ``frame_not_supported``, never dropped. Seedance takes no photo of a real person; the
agent cannot know who a photo shows, so the default stays and a refusal is the generation's
(``real_person_refused``, nothing charged: the card offers the people model then). Each change is an English line the
reply says.
"""

from __future__ import annotations

import math
import re
import uuid
from typing import Optional
from app.edition_text import sold


#: A subscription video model named (words, the Video pill, Video N) whose provider this user has off.
SUBSCRIPTION_OFF_LINE = "Enable this subscription in Settings > General before making videos with it."


def _ratio(aspect: str) -> float:
    w, h = aspect.split(":")
    return int(w) / int(h)


def _nearest(durations: tuple[int, ...], seconds: int) -> int:
    return min(durations, key=lambda d: (abs(d - seconds), d))


def _frame(ref: Optional[dict]) -> Optional[dict]:
    return ({"kind": ref.get("kind") or "chat_photo", "id": str(ref["id"]), "n": ref.get("n"), "url": ref.get("url")}
            if ref is not None else None)


def build_card(
    *, prompt: str = "", model: str = "", aspect: Optional[str] = None, seconds: int = 0,
    start: Optional[dict] = None, end: Optional[dict] = None, post: Optional[dict] = None,
    resolution: Optional[str] = None, sound: Optional[bool] = None, model_fixed: Optional[bool] = None,
    offer_id: Optional[str] = None, reference_photos: int = 0,
    reference_audios: int = 0, reference_videos: int = 0, frame_ratio: Optional[float] = None,
    prompt_as_is: bool = False,
) -> tuple[Optional[dict], list[str]]:
    """``(card or None, lines)``. ``start`` / ``end``: live chat photos ``{kind, id, n, url}``, the first and last
    frames; ``post``: the board post it goes on (its draft, when it has one, is ``post_id``: else the start makes
    its shadow first). ``model_fixed``: whether a length the model can't make keeps it (the nearest length) —
    by default when a model is given; the words' length over the pill's model passes False. ``reference_photos``: how many photos
    the clip shows: a model nobody fixed gives way only to one that takes them; with no model
    named, the clip's reference photos, audio and videos (``reference_videos``: how many this ask names)
    pick the cheapest model that takes them all when the default takes them not — a Seedance model,
    which offers its card to check first, so nothing paid starts unasked. ``frame_ratio``: the start photo's width
    over height — the model's shape nearest it over the one given, never its default's crop.
    ``prompt_as_is``: the agent wrote the finished prompt (the Video Director skill): its lines kept, up to
    the longest any model takes (its model's own bound is the start's ``prompt_too_long``), sent with no writer."""
    from app.services.videos.models import (
        DEFAULT_MODEL, FIRST_FRAME, LAST_FRAME, VIDEO_MODELS, VideoChoiceError, get_model, price_credits,
        validate_choice,
    )
    from app.services.llm.local_ai import SourceValidationError, validate_model

    try:
        validate_model(model)  # kept and refused, never swapped for a paid model
    except SourceValidationError:
        return None, [SUBSCRIPTION_OFF_LINE]
    lines: list[str] = []
    from app.services.videos.models import longest_prompt

    if prompt_as_is:  # a block-by-block scene keeps its lines (MEDIA video-director-plan)
        words = "\n".join(" ".join(line.split()) for line in str(prompt or "").strip().splitlines())
        words = re.sub(r"\n{3,}", "\n\n", words)[:longest_prompt()]
    else:
        words = " ".join(str(prompt or "").split())[:longest_prompt()]
    if not words and start is None:
        return None, ["Say what should happen in the video, or send a photo to bring to life."]
    named = get_model(model)
    fixed = named is not None if model_fixed is None else (model_fixed and named is not None)
    row = named or get_model(DEFAULT_MODEL)
    photos = (start is not None) + (end is not None)

    def takes_all(m) -> bool:
        return ((not reference_photos or m.takes_reference_photos) and (not reference_videos or m.takes_reference_video)
                and (not reference_audios or m.takes_reference_audio)
                and (start is None or FIRST_FRAME in m.frames) and (end is None or LAST_FRAME in m.frames))

    if named is None and (reference_photos or reference_audios or reference_videos) \
            and not takes_all(row):
        takers = [m for m in VIDEO_MODELS.values() if takes_all(m)]
        if takers:
            row = min(takers, key=lambda m: price_credits(m, resolution=m.default_resolution, aspect=m.default_aspect,
                                                          seconds=m.default_duration, sound=True, photos=photos))
    if seconds and seconds not in row.durations and not fixed:
        # Nobody fixed the model: a length it can't make picks the cheapest model that makes it with these
        # frames ("3 seconds" -> Grok).
        fits = [m for m in VIDEO_MODELS.values() if seconds in m.durations
                and (start is None or FIRST_FRAME in m.frames) and (end is None or LAST_FRAME in m.frames)
                and (not reference_photos or m.takes_reference_photos)
                and (not reference_audios or m.takes_reference_audio)]
        if fits:
            row = min(fits, key=lambda m: price_credits(m, resolution=m.default_resolution, aspect=m.default_aspect,
                                                        seconds=seconds, sound=True, photos=photos))
    if seconds and seconds not in row.durations:
        near = _nearest(row.durations, seconds)
        lines.append(f"{row.label} doesn't make {seconds}-second videos, so this one is {near} seconds.")
        seconds = near
    if not seconds:
        seconds = row.default_duration
    if aspect and aspect not in row.aspects:
        lines.append(f"{row.label} doesn't make {aspect} videos, so this one is {row.default_aspect}.")
        aspect = None
    if frame_ratio:
        # The nearest shape; a tie keeps the one given (a 4:3 photo is as far from 1:1 as from 16:9).
        aspect = min(row.aspects, key=lambda a: (round(abs(math.log(_ratio(a) / frame_ratio)), 6), a != aspect))
    aspect = aspect or row.default_aspect
    if resolution and resolution not in row.resolutions:
        # The sharpest it makes below the one asked (1080p on a 720p model: 720p), else its default.
        asked = int(resolution.rstrip("p")) if resolution.rstrip("p").isdigit() else 0
        lower = [r for r in row.resolutions if r.rstrip("p").isdigit() and int(r.rstrip("p")) < asked]
        nearest = lower[-1] if lower else row.default_resolution
        lines.append(f"{row.label} doesn't make {resolution} videos, so this one is {nearest}.")
        resolution = nearest
    resolution = resolution or row.default_resolution
    sound = True if row.sound == "always" or sound is None else bool(sound)
    # An end frame the model takes not is the start's refusal (frame_not_supported), so it is no check here.
    frames = [FIRST_FRAME] * (start is not None) + [LAST_FRAME] * (end is not None and LAST_FRAME in row.frames)
    try:
        validate_choice(row, aspect=aspect, seconds=seconds, resolution=resolution, sound=sound, frames=frames)
    except VideoChoiceError:
        return None, ["I couldn't put that video together. Try other settings in the video options."]
    price = price_credits(row, resolution=resolution, aspect=aspect, seconds=seconds, sound=sound, photos=photos)
    db_post = (post.get("saved_draft_id") or post.get("db_post_id")) if post else None
    card = {
        "kind": "video_offer", "offer_id": str(offer_id or uuid.uuid4()),
        "session_post_id": str(post["id"]) if post else None,
        "video": {
            "prompt": words, "model": row.id, **({"prompt_as_is": True} if prompt_as_is else {}),
            "aspect": aspect, "duration_s": seconds, "resolution": resolution, "sound": sound,
            "start_frame": _frame(start), "end_frame": _frame(end),
            "target": "post" if post else "chat", "post_id": str(db_post) if db_post else None,
            "session_post_id": str(post["id"]) if post else None, "price_credits": int(price),
        },
    }
    return card, lines


#: The reply (and a composer turn's offer message) for a confirm-first model's card: nothing started yet.
#: Its button is named as the card shows it (``reply_language.button_labels``), never translated with the line.
CONFIRM_LINE = ("Your video is ready to check: edit the prompt if you like. "
                + sold("Nothing is charged until you press", "It starts when you press") + " [[GENERATE]].")


def offer_line(card: dict, label: str = "") -> str:
    """The reply's line for a video started in the turn: the most it costs and how long it takes; a local
    subscription's clip (0 credits) says it is free, as the image and video menus do; a copy whose AI
    goes through Postory Cloud shows the price the server gives (``services/ai_prices``)."""
    from app.services.videos import subscription
    from app.services.videos.models import about_time, expected_seconds

    video = card["video"]
    credits = video["price_credits"]
    # 0 credits: free only on a local subscription; else this server's own AI key pays for it, and says no price.
    price = f"up to {credits} credits" if credits \
        else "free (subscription)" if subscription.provider_of(video["model"]) else None
    seconds = expected_seconds(video["model"], video.get("duration_s") or 0, video.get("resolution"))
    return " · ".join(part for part in ("Making video", price, about_time(seconds)) if part)


__all__ = ["CONFIRM_LINE", "OFFER_PROMPT_CHARS", "build_card", "offer_line"]
