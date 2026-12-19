"""Recreate a finished video in 1080p: the same clip enlarged and sharpened by one of the
upscalers (``catalog/upscalers.py``) — never a new take — so a cheap 480p draft (Seedance 2.5 Draft) becomes the 1080p clip
to keep for a fraction of a direct 1080p take (video-draft-and-upscale.md).

* Flux Upscale (its card) on OpenRouter's ``POST /videos``: ``input_references`` the
  clip's URL, ``upscale_factor`` (1.5-3: :func:`factor`, the short side to 1080), ``creativity`` 0 (faithful). Priced per
  output megapixel-second (3.5 ¢), ``usage.cost`` back.
* ByteDance Standard (its card's ``request_options``) on fal.ai's queue
  (``videos.fal``): ``target_resolution`` 1080p, ``target_fps`` the clip's own (at most 30: above doubles the price),
  ``enhancement_preset`` ``aigc`` for an AI clip, else ``general``. Priced per output second ($0.0072); its cost is the
  billed ``duration`` × that rate.

An upscale is a ``video_generations`` row whose ``model`` is the upscaler's id, its clip in ``reference_videos``,
``resolution`` 1080p: the chat's "Video N" card, the library file, the "making" state, the limits (an AI video's: it
is a paid model call), the hold, the charge — ``credits_for(price, cost)``, never more than the price shown, nothing
for a failure — all come from the AI-video machinery. The worker's submit is :func:`submit` (``pipeline.run_submit``);
the poll and the finalize read fal for a fal row (``pipeline.job_status``, ``pipeline.finalize``).

A video longer than one job takes (``Upscaler.part_seconds``) is split, its parts made 1080p at the same time and
joined back with the original's sound (``videos.upscale_parts``) — one request, one price, one result;
:func:`options` says in how many parts, before anyone pays. Past ``Upscaler.max_seconds`` it is ``upscale_too_long``.

The clip reaches the provider as a presigned HTTPS URL of our storage; storage that gives none (a local MinIO) has it
put on fal's storage first (``fal.upload``), so a local stack runs the real path too. A copy whose AI goes through
Postory Cloud sends it, and each part, through the cloud (``references.hosted``).
"""

from __future__ import annotations

import logging
import math
import os
import subprocess
import tempfile
import uuid
from decimal import Decimal
from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.user import User
from app.models.video_generation import VideoGeneration
from app.services import ai_prices
from app.services.videos import references, upscale_parts
from app.services.videos.generate import COMPLETED, PENDING, JobStatus, VideoFailure
from app.services.videos.models import (
    DEFAULT_UPSCALER,
    UPSCALE_MAX_PARTS,
    UPSCALE_TARGET,
    UPSCALERS,
    Upscaler,
    expected_seconds,
    upscaler_of,
)

logger = logging.getLogger(__name__)

#: The row's ``source`` when no surface names one.
SOURCE = "upscale"
#: fal's endpoint for the ByteDance upscaler (its tier is a body field).
FAL_ENDPOINT = "fal-ai/bytedance-upscaler/upscale/video"
#: Flux's ``upscale_factor`` bounds (OpenRouter's catalogue).
MIN_FACTOR, MAX_FACTOR = Decimal("1.5"), Decimal("3")
#: The frame rate fal is asked for when the clip's own is unread (our AI clips are 24 fps).
DEFAULT_FPS = 24
MAX_FPS = 30
#: A presigned URL the provider fetches lives this long.
URL_EXPIRES_S = 2 * 3600
#: A long video's source is copied to local disk to be split: at most this much.
MAX_SOURCE_BYTES = 600 * 1024 * 1024
#: Why an upscale was refused or failed, in words (MCP and API notes; the app's are its own strings).
MESSAGES = {
    "upscaler_unknown": "Unknown upscaler: pick " + " or ".join(UPSCALERS) + ".",
    "model_retired": "That upscaler is no longer offered: pick the one in replacement (its price differs).",
    "upscale_not_needed": "This video is 1080p or larger already.",
    "upscale_too_long": "This video is too long for this upscaler, even split into parts (max_seconds: the longest it "
                        "takes): pick another upscaler, or cut the video into shorter ones, recreate each and join them.",
    "upscale_size_unknown": "This video's frame size is unknown, so it can't be upscaled.",
    "reference_unavailable": "That video is not a live video of this account.",
    "reference_not_video": "Only a video can be upscaled.",
}


