"""An uploaded video read once, kept and paid for once (``media_video_notes``).

One path for the chat (``watch_video``), MCP and the public API: :func:`start` claims the file, reserves its price
(``plans.video_price``, an ``assistant_requests`` row of kind ``video_read``) and queues the read on the worker
(``tasks.video_notes``); :func:`wait` gives its result. What holds:

* one file, one read: the row is the claim (``pending``), so a second ask, wherever it comes from, waits for the
  first and pays nothing; a ready note is free for good;
* paid only when read: the note and the charge are one commit; a failure, a file deleted meanwhile or a worker that
  died (a claim older than :data:`CLAIM_S`, the reservation's own life) costs nothing and may be asked again. The
  claim's id is its reservation's, so a generation's end knows a read that is done from one still running
  (``post_generations.finish``);
* a Stop of the chat turn changes nothing: the read ends on the worker and is paid for, and the next ask has it free.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import or_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app import edition
from app.config import settings
from app.models.assistant_request import AssistantRequest
from app.models.media_asset import MediaAsset
from app.models.media_video_note import MediaVideoNote
from app.models.user import User
from app.plans import VIDEO_READ_MAX_SECONDS, video_price

logger = logging.getLogger(__name__)

PENDING, READY, FAILED = "pending", "ready", "failed"
#: A read still pending after this long died with its worker (``ASSISTANT_RESERVATION_TTL_SECONDS``: its credits
#: are free again by then).
CLAIM_S = 600
#: A read that waited this long in the queue is not begun: it could end after :data:`CLAIM_S`, its credits spent on
#: something else by then (``tasks.video_notes.TIME_LIMIT_S`` is the rest).
QUEUE_S = 180
#: How long a chat turn waits for a read: the longest video takes about a minute.
CHAT_WAIT_S = 200.0
_POLL_S = 0.7

# Why a video is not read at all (``VideoNotReadable.code``); a read that failed names ``videos.read``'s code.
TOO_LONG = "video_too_long"
NOT_A_VIDEO = "not_a_video"
NOT_FOUND = "media_not_found"
NO_KEY = "video_reading_off"

MESSAGES = {
    TOO_LONG: f"This video is longer than {VIDEO_READ_MAX_SECONDS // 60} minutes, so it can't be read.",
    NOT_A_VIDEO: "That file is not a video.",
    NOT_FOUND: "That video is not in the media library.",
    NO_KEY: "This server can't read videos: its administrator sets GEMINI_API_KEY in the .env file.",
}
FAILED_LINE = "The video couldn't be read. Try again."


class VideoNotReadable(Exception):
    """This file is never read: nothing was reserved."""

    def __init__(self, code: str) -> None:
        super().__init__(MESSAGES[code])
        self.code, self.message = code, MESSAGES[code]


@dataclass(frozen=True)
class Reading:
    """Where a video's read stands; the note's fields once ``ready``. ``credits``: what this ask was charged (0 for
    a video read before, and for one that failed)."""

    asset_id: uuid.UUID
    status: str
    seconds: float = 0.0
    credits: float = 0.0
    summary: str = ""
    details: str = ""
    on_screen_text: str = ""
    transcript: str = ""
    language: str = ""
    verbatim: bool = True


def _reading(row: Optional[MediaVideoNote], asset_id: uuid.UUID, credits: float = 0.0) -> Reading:
    if row is None:  # the file was deleted while it was read
        return Reading(asset_id, FAILED)
    if row.status != READY:
        stale = row.status == PENDING and row.claimed_at < _stale_before()
        status = FAILED if stale else row.status
        return Reading(asset_id, status, row.seconds or 0.0, 0.0 if status == FAILED else credits)
    # Its file may prove shorter than its stored length: :func:`run` charges the length it read.
    paid = min(credits, video_price(row.seconds or 0.0))
    return Reading(asset_id, READY, row.seconds or 0.0, paid, row.summary, row.details, row.on_screen_text,
                   row.transcript, row.language, row.is_verbatim)


def _stale_before() -> datetime:
    return datetime.now(timezone.utc) - timedelta(seconds=CLAIM_S)


def _asset(db: Session, user_id: uuid.UUID, asset_id: uuid.UUID) -> MediaAsset:
    from fastapi import HTTPException

    from app.services.media_library import owned_asset

    try:
        asset = owned_asset(db, user_id, asset_id)
    except HTTPException as exc:
        raise VideoNotReadable(NOT_FOUND) from exc
    if asset.media_type != "video":
        raise VideoNotReadable(NOT_A_VIDEO)
    return asset


def _report(asset_id: uuid.UUID, user_id: uuid.UUID, exc: BaseException) -> None:
    """A read that failed, told to product analytics with its user (``analytics_handler`` forwards this module's warnings too):
    an error where the fault is ours or the model route's (its key, an outage, a timeout, a full queue, a bug), a
    warning where this one file gives nothing to read."""
    from app.services.videos.read import UNREADABLE, VideoReadError

    kind = "video_read"
    if isinstance(exc, VideoReadError):
        kind = "video_read_misconfigured" if exc.misconfigured else exc.code
    ours = kind != UNREADABLE
    logger.log(logging.ERROR if ours else logging.WARNING, "[VIDEO_NOTE] asset=%s not read: %s", asset_id, exc,
               exc_info=exc if ours else None, extra={"failure_kind": kind, "user_id": str(user_id)})


def _length(db: Session, asset: MediaAsset) -> float:
    """The video's length (s), read from the file itself at its upload, else now. The read itself checks it."""
    if asset.duration_seconds:
        return float(asset.duration_seconds)
    from app.services.r2_storage import generate_presigned_get_url
    from app.services.videos.edit import seconds_of
    from app.services.videos.generate import VideoFailure
    from app.services.videos.read import TIMEOUT, UNREADABLE, VideoReadError

    asset_id, user_id, url = asset.id, asset.user_id, generate_presigned_get_url(asset.r2_key)
    db.rollback()  # no transaction stays open over the network
    seconds, code = 0.0, UNREADABLE
    try:
        seconds = seconds_of(url)
    except VideoFailure as exc:
        code = TIMEOUT if exc.code == "timeout" else UNREADABLE
    if seconds <= 0:
        failed = VideoReadError(code, "no length")
        _report(asset_id, user_id, failed)
        raise failed
    db.query(MediaAsset).filter(MediaAsset.id == asset_id).update(
        {"duration_seconds": seconds}, synchronize_session=False)
    db.commit()
    return seconds


def current(db: Session, user_id: uuid.UUID, asset_id: uuid.UUID) -> Optional[Reading]:
    """Where this user's video stands; None when no read was ever asked for."""
    row = db.query(MediaVideoNote).filter(
        MediaVideoNote.asset_id == asset_id, MediaVideoNote.user_id == user_id,
    ).populate_existing().first()
    return _reading(row, asset_id) if row is not None else None


def _claim(db: Session, user_id: uuid.UUID, asset_id: uuid.UUID, claim_id: uuid.UUID, seconds: float) -> bool:
    """Take the file for one read: True for the one ask that does. Commits."""
    values = {"status": PENDING, "claim_id": claim_id, "claimed_at": datetime.now(timezone.utc), "seconds": seconds,
              "error_code": None}
    taken = db.execute(
        insert(MediaVideoNote).values(asset_id=asset_id, user_id=user_id, **values)
        .on_conflict_do_update(
            index_elements=[MediaVideoNote.asset_id], set_=values,
            where=or_(MediaVideoNote.status == FAILED,
                      (MediaVideoNote.status == PENDING) & (MediaVideoNote.claimed_at < _stale_before())),
        ).returning(MediaVideoNote.asset_id)
    ).first()
    db.commit()
    return taken is not None


def _drop_claim(db: Session, asset_id: uuid.UUID, claim_id: uuid.UUID, code: str) -> None:
    db.query(MediaVideoNote).filter(
        MediaVideoNote.asset_id == asset_id, MediaVideoNote.claim_id == claim_id, MediaVideoNote.status == PENDING,
    ).update({"status": FAILED, "error_code": code}, synchronize_session=False)
    db.commit()


def start(db: Session, user: User, asset_id: uuid.UUID, *, beside: float = 0.0) -> Reading:
    """The video's note, or its read started and paid for if it succeeds (module docstring). Blocking.

    ``beside``: ``assistant_credit.reserve``'s. Raises :class:`VideoNotReadable`, ``VideoReadError`` (a file with no
    readable length) and the credit gate's ``LimitExceeded`` / ``SubscriptionRequired``; none leaves anything held."""
    from app.services import assistant_credit
    from app.services.llm import gemini_media

    user_id = user.id
    asset = _asset(db, user_id, asset_id)
    known = current(db, user_id, asset_id)
    if known is not None and known.status != FAILED:
        return known
    if not edition.CLOUD and not settings.gemini_api_key:
        raise VideoNotReadable(NO_KEY)
    seconds = _length(db, asset)
    if seconds > VIDEO_READ_MAX_SECONDS:
        raise VideoNotReadable(TOO_LONG)
    claim_id, price = uuid.uuid4(), video_price(seconds)
    if not _claim(db, user_id, asset_id, claim_id, seconds):
        return current(db, user_id, asset_id) or Reading(asset_id, FAILED)
    reservation = None
    try:
        reservation = assistant_credit.reserve(
            db, user, model=gemini_media.MODEL, kind=assistant_credit.VIDEO_READ, cost=price, beside=beside,
            reservation_id=claim_id)
        from app.tasks.video_notes import read_video_note

        read_video_note.delay(str(asset_id), str(claim_id), str(reservation))
    except BaseException:
        db.rollback()
        _drop_claim(db, asset_id, claim_id, "not_started")
        if reservation is not None:
            assistant_credit.settle_sync(reservation, user_id, "failed", "the read was not queued")
        raise
    logger.info("[VIDEO_NOTE] asset=%s started seconds=%.0f credits=%g", asset_id, seconds, price)
    return Reading(asset_id, PENDING, seconds, price)


def run(asset_id: uuid.UUID, claim_id: uuid.UUID, reservation: uuid.UUID) -> str:
    """The worker's half: read the claimed video, keep the note and charge it, or let both go."""
    from app.database import SessionLocal
    from app.services import assistant_credit
    from app.services.r2_storage import generate_presigned_get_url
    from app.services.videos.edit import seconds_of
    from app.services.videos.read import TIMEOUT, UNREADABLE, VERSION, VideoReadError, read_video

    with SessionLocal() as db:
        row = db.query(MediaVideoNote).filter(
            MediaVideoNote.asset_id == asset_id, MediaVideoNote.claim_id == claim_id, MediaVideoNote.status == PENDING,
        ).first()
        asset = db.get(MediaAsset, asset_id)
        if row is None or asset is None:
            user_id = asset.user_id if asset is not None else None
            if user_id is not None:
                assistant_credit.settle_sync(reservation, user_id, "failed", "the video is gone")
            return "gone"
        user_id, paid_seconds, url = row.user_id, float(row.seconds or 0), generate_presigned_get_url(asset.r2_key)
        late = row.claimed_at < datetime.now(timezone.utc) - timedelta(seconds=QUEUE_S)
    code = UNREADABLE
    try:
        if late:
            raise VideoReadError(TIMEOUT, "it waited too long in the queue")
        seconds = seconds_of(url)
        if seconds <= 0 or video_price(seconds) > video_price(paid_seconds) or seconds > VIDEO_READ_MAX_SECONDS:
            # Longer than what was paid for: its stored length was wrong, the next ask prices the real one.
            with SessionLocal() as db:
                db.query(MediaAsset).filter(MediaAsset.id == asset_id).update(
                    {"duration_seconds": seconds if seconds > 0 else None}, synchronize_session=False)
                db.commit()
            raise VideoReadError(UNREADABLE, f"{seconds:.0f} s in the file, {paid_seconds:.0f} s stored")
        note = asyncio.run(read_video(url, seconds))
    except BaseException as exc:
        code = getattr(exc, "code", code) if isinstance(exc, VideoReadError) else "internal_error"
        with SessionLocal() as db:
            _drop_claim(db, asset_id, claim_id, str(code)[:40])
        assistant_credit.settle_sync(reservation, user_id, "failed", str(exc)[:500])
        _report(asset_id, user_id, exc)
        if isinstance(exc, VideoReadError):
            return FAILED
        raise
    with SessionLocal() as db:
        kept = db.query(MediaVideoNote).filter(
            MediaVideoNote.asset_id == asset_id, MediaVideoNote.claim_id == claim_id, MediaVideoNote.status == PENDING,
        ).update({
            "status": READY, "seconds": seconds, "summary": note.summary, "details": note.details,
            "on_screen_text": note.on_screen_text, "transcript": note.transcript, "language": note.language,
            "is_verbatim": note.verbatim, "reader_version": VERSION,
        }, synchronize_session=False)
        price = video_price(seconds)
        db.query(AssistantRequest).filter(AssistantRequest.id == reservation, AssistantRequest.credits > price).update(
            {"credits": price}, synchronize_session=False)
        # A claim lost (the file deleted, or a read that ran past its life) is never charged; a reservation its
        # post generation already released stays released, the note kept.
        assistant_credit.stage_status(db, reservation, "success" if kept else "failed")
        db.commit()
    # Once more over the committed note: a generation that ended between the two found the read not done yet and left
    # its charge to this one (``post_generations.finish``). Settles the extra credits too.
    assistant_credit.settle_sync(reservation, user_id, "success" if kept else "failed")
    logger.info("[VIDEO_NOTE] asset=%s %s", asset_id, "read" if kept else "read after its claim was lost")
    return READY if kept else "lost"


async def wait(user_id: uuid.UUID, reading: Reading, seconds: float) -> Reading:
    """``reading`` once its read ended, or as it stands after ``seconds``."""
    from app.database import SessionLocal
    from app.services.loop_safe_locks import run_off_loop

    def look() -> Reading:
        with SessionLocal() as db:
            row = db.query(MediaVideoNote).filter(
                MediaVideoNote.asset_id == reading.asset_id, MediaVideoNote.user_id == user_id).first()
            return _reading(row, reading.asset_id, reading.credits)

    end = asyncio.get_running_loop().time() + seconds
    while reading.status == PENDING and asyncio.get_running_loop().time() < end:
        await asyncio.sleep(_POLL_S)
        reading = await run_off_loop(look)
    return reading


def forget(db: Session, asset_ids: list[uuid.UUID]) -> None:
    """Erase what was read of deleted files; the caller commits. A read still running finds its claim gone."""
    if asset_ids:
        db.query(MediaVideoNote).filter(MediaVideoNote.asset_id.in_(asset_ids)).delete(synchronize_session=False)
