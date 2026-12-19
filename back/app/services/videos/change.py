"""Change something inside a finished video: the same clip — its motion, camera, length and sound
kept — with what the user's words ask changed: a thing added, removed or swapped, the scene restyled; with a reference
photo, a person or a thing swapped for the one in it. Never a new take (that is a new generation); never a cut or a
sound track (``videos.edit``, free, no model).

* FLUX Video Edit (its card in ``catalog/changers.py``) on OpenRouter's ``POST /videos``: the words and the clip
  (``input_references`` ``video_url``), nothing else; 3 ¢ per output second, ``usage.cost`` back.
* Kling 4 Flash Edit (its card) on fal.ai's queue (``videos.fal``): ``video_url`` (``@Video1``
  in the words), ``image_urls`` (``@Image1``…), ``keep_audio``; 720p; $0.063 per second of output plus input. It
  refuses a frame side under 700 px, so a smaller clip (our 480p drafts) is scaled up first (:func:`prepare`).

A change is a ``video_generations`` row whose ``model`` is the changer's id, its clip in ``reference_videos`` (with its
size), its photos in ``reference_photos``, the words in ``prompt`` and as sent in ``sent_prompt``: the chat's "Video N"
card, the library file, the limits, the hold and the charge (``credits_for``, never past the price shown) are an AI
video's, as an upscale's (``videos.upscale``). The worker's submit is :func:`submit` (``pipeline.run_submit``); the poll
and the finalize read fal for a fal row (``pipeline.job_status``, ``pipeline.finalize``).
"""

from __future__ import annotations

import base64
import logging
import math
import os
import subprocess
import tempfile
import uuid
from decimal import Decimal
from typing import Optional, Sequence

from fastapi import HTTPException, status
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.user import User
from app.models.video_generation import VideoGeneration
from app.services import ai_prices
from app.services.videos import encode, references
from app.services.videos.generate import VideoFailure
from app.services.videos.models import (
    CHANGERS,
    REFERENCE_SECONDS_SLACK,
    Changer,
    changer_for,
    changer_of,
    expected_seconds,
)

logger = logging.getLogger(__name__)

#: The row's ``source`` when no surface names one.
SOURCE = "change"
#: The longest words a change takes (both models' prompts are short instructions).
PROMPT_MAX = 2000
#: The short side a clip is scaled to for a changer with a ``min_side`` (Kling's 720p output).
SCALE_TO = 720
#: Why a change was refused, in words (MCP and API notes; the app's are its own strings).
MESSAGES = {
    "changer_unknown": "Unknown model: pick flux (words only) or kling (words and photos).",
    "change_prompt_required": "Say what to change in the video.",
    "prompt_too_long": f"Say what to change in at most {PROMPT_MAX} characters.",
    "change_too_long": "This video is longer than this model takes: cut it shorter first (edit_video) or pick the other model.",
    "change_too_short": "This video is shorter than this model takes: pick the other model.",
    "change_photos_not_supported": "FLUX Video Edit takes words only: pick kling to use photos.",
    "too_many_reference_photos": "Too many photos for this model.",
    "change_size_unknown": "This video's frame size is unknown, so it can't be changed.",
    "reference_unavailable": "That video or photo is not a live file of this account.",
    "reference_not_video": "Only a video can be changed.",
    "reference_not_image": "A reference must be a photo.",
}


def _refuse(code: str, **fields) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail={"code": code, **fields})


def get_changer(key: Optional[str], photos: int = 0) -> Changer:
    """The changer a caller names; none named: the one that takes photos when photos are given, else the default
    (``registry.changer_for``). 422 ``changer_unknown``."""
    found = CHANGERS.get(key) if key else changer_for(photos)
    if found is None:
        raise _refuse("changer_unknown")
    return found


# --------------------------------------------------------------------------- prices


def estimate_usd(changer: Changer, seconds: float) -> Decimal:
    """What the changer's own price says this change costs: the clip's seconds × the rate."""
    return changer.rate * Decimal(str(round(float(seconds), 3)))


def price_credits(changer: Changer, seconds: float) -> int:
    """The shown price and the charge's cap: the price the server gives for the estimate, in whole credits, as every
    AI video's."""
    return ai_prices.price(changer, lambda card: estimate_usd(card, seconds))