def _refuse(code: str, **fields) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail={"code": code, **fields})


def get_upscaler(key: Optional[str]) -> Upscaler:
    """The upscaler a caller names (the default when none); 422 ``upscaler_unknown``, or ``model_retired`` with its
    ``replacement`` for one taken off the list (never another unasked, at a price nobody was shown)."""
    from app.services.videos.models import retired

    if key and (gone := retired(key)) is not None:
        raise _refuse("model_retired", replacement=gone[1])
    found = UPSCALERS.get(key or DEFAULT_UPSCALER)
    if found is None:
        raise _refuse("upscaler_unknown")
    return found


# --------------------------------------------------------------------------- sizes and prices


def short_side(width: int, height: int) -> int:
    return min(int(width), int(height))


def factor(width: int, height: int) -> Decimal:
    """Flux's ``upscale_factor``: the short side to 1080, within 1.5-3 (two decimals, rounded down so the frame never
    passes 1080 by more than a pixel or two)."""
    raw = Decimal(UPSCALE_TARGET) / Decimal(short_side(width, height))
    return max(MIN_FACTOR, min(MAX_FACTOR, raw.quantize(Decimal("0.01"), rounding="ROUND_DOWN")))


def output_size(upscaler: Upscaler, width: int, height: int) -> tuple[int, int]:
    """The frame the upscale makes, about: the short side at 1080 (Flux's within its factor bounds)."""
    if upscaler.per_megapixel:
        f = float(factor(width, height))
        return int(round(width * f)), int(round(height * f))
    scale = UPSCALE_TARGET / short_side(width, height)
    return int(round(width * scale)), int(round(height * scale))


def estimate_usd(upscaler: Upscaler, width: int, height: int, seconds: float) -> Decimal:
    """What the upscaler's own price says this upscale costs."""
    secs = Decimal(str(round(float(seconds), 3)))
    if upscaler.per_megapixel:
        w, h = output_size(upscaler, width, height)
        return upscaler.rate * Decimal(w * h) / Decimal(1_000_000) * secs
    return upscaler.rate * secs


def price_credits(upscaler: Upscaler, width: int, height: int, seconds: float) -> int:
    """The shown price and the charge's cap: the price the server gives for the estimate, in whole credits, as every
    AI video's."""
    return ai_prices.price(upscaler, lambda card: estimate_usd(card, width, height, seconds))


# --------------------------------------------------------------------------- the clip


def _parse(item) -> references.VideoRef:
    refs = references.parse([item] if item is not None else [])
    if not refs:
        raise _refuse("reference_unavailable")
    return refs[0]


def clip_of(db: Session, user_id, item) -> tuple[references.VideoRef, references.Source]:
    """The caller's live video ``{kind: library|post_media|chat_video, id}`` with its length and frame size; 422
    ``reference_unavailable`` / ``reference_not_video`` / ``upscale_size_unknown``."""
    ref = references.validate(db, user_id, [_parse(item)])[0]
    try:
        source = references.sources(db, user_id, [ref])[0]
    except VideoFailure:
        raise _refuse("reference_unavailable") from None
    if not source.width or not source.height:
        raise _refuse("upscale_size_unknown")
    return ref, source


#: How far under 1080 a clip's short side may be and still count as 1080p (an upscaler's rounding).
UPSCALE_SLACK = 16


def needs_upscale(width: Optional[int], height: Optional[int]) -> bool:
    """A video below 1080p (its short side under 1080, less :data:`UPSCALE_SLACK`): the one an upscale is offered
    on. Flux lands a few pixels short of its target (1076 from 640 × 1.6875), and that clip is 1080p already."""
    return bool(width and height) and short_side(width, height) < UPSCALE_TARGET - UPSCALE_SLACK


def _check(upscaler: Upscaler, source: references.Source, seconds: float) -> None:
    if not needs_upscale(source.width, source.height):
        raise _refuse("upscale_not_needed")
    if upscaler.parts(seconds) > UPSCALE_MAX_PARTS:
        raise _refuse("upscale_too_long", max=upscaler.max_seconds)


def _whole_seconds(upscaler: Upscaler, seconds: float) -> int:
    """The clip's length as a row keeps it, rounded; up where rounding down would hide that it goes in one part more
    (30.2 s is two parts of 30: its time is two parts')."""
    whole = max(1, round(seconds))
    return whole if upscaler.parts(whole) == upscaler.parts(seconds) else math.ceil(seconds)


def options(db: Session, user_id, item) -> dict:
    """What each upscaler would do with this video, for the dialog, the chat card, MCP and API: the clip (its size,
    length, resolution) and each upscaler's price, time and whether it takes this clip (``refusal``: a code); ``parts``
    over 1: the video is longer than one job takes (``part_seconds``) and is split, made in that many and joined back."""
    from app.services.videos.edit import resolution_of

    ref, source = clip_of(db, user_id, item)
    seconds = float(ref.seconds or 0)
    out = []
    for upscaler in UPSCALERS.values():
        refusal = None
        try:
            _check(upscaler, source, seconds)
        except HTTPException as exc:
            refusal = exc.detail["code"]
        w, h = output_size(upscaler, source.width, source.height)
        out.append({
            "key": upscaler.key, "label": upscaler.label, "summary": upscaler.summary,
            "price_credits": price_credits(upscaler, source.width, source.height, seconds),
            "expected_seconds": expected_seconds(upscaler.id, _whole_seconds(upscaler, seconds), "1080p"),
            "max_seconds": upscaler.max_seconds, "part_seconds": upscaler.part_seconds,
            "parts": 1 if refusal else upscaler.parts(seconds), "width": w, "height": h, "refusal": refusal,
        })
    return {
        "video": {**ref.as_json(), "width": source.width, "height": source.height,
                  "resolution": resolution_of(source.width, source.height)},
        "needs_upscale": needs_upscale(source.width, source.height),
        "upscalers": out, "default": DEFAULT_UPSCALER,
    }


# --------------------------------------------------------------------------- the request


def request_upscale(
    db: Session, user: User, item, upscaler_key: Optional[str] = None, *, session_id: Optional[str] = None,
    folder_id: Optional[uuid.UUID] = None, idempotency_key: uuid.UUID, source: Optional[str] = None,
    offer_id: Optional[uuid.UUID] = None,
) -> tuple[VideoGeneration, bool]:
    """Write a queued upscale and enqueue it, or answer the one this key (or offer) made: ``(row, created)``.

    ``session_id`` puts the result in that chat (one of the user's: ``session_not_found``) as its next video; without
    it the clip goes to the library (``folder_id`` optional). Refusals: :func:`clip_of`'s, ``upscaler_unknown``,
    ``upscale_not_needed``, ``upscale_too_long`` (``max``), then an AI video's under the credits lock — 429
    ``rate_limited`` / ``too_many_running``, the ``credit_limit`` shortfall, ``media_library_full``."""
    from app.plans import FEATURE_VIDEO_EDITING
    from app.services.plan_limits import plan_features, trial_caps
    from app.services.plan_limits.extra_credits import acquire_credits_lock
    from app.services.videos import jobs
    from app.services.videos.edit import shape

    existing = jobs.by_key(db, user.id, idempotency_key) or jobs.by_offer(db, user.id, offer_id)
    if existing is not None:
        return existing, False
    upscaler = get_upscaler(upscaler_key)
    ref, clip = clip_of(db, user.id, item)
    seconds = float(ref.seconds or 0)
    _check(upscaler, clip, seconds)
    price = Decimal(price_credits(upscaler, clip.width, clip.height, seconds))
    target = "chat" if session_id else "library"
    if session_id:
        jobs._require_chat(db, user.id, session_id)
    else:
        jobs.require_library_room(db, user, "1080p", max(1, math.ceil(seconds)))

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
            id=uuid.uuid4(), user_id=user.id, status="queued", model=upscaler.id, prompt="",
            aspect=shape(clip.width, clip.height), duration_s=_whole_seconds(upscaler, seconds), resolution="1080p",
            sound=True, reference_videos=[{**ref.as_json(), "width": clip.width, "height": clip.height}],
            target=target,
            folder_id=None if session_id else folder_id, session_id=session_id,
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
            logger.error("Upscale: not queued for %s", row.id, exc_info=True, extra={"failure_kind": "ai_video_queue"})
            jobs.mark_failed(db, row.id, "internal_error")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail={"code": "queue_unavailable"}) from None
    return row, created