# --------------------------------------------------------------------------- the clip and the photos


def clip_of(db: Session, user_id, item) -> tuple[references.VideoRef, references.Source]:
    """The caller's live video with its length and frame size (``upscale.clip_of``'s checks); 422
    ``reference_unavailable`` / ``reference_not_video`` / ``change_size_unknown``."""
    from app.services.videos.upscale import clip_of as checked_clip

    try:
        return checked_clip(db, user_id, item)
    except HTTPException as exc:
        if isinstance(exc.detail, dict) and exc.detail.get("code") == "upscale_size_unknown":
            raise _refuse("change_size_unknown") from None
        raise


#: How far past a changer's longest a clip is still taken, cut to the longest by the worker (:func:`prepare`): a
#: model's "20 s" clip is stored a little longer (a Seedance 20 s clip read 20.167 s and was refused).
TRIM_SLACK = 0.5


def sent_seconds(changer: Changer, seconds: float) -> float:
    """The seconds a change sends, prices and bills: the clip's, cut to ``changer``'s longest."""
    return min(float(seconds), float(changer.max_seconds))


def _over(changer: Changer, seconds: Optional[float]) -> bool:
    """The stored clip runs past ``changer``'s longest by more than a hair: the worker cuts it first."""
    return seconds is not None and float(seconds) > changer.max_seconds + REFERENCE_SECONDS_SLACK


def _check(changer: Changer, seconds: float, photos: int) -> None:
    if photos and not changer.max_photos:
        raise _refuse("change_photos_not_supported")
    if photos > changer.max_photos:
        raise _refuse("too_many_reference_photos", max=changer.max_photos)
    if seconds > changer.max_seconds + TRIM_SLACK:
        raise _refuse("change_too_long", max=changer.max_seconds)
    if seconds < changer.min_seconds - REFERENCE_SECONDS_SLACK:
        raise _refuse("change_too_short", min=changer.min_seconds)


def _photo_refs(db: Session, user_id, photos: Sequence) -> list:
    """The reference photos ``[{kind: chat_photo|post_media|library, id}]``, each the user's live image."""
    from app.services.images import references as image_refs

    refs = image_refs.parse(list(photos or []))
    if refs:
        image_refs.validate(db, user_id, refs, len(refs))
    return refs


def options(db: Session, user_id, item, photos: int = 0) -> dict:
    """What each changer would do with this video, for the dialog, the chat, MCP and API: the clip (its size, length)
    and each changer's price, time and whether it takes this clip with ``photos`` photos (``refusal``: a code)."""
    from app.services.videos.edit import resolution_of

    ref, source = clip_of(db, user_id, item)
    seconds = float(ref.seconds or 0)
    out = []
    for changer in CHANGERS.values():
        refusal = None
        try:
            _check(changer, seconds, photos)
        except HTTPException as exc:
            refusal = exc.detail["code"]
        out.append({
            "key": changer.key, "label": changer.label, "summary": changer.summary,
            "price_credits": price_credits(changer, sent_seconds(changer, seconds)),
            "expected_seconds": expected_seconds(changer.id, max(1, round(sent_seconds(changer, seconds))), None),
            "max_photos": changer.max_photos, "min_seconds": changer.min_seconds,
            "max_seconds": changer.max_seconds, "refusal": refusal,
        })
    return {
        "video": {**ref.as_json(), "width": source.width, "height": source.height,
                  "resolution": resolution_of(source.width, source.height)},
        "changers": out, "default": get_changer(None, photos).key,
    }


# --------------------------------------------------------------------------- the request