def length_text(seconds: float, part_seconds: int) -> str:
    """A long video's length as it is said: "32", and "30.2" where the whole number would read as no longer than a part."""
    whole = round(float(seconds))
    return str(whole) if whole > part_seconds else f"{math.ceil(float(seconds) * 10) / 10:g}"


def split_note(label: str, seconds: float, part_seconds: int, parts: int) -> Optional[str]:
    """What to tell the user of a video made in parts, before their yes; None for one that goes whole."""
    if parts <= 1:
        return None
    return (f"This video is {length_text(seconds, part_seconds)} s long and {label} takes at most {part_seconds} s at a time, so it will "
            f"be split into {parts} parts, each made 1080p, and joined back into one video with its own sound. The price "
            "is for the whole video.")


def chat_entry(row: VideoGeneration, state: dict, ts: float) -> dict:
    """The chat's message for an upscale started from a video's Recreate in 1080p: a ``video_offer``
    card of this row (its ``offer_id`` the row's), at the chat's end — "making" with its progress, then the 1080p
    video in its place (``video_offers.read``); its clip named by its number ("Video 3")."""
    from app.services.chat_attachments import registry
    from app.services.sessions import video_turn

    card = {
        "kind": "video_offer", "offer_id": str(row.offer_id), "session_post_id": None,
        "video": {"prompt": "", "model": row.model, "aspect": row.aspect, "duration_s": row.duration_s,
                  "resolution": row.resolution, "sound": True, "start_frame": None, "end_frame": None,
                  "target": "chat", "post_id": None, "session_post_id": None,
                  "price_credits": int(row.price_credits or 0),
                  "reference_videos": registry.numbered(state, list(row.reference_videos or [])),
                  "generation": video_turn.generation(row)},
    }
    return {"ts": ts, "cards": [card], "outside": True, "id": f"{video_turn.OFFER_PREFIX}{row.offer_id}"}


# --------------------------------------------------------------------------- the worker


def _fps(url: str) -> int:
    """The clip's frame rate read by ``ffprobe`` from its URL, whole, at most :data:`MAX_FPS`; :data:`DEFAULT_FPS`
    when unread."""
    try:
        done = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=avg_frame_rate",
             "-of", "csv=p=0", "-f", "mov", url], capture_output=True, timeout=30, check=False, stdin=subprocess.DEVNULL)
        num, _, den = (done.stdout or b"").decode().strip().partition("/")
        fps = float(num) / float(den or 1)
    except (OSError, subprocess.SubprocessError, ValueError, ZeroDivisionError):
        return DEFAULT_FPS
    return min(MAX_FPS, max(1, int(round(fps)))) if fps > 0 else DEFAULT_FPS


def request_body(upscaler: Upscaler, url: str, width: int, height: int, fps: int, ai_made: bool) -> dict:
    """The provider's body: OpenRouter's ``POST /videos`` for Flux, fal's queue body for ByteDance."""
    if upscaler.provider == "openrouter":
        return {"model": upscaler.id, "prompt": "Upscale this clip.",
                "input_references": [{"type": "video_url", "video_url": {"url": url}}],
                "upscale_factor": float(factor(width, height)), "creativity": 0}
    return {"video_url": url, "target_resolution": "1080p", "target_fps": fps,
            "enhancement_preset": "aigc" if ai_made else "general", **upscaler.request_options}