def request_change(
    db: Session, user: User, item, prompt: str, changer_key: Optional[str] = None, *, photos: Sequence = (),
    session_id: Optional[str] = None, folder_id: Optional[uuid.UUID] = None, idempotency_key: uuid.UUID,
    source: Optional[str] = None, offer_id: Optional[uuid.UUID] = None,
) -> tuple[VideoGeneration, bool]:
    """Write a queued change and enqueue it, or answer the one this key (or offer) made: ``(row, created)``.

    ``session_id`` puts the result in that chat (``session_not_found``) as its next video; without it the clip goes to
    the library (``folder_id`` optional). Refusals: ``change_prompt_required``, ``prompt_too_long``, :func:`clip_of`'s,
    ``changer_unknown``, ``change_photos_not_supported``, ``too_many_reference_photos`` (``max``),
    ``change_too_long`` (``max``) / ``change_too_short`` (``min``), a photo's ``reference_unavailable`` /
    ``reference_not_image``, then an AI video's under the credits lock — 429 ``rate_limited`` / ``too_many_running``,
    the ``credit_limit`` shortfall, ``media_library_full``."""
    from app.plans import FEATURE_VIDEO_EDITING
    from app.services.plan_limits import plan_features, trial_caps
    from app.services.plan_limits.extra_credits import acquire_credits_lock
    from app.services.videos import jobs
    from app.services.videos.edit import resolution_of, shape

    existing = jobs.by_key(db, user.id, idempotency_key) or jobs.by_offer(db, user.id, offer_id)
    if existing is not None:
        return existing, False
    words = (prompt or "").strip()
    if not words:
        raise _refuse("change_prompt_required")
    if len(words) > PROMPT_MAX:
        raise _refuse("prompt_too_long")
    changer = get_changer(changer_key, len(photos or ()))
    ref, clip = clip_of(db, user.id, item)
    _check(changer, float(ref.seconds or 0), len(photos or ()))
    seconds = sent_seconds(changer, float(ref.seconds or 0))
    photo_refs = _photo_refs(db, user.id, photos)
    price = Decimal(price_credits(changer, seconds))
    target = "chat" if session_id else "library"
    # Kling makes 720p; FLUX keeps the clip's frame.
    resolution = "720p" if changer.min_side else resolution_of(clip.width, clip.height)
    if session_id:
        jobs._require_chat(db, user.id, session_id)
    else:
        jobs.require_library_room(db, user, resolution, max(1, math.ceil(seconds)))

    acquire_credits_lock(db, user.id)
    existing = jobs.by_key(db, user.id, idempotency_key) or jobs.by_offer(db, user.id, offer_id)
    if existing is not None:
        db.commit()
        return existing, False
    jobs._require_hourly_room(db, user.id)
    jobs._require_running_room(db, user.id)
    plan_features.require(user, FEATURE_VIDEO_EDITING)
    trial_caps.require_video(db, user, price)
    jobs._require_credits(db, user, price)
    created = db.execute(
        pg_insert(VideoGeneration.__table__)
        .values(
            id=uuid.uuid4(), user_id=user.id, status="queued", model=changer.id, prompt=words,
            sent_prompt=sent_words(changer, words, len(photo_refs)),
            aspect=shape(clip.width, clip.height), duration_s=max(1, round(seconds)), resolution=resolution,
            sound=True, reference_videos=[{**ref.as_json(), "width": clip.width, "height": clip.height}],
            reference_photos=[p.as_json() for p in photo_refs] or None,
            target=target, folder_id=None if session_id else folder_id, session_id=session_id,
            price_credits=price, credits_charged=Decimal("0"), idempotency_key=idempotency_key,
            source=(source or SOURCE)[:16], offer_id=offer_id,
        )
        .on_conflict_do_nothing(constraint="uq_video_generations_user_key")
        .returning(VideoGeneration.__table__.c.id)
    ).first() is not None
    db.commit()
    row = jobs.by_key(db, user.id, idempotency_key)
    if created:
        try:
            jobs.enqueue_submit(row.id)
        except Exception:
            logger.error("Change: not queued for %s", row.id, exc_info=True, extra={"failure_kind": "ai_video_queue"})
            jobs.mark_failed(db, row.id, "internal_error")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail={"code": "queue_unavailable"}) from None
    return row, created


def sent_words(changer: Changer, words: str, photos: int) -> str:
    """The words the model gets: FLUX the user's as they are; Kling's names its inputs as its prompt must (``@Video1``
    the clip, ``@Image1``… the photos), so plain words still point at them."""
    if changer.provider != "fal":
        return words
    named = f" The reference photos are {', '.join(f'@Image{i}' for i in range(1, photos + 1))}." if photos else ""
    return f"Edit @Video1: {words}{named} Keep everything else in @Video1 exactly as it is: its motion, camera and timing."


# --------------------------------------------------------------------------- the worker


def prepare(path: str, changer: Changer, seconds: Optional[float] = None) -> str:
    """The clip ready for ``changer``: as it is, or — a frame side under its ``min_side``, or ``seconds`` past its
    longest (:func:`_over`) — scaled so its short side is :data:`SCALE_TO` and/or cut to its longest, picture
    re-encoded, sound copied: a new temp file the caller removes."""
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0",
         "-f", "mov", path], capture_output=True, timeout=30, check=False, stdin=subprocess.DEVNULL)
    try:
        width, height = (int(v) for v in (probe.stdout or b"").decode().strip().split(",")[:2])
    except ValueError:
        raise VideoFailure("reference_unavailable") from None
    small = bool(changer.min_side) and min(width, height) < changer.min_side
    cut = _over(changer, seconds)
    if not small and not cut:
        return path
    # ``setsar=1``: rounding to an even side leaves a non-square pixel (480×854 → 720×1280 at SAR 2562:2561), and
    # Kling refuses any pixel not 1:1.
    scale = ("scale=720:-2" if width <= height else "scale=-2:720") + ",setsar=1" if small else encode.within(3840)
    fd, out = tempfile.mkstemp(prefix="change-ready-", suffix=".mp4")
    os.close(fd)
    try:
        with encode.one_at_a_time():
            done = subprocess.run(
                ["ffmpeg", "-v", "error", "-y", *encode.READ, "-f", "mov", "-i", path,
                 *(["-t", str(changer.max_seconds)] if cut else []), "-vf", scale, *encode.H264, "-crf", "18", "-c:a", "copy",
                 "-movflags", "+faststart", out],
                capture_output=True, timeout=300, check=False, stdin=subprocess.DEVNULL)
    except VideoFailure:
        os.remove(out)
        raise
    if done.returncode != 0:
        os.remove(out)
        logger.error("Change: preparing the clip failed: %s", (done.stderr or b"")[-300:], extra={"failure_kind": "ai_video_provider"})
        raise VideoFailure("provider_error")
    return out


def _download(source: references.Source) -> str:
    from app.services import r2_storage

    fd, path = tempfile.mkstemp(prefix="change-src-", suffix=".mp4")
    os.close(fd)
    try:
        with open(path, "wb") as fh:
            r2_storage.download_fileobj(source.r2_key, fh)
    except Exception as exc:  # noqa: BLE001 - storage down or the object gone
        os.remove(path)
        raise VideoFailure("storage_unavailable") from exc
    return path


def _clip_url(source: references.Source, changer: Changer, seconds: Optional[float]) -> str:
    """A URL the provider can fetch: the clip's presigned HTTPS URL (``references.public_url``: through Postory Cloud,
    or on fal's storage, when ours gives none) for FLUX; for Kling, or a clip past the changer's longest, the clip made
    ready (:func:`prepare`) and put where the provider fetches it (``references.hosted``)."""
    if not changer.min_side and not _over(changer, seconds):
        return references.public_url(source, changer.provider)
    path = _download(source)
    ready = path
    try:
        ready = prepare(path, changer, seconds)
        return references.hosted(ready, "video/mp4", changer.provider, "AI input - clip to change.mp4")
    finally:
        for p in {path, ready}:
            try:
                os.remove(p)
            except FileNotFoundError:
                pass


def _photo_urls(db: Session, user_id, stored: Optional[list]) -> list[str]:
    """Each reference photo (``inputs.load_reference_photos``: a JPEG data URL, still the user's) put where fal fetches
    it (``references.hosted``: fal's storage, or through Postory Cloud): its HTTPS URL."""
    from app.services.videos.inputs import load_reference_photos

    urls = []
    for data_url in load_reference_photos(db, user_id, stored):
        head, _, data = data_url.partition(",")
        mime = head.removeprefix("data:").split(";")[0] or "image/jpeg"
        fd, path = tempfile.mkstemp(prefix="change-photo-", suffix=".jpg")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(base64.b64decode(data))
            urls.append(references.hosted(path, mime, "fal", f"AI input - photo {len(urls) + 1}.jpg"))
        finally:
            os.remove(path)
    return urls