def submit(db: Session, generation_id) -> str:
    """The upscale's submit, after ``pipeline.run_submit`` claimed the row (``running``): the clip's URL, the
    provider's job, ``provider_job_id`` (a long one's: ``part_job_ids``) and the first poll — as an AI video's
    submit."""
    from app.services.videos import fal, generate, jobs, pipeline, subscription

    row = db.get(VideoGeneration, generation_id)
    values, upscaler, user_id, row_model = pipeline._values(row), upscaler_of(row.model), row.user_id, row.model
    refs = references.stored(row.reference_videos)
    db.rollback()
    try:
        # An upscale row's model is an upscaler's, never a subscription model's (no subscription upscales video).
        if upscaler is None or not refs or subscription.provider_of(row_model):
            raise VideoFailure("provider_error")
        source = references.sources(db, user_id, refs[:1])[0]
        db.rollback()
        if not source.width or not source.height:
            raise VideoFailure("reference_unavailable")

        def send(url: str, fps: int) -> str:
            body = request_body(upscaler, url, source.width, source.height, fps, source.origin == "ai")
            return generate.submit(body) if upscaler.provider == "openrouter" else fal.submit(FAL_ENDPOINT, body)

        if upscaler.parts(source_seconds := float(refs[0].seconds or 0)) > 1:
            part_ids = _submit_parts(user_id, upscaler, source, source_seconds, send)
            # Never one part's id here: whoever read only this column would store that part as the whole video.
            job_id, part_job_ids = f"parts-{len(part_ids)}", upscale_parts.SEPARATOR.join(part_ids)
        else:
            url = references.public_url(source, upscaler.provider)
            job_id, part_job_ids = send(url, _fps(url) if upscaler.provider == "fal" else DEFAULT_FPS), None
    except VideoFailure as failure:
        return pipeline.fail(db, generation_id, failure.code, values)
    saved = db.execute(
        update(VideoGeneration)
        .where(VideoGeneration.id == generation_id, VideoGeneration.status == "running")
        .values(provider_job_id=job_id, part_job_ids=part_job_ids, submitted_at=pipeline._now())
    ).rowcount
    db.commit()
    if not saved:
        logger.error("Upscale: generation %s closed while its job %s was submitted", generation_id,
                     part_job_ids or job_id, extra={"failure_kind": "ai_video_stale"})
        return "failed"
    logger.info("Upscale: generation %s submitted as %s (%s)", generation_id, part_job_ids or job_id, upscaler.id)
    try:
        jobs.enqueue_poll(generation_id, pipeline.POLL_EVERY_S)
    except Exception:  # noqa: BLE001 - a lost poll is picked up by the next read (revive)
        logger.error("Upscale: first poll not queued for %s", generation_id, exc_info=True,
                     extra={"failure_kind": "ai_video_queue"})
    return "running"


def _fetch(source: references.Source, path: str) -> None:
    from app.services import r2_storage

    try:
        with open(path, "wb") as fh:
            r2_storage.download_fileobj(source.r2_key, fh)
    except Exception as exc:  # noqa: BLE001 - storage down or the object gone
        logger.error("Upscale: the video was not read", exc_info=True, extra={"failure_kind": "ai_video_storage"})
        raise VideoFailure("storage_unavailable") from exc
    if os.path.getsize(path) > MAX_SOURCE_BYTES:
        raise VideoFailure("video_too_large")


def _submit_parts(user_id, upscaler: Upscaler, source: references.Source, seconds: float, send) -> list[str]:
    """A long video's submit: split (:func:`upscale_parts.split`), each part put where the provider can fetch it, every
    part's job started. The jobs' ids in order."""
    with tempfile.TemporaryDirectory(prefix="upscale-split-") as workdir:
        path = os.path.join(workdir, "video.mp4")
        _fetch(source, path)
        pieces = upscale_parts.split(path, seconds, upscaler.parts(seconds), upscaler.part_seconds, workdir)
        fps = _fps(path) if upscaler.provider == "fal" else DEFAULT_FPS
        try:
            urls = [references.staged_url(user_id, piece, upscaler.provider, f"AI input - part {n} to upscale.mp4")
                    for n, piece in enumerate(pieces, 1)]
        except VideoFailure:
            raise
        except Exception as exc:  # noqa: BLE001 - storage down
            logger.error("Upscale: a part was not stored", exc_info=True, extra={"failure_kind": "ai_video_storage"})
            raise VideoFailure("storage_unavailable") from exc
        # Every part is ready before the first is paid for.
        return [send(url, fps) for url in urls]


def job_status(model_id: str, job_id: str) -> JobStatus:
    """The upscale's state now, where its model makes it (fal's cost from the billed seconds). A long video's: failed as
    soon as one part is, completed once every part is — ``parts`` then, and the parts' cost together."""
    from app.services.videos import fal, generate, subscription

    upscaler = upscaler_of(model_id)
    if upscaler is None or subscription.provider_of(model_id):  # no subscription upscales video
        raise VideoFailure("provider_error")

    def one(part: str) -> JobStatus:
        return fal.status(FAL_ENDPOINT, part, ai_prices.rate(upscaler)) if upscaler.provider == "fal" \
            else generate.status(part)

    ids = job_id.split(upscale_parts.SEPARATOR)
    if len(ids) == 1:
        return one(job_id)
    jobs = [one(part) for part in ids]
    failed = next((j for j in jobs if j.failure), None)
    if failed is not None:
        return failed
    if any(j.status != COMPLETED for j in jobs):
        return JobStatus(status=PENDING, error=None, cost=None, content_url=None)
    costs = [j.cost for j in jobs]
    return JobStatus(status=COMPLETED, error=None, cost=None if None in costs else sum(costs, Decimal("0")),
                     content_url=None, parts=tuple((part, j.content_url) for part, j in zip(ids, jobs)))


def download_parts(db: Session, row: VideoGeneration, job: JobStatus, path: str) -> int:
    """A long upscale's finished parts fetched at the same time and joined at ``path`` with the original's sound
    (:func:`upscale_parts.join`); the bytes written. Any failure is a ``VideoFailure``, as a download's."""
    from concurrent.futures import ThreadPoolExecutor

    from app.services.videos import fal, generate, subscription

    if subscription.provider_of(row.model):  # no subscription upscales video
        raise VideoFailure("provider_error")
    fal_made, user_id = on_fal(row.model), row.user_id
    source = references.sources(db, user_id, references.stored(row.reference_videos)[:1])[0]
    db.rollback()  # nothing open across the downloads
    with tempfile.TemporaryDirectory(prefix="upscale-join-") as workdir:
        def fetch(item) -> str:
            number, (part, url) = item
            piece = os.path.join(workdir, f"made-{number:03d}.mp4")
            if fal_made:
                fal.download(url or "", piece)
            else:
                generate.download(part, piece, url=url)
            return piece

        with ThreadPoolExecutor(max_workers=len(job.parts)) as pool:
            pieces = list(pool.map(fetch, enumerate(job.parts)))
        original = os.path.join(workdir, "video.mp4")
        _fetch(source, original)
        return upscale_parts.join(pieces, original, path, workdir)


def on_fal(model_id: Optional[str]) -> bool:
    upscaler = upscaler_of(model_id)
    return upscaler is not None and upscaler.provider == "fal"


__all__ = ["FAL_ENDPOINT", "MESSAGES", "SOURCE", "clip_of", "download_parts", "estimate_usd", "factor", "get_upscaler",
           "job_status", "split_note", "chat_entry", "needs_upscale", "on_fal", "options", "output_size", "price_credits", "request_body", "request_upscale",
           "submit"]