def request_body(changer: Changer, prompt: str, clip_url: str, photo_urls: Sequence[str], seconds: int) -> dict:
    """The provider's body: OpenRouter's ``POST /videos`` for FLUX, fal's queue body for Kling."""
    if changer.provider == "openrouter":
        return {"model": changer.id, "prompt": prompt,
                "input_references": [{"type": "video_url", "video_url": {"url": clip_url}}]}
    body = {"prompt": prompt, "video_url": clip_url, "keep_audio": True, "resolution": "720p",
            "duration": max(changer.min_seconds, min(changer.max_seconds, int(seconds)))}
    if photo_urls:
        body["image_urls"] = list(photo_urls)
    return body


def submit(db: Session, generation_id) -> str:
    """The change's submit, after ``pipeline.run_submit`` claimed the row (``running``): the clip's and photos' URLs,
    the provider's job, ``provider_job_id`` and the first poll — as an AI video's submit."""
    from app.services.videos import fal, generate, jobs, pipeline, subscription

    row = db.get(VideoGeneration, generation_id)
    values, model, user_id = pipeline._values(row), row.model, row.user_id
    changer = changer_of(model)
    refs, stored_photos = references.stored(row.reference_videos), list(row.reference_photos or [])
    prompt, seconds = row.sent_prompt or row.prompt or "", row.duration_s
    db.rollback()
    try:
        # A change row's model is a changer's, never a subscription model's (no subscription changes video).
        if changer is None or not refs or not prompt or subscription.provider_of(model):
            raise VideoFailure("provider_error")
        source = references.sources(db, user_id, refs[:1])[0]
        db.rollback()
        clip_url = _clip_url(source, changer, refs[0].seconds)
        photo_urls = _photo_urls(db, user_id, stored_photos) if stored_photos else []
        body = request_body(changer, prompt, clip_url, photo_urls, seconds)
        job_id = generate.submit(body) if changer.provider == "openrouter" else fal.submit(changer.id, body)
    except VideoFailure as failure:
        return pipeline.fail(db, generation_id, failure.code, values)
    saved = db.execute(
        update(VideoGeneration)
        .where(VideoGeneration.id == generation_id, VideoGeneration.status == "running")
        .values(provider_job_id=job_id, submitted_at=pipeline._now())
    ).rowcount
    db.commit()
    if not saved:
        logger.error("Change: generation %s closed while its job %s was submitted", generation_id, job_id,
                     extra={"failure_kind": "ai_video_stale"})
        return "failed"
    logger.info("Change: generation %s submitted as %s (%s)", generation_id, job_id, changer.id)
    try:
        jobs.enqueue_poll(generation_id, pipeline.POLL_EVERY_S)
    except Exception:  # noqa: BLE001 - a lost poll is picked up by the next read (revive)
        logger.error("Change: first poll not queued for %s", generation_id, exc_info=True,
                     extra={"failure_kind": "ai_video_queue"})
    return "running"


def job_status(db: Session, model_id: str, job_id: str):
    """A fal row's job state (``fal.status``); None for a row fal does not make. Kling's result names no length, so
    its cost is the rate (``ai_prices.rate``) × the seconds sent (``duration_s``, the body's), as it bills."""
    from dataclasses import replace

    from app.services.videos import fal

    changer = changer_of(model_id)
    if changer is None or changer.provider != "fal":
        return None
    rate = ai_prices.rate(changer)
    state = fal.status(changer.id, job_id, rate)
    if state.status == fal.COMPLETED and state.cost is None:
        seconds = db.query(VideoGeneration.duration_s).filter(VideoGeneration.provider_job_id == job_id).scalar()
        db.rollback()
        if seconds:
            sent = max(changer.min_seconds, min(changer.max_seconds, int(seconds)))
            state = replace(state, cost=(rate * sent).quantize(Decimal("0.000001")))
    return state


def on_fal(model_id: Optional[str]) -> bool:
    changer = changer_of(model_id)
    return changer is not None and changer.provider == "fal"


__all__ = ["MESSAGES", "PROMPT_MAX", "SOURCE", "clip_of", "estimate_usd", "get_changer", "job_status",
           "on_fal", "options", "prepare", "price_credits", "request_body", "request_change", "sent_words", "submit"]
