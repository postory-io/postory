"""Edit videos: the user's own clips joined, trimmed, a part cut out or replaced — one list of
parts, copied, no model, free; written anew only where a copy can't start a part near the second asked.

Every edit is one list of parts, each a clip and an optional range:

* join ``[V1, V2]``; keep 5-8 s ``[V1 5-8]``; cut 5-8 s out ``[V1 0-5, V1 8-]``; replace 1-10 s with V2
  ``[V1 0-1, V2, V1 10-]``.

An edit is a ``video_generations`` row of the pseudo model :data:`EDIT_MODEL`, its parts in ``reference_videos``
(``[{kind, id, seconds, start?, end?}]``), so the chat's "Video N" card, the library file, the "making" state and the
number all come from the machinery AI videos already have. It differs in three things: it costs nothing
(``price_credits`` 0, nothing held or charged), it runs one step on the worker (:func:`run`, called by
``pipeline.run_submit`` right after its claim — no provider job, no poll) and it counts in no AI-video limit
(``jobs.open_count`` and ``hourly_wait`` leave it out; its own are below).

**Copied** ("no re-encoding" — a long upload must not load the server): every step is ``ffmpeg -c copy``,
so the work is the disk and the network, not the CPU. That sets two limits:

* clips join only when a copy plays — the same picture codec, frame size and pixel format, and the same sound format
  (``edit_formats_differ`` / ``edit_size_differs`` / ``edit_sound_differs``); frame rate, bitrate, quality and the
  file type (mp4, mov) may differ. A silent clip among clips with sound gets a silent track (the picture copied);
* a part starts on a key frame: its start moves to the nearest one, :data:`CUT_SLACK_S` at most; the real ranges are
  written back to the row once made. A clip with no key frame there (an AI clip may have one every 10 s) is cut at the
  exact second by writing the edit anew (:func:`write_anew`) — a short video's work of seconds, never a
  long upload's: past :data:`ANEW_MAX_WORK` the start moves up to :data:`CUT_SLACK_LONG_S`, else
  ``edit_cut_not_possible``.

**A sound track** (music or a voice-over made with a connected ElevenLabs, Suno or Higgsfield, or any
audio in Media) goes over the edited video: one audio file, from its second ``start``, laid at the video's second
``at``, and ``mode`` — ``replace`` (the clip's own sound gone), ``under`` (the track quiet under the clip's sound: music
under speech) or ``over`` (the clip's sound quiet under the track: a voice-over over the scene). The picture is still
copied; only the sound is written anew (AAC), which is light. The video keeps its length: a longer track is cut at its
end, a shorter one ends in silence — unless the track repeats (``loop``) to the video's end; ``end`` stops it at its own
second and ``fade_out`` fades the end of what sounds (``audio.edit.bed`` prepares such a track). It is
stored as the row's ``reference_audios`` (:class:`Track`); one whole video with a track is an edit too.

Needs ``ffmpeg`` and ``ffprobe`` in the image (``back/Dockerfile*``). Every failure is a ``VideoFailure`` code; nothing
is charged.
"""

from __future__ import annotations

import json
import logging
import math
import os
import shutil
import tempfile
import time
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional, Sequence

from fastapi import HTTPException, status
from sqlalchemy import func, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.user import User
from app.models.video_generation import VideoGeneration
from app.services import ffmpeg
from app.services.ffmpeg import AUDIO_FORMATS
from app.services.media_types import extension_for
from app.services.videos import encode, references
from app.services.videos.generate import VideoFailure
from app.services.videos.models import ASPECTS, EDIT_MODEL

logger = logging.getLogger(__name__)

#: The row's ``source`` when no surface names one.
SOURCE = "edit"
MAX_PARTS = 10
#: A part shorter than this is no part (a range of a frame or two).
MIN_PART_S = 0.5
#: How far a part's start may move to reach a key frame; further, the edit is written anew (:func:`write_anew`).
CUT_SLACK_S = 0.5
#: The same for an edit too long to write anew; further, ``edit_cut_not_possible``.
CUT_SLACK_LONG_S = 2.0
#: The most an edit may be to be written anew, in pixels × seconds: 3 minutes of 1080p.
ANEW_MAX_WORK = 1080 * 1920 * 180
ANEW_TIMEOUT_S = 180
#: All the clips' bytes together (they are copied to local disk, then once more as the result).
MAX_TOTAL_BYTES = 400 * 1024 * 1024
#: Edits one user has open at once, and starts in a rolling hour (an edit is cheap, never free of limits). An edit
#: written anew holds the container's one encode turn (``encode.one_at_a_time``) up to :data:`ANEW_TIMEOUT_S`:
#: 10 an hour keeps one account to half the hour at most, so other users' edits and paid reference prep get theirs
#: (was 30, a whole hour and more; real use at most 6 an hour).
RUNNING_LIMIT = 2
HOURLY_LIMIT = 10
FFPROBE_TIMEOUT_S = 30
#: Read every clip as the MP4/MOV it was stored as, never a guess by content (``ffmpeg.AUDIO_FORMATS`` says why;
#: ``video_frames`` does the same).
MOV = ("-f", "mov")
#: The longest fade at a track's end (s).
MAX_FADE_S = 30
FFMPEG_TIMEOUT_S = 120
_HOUR = timedelta(hours=1)
#: Why clips that cannot be copied together fail, by what differs.
#: How a sound track goes over the video (:class:`Track`).
TRACK_MODES = ("replace", "under", "over")
#: The quieter sound's level when two play together (``under``: the track; ``over``: the clip's own).
QUIET = 0.3
DIFFERS = {"size": "edit_size_differs", "sound": "edit_sound_differs", "format": "edit_formats_differ"}
#: Why an edit failed on the worker, in words (MCP and API notes; the app's are ``aiVideoFailureText``).
FAILURES = {
    "edit_size_differs": "These videos differ in frame size, so they can't be joined without re-encoding; pick "
                         "videos of the same size.",
    "edit_sound_differs": "These videos have different sound formats, so they can't be joined without re-encoding.",
    "edit_formats_differ": "These videos use different video formats, so they can't be joined without re-encoding.",
    "edit_cut_not_possible": "This video is too long to be cut exactly at that second: pick a start a few seconds "
                             "earlier or later, or a shorter part (an end can be cut anywhere).",
    "edit_failed": "The video couldn't be edited: a file may be damaged.",
}


def is_edit(model: Optional[str]) -> bool:
    return model == EDIT_MODEL


def _refuse(code: str, **fields) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail={"code": code, **fields})


def shape(width: Optional[int], height: Optional[int]) -> str:
    """The nearest of our aspects to a picture of this size; ``16:9`` when it is not known."""
    if not width or not height:
        return "16:9"
    ratios = {"9:16": 9 / 16, "1:1": 1.0, "16:9": 16 / 9}
    ratio = width / height
    return min(ASPECTS, key=lambda a: abs(math.log(ratio / ratios[a])))


def resolution_of(width: Optional[int], height: Optional[int]) -> str:
    """``720p`` for 1280x720 and 720x1280: the short side, as the models name it."""
    side = min(width, height) if width and height else 0
    return f"{side}p" if side else "720p"


# --------------------------------------------------------------------------- the parts and the sound track


@dataclass(frozen=True)
class Track:
    """The audio laid over the edited video: its seconds ``start`` to ``end`` (None: its end), at the video's second
    ``at``; ``loop`` repeats them to the video's end, ``fade_out`` fades the last seconds of what sounds."""

    ref: references.VideoRef
    at: float = 0.0
    start: float = 0.0
    mode: str = "replace"
    end: Optional[float] = None
    loop: bool = False
    fade_out: float = 0.0

    @property
    def plain(self) -> bool:
        """Laid as the file is, from ``start``: nothing to prepare."""
        return self.end is None and not self.loop and not self.fade_out

    def as_json(self) -> dict:
        return {**self.ref.as_json(), "at": round(self.at, 3), "start": round(self.start, 3), "mode": self.mode,
                **({"end": round(self.end, 3)} if self.end is not None else {}),
                **({"loop": True} if self.loop else {}),
                **({"fade_out": round(self.fade_out, 3)} if self.fade_out else {})}


@dataclass(frozen=True)
class Part:
    """One clip of the edit and the range of it kept (seconds; None: its start, its end)."""

    ref: references.VideoRef
    start: Optional[float] = None
    end: Optional[float] = None

    @property
    def whole(self) -> bool:
        return self.start is None and self.end is None

    @property
    def seconds(self) -> float:
        length = float(self.ref.seconds or 0)
        return max(0.0, (length if self.end is None else self.end) - (self.start or 0.0))

    def as_json(self) -> dict:
        return {**self.ref.as_json(),
                **({"start": round(self.start, 3)} if self.start is not None else {}),
                **({"end": round(self.end, 3)} if self.end is not None else {})}


def _second(value) -> Optional[float]:
    if value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        raise _refuse("edit_range_invalid") from None
    if not math.isfinite(out) or out < 0:
        raise _refuse("edit_range_invalid")
    return out


def _parse(items: Sequence) -> list[Part]:
    """``[{kind, id, start?, end?}]`` as given, repeats kept (a clip may come twice); a malformed clip is 422
    ``reference_unavailable``, a malformed range ``edit_range_invalid``."""
    out: list[Part] = []
    for item in items or ():
        get = item.get if isinstance(item, dict) else (lambda name, _item=item: getattr(_item, name, None))
        kind = get("kind")
        try:
            ref_id = uuid.UUID(str(get("id")))
        except (TypeError, ValueError):
            raise _refuse("reference_unavailable") from None
        if kind not in references.KINDS:
            raise _refuse("reference_unavailable")
        start, end = _second(get("start")), _second(get("end"))
        if start is not None and end is not None and end <= start:
            raise _refuse("edit_range_invalid")
        out.append(Part(references.VideoRef(kind, ref_id), start, end))
    return out


def parse_track(item) -> Optional[Track]:
    """``{kind, id, at?, start?, end?, mode?, loop?, fade_out?}`` (a dict or an object) as given; None for none. 422
    ``reference_unavailable`` (a malformed audio), ``edit_range_invalid`` (a malformed second), ``edit_audio_mode``
    (another mode)."""
    if not item:
        return None
    get = item.get if isinstance(item, dict) else (lambda name, _item=item: getattr(_item, name, None))
    refs = references.parse([{"kind": get("kind"), "id": get("id")}], references.AUDIO_KINDS)
    mode = get("mode") or "replace"
    if mode not in TRACK_MODES:
        raise _refuse("edit_audio_mode")
    start, end = _second(get("start")) or 0.0, _second(get("end"))
    if end is not None and end - start < MIN_PART_S:
        raise _refuse("edit_range_invalid")
    return Track(refs[0], _second(get("at")) or 0.0, start, mode, end, bool(get("loop")),
                 min(_second(get("fade_out")) or 0.0, MAX_FADE_S))


def stored_track(rows: Optional[list]) -> Optional[Track]:
    """The row's ``reference_audios`` back as its track (written by :meth:`Track.as_json`)."""
    row = next((r for r in rows or [] if isinstance(r, dict)), None)
    if row is None:
        return None
    return Track(references.VideoRef(row["kind"], uuid.UUID(row["id"]), row.get("seconds"), row.get("name")),
                 float(row.get("at") or 0), float(row.get("start") or 0), row.get("mode") or "replace", row.get("end"),
                 bool(row.get("loop")), float(row.get("fade_out") or 0))


def checked_track(db: Session, user_id, item, seconds: float) -> Optional[Track]:
    """The request's sound track checked: the caller's live audio (any format) with its length, its ``start`` inside
    it and its ``at`` inside the edited video (``seconds`` long). 422: :func:`parse_track`'s, ``reference_not_audio``,
    ``reference_unavailable``, ``edit_audio_range`` (``seconds``: the video's, ``audio_seconds``: the track's)."""
    track = parse_track(item)
    if track is None:
        return None
    ref = references.validate(db, user_id, [track.ref], media="audio", any_format=True)[0]
    length = float(ref.seconds or 0)
    if track.start >= length - MIN_PART_S or track.at >= seconds - MIN_PART_S:
        raise _refuse("edit_audio_range", seconds=round(seconds, 1), audio_seconds=round(length, 1))
    return replace(track, ref=ref, end=track.end if track.end is not None and track.end < length - 0.05 else None)


def stored(rows: Optional[list]) -> list[Part]:
    """The row's ``reference_videos`` back as parts (written by :meth:`Part.as_json`)."""
    return [Part(references.VideoRef(r["kind"], uuid.UUID(r["id"]), r.get("seconds")), r.get("start"), r.get("end"))
            for r in rows or [] if isinstance(r, dict)]


def checked(db: Session, user_id, items: Sequence, *, with_track: bool = False) -> list[Part]:
    """The request's check: each part a live video of the caller with its length, its range inside it (an end past it
    is its end); 422 ``edit_nothing`` (no part, or one whole clip and no sound track — ``with_track``),
    ``edit_too_many`` (``max``),
    ``edit_range_invalid`` (``part``, its ``seconds``), ``reference_unavailable`` / ``reference_not_video``."""
    parts = _parse(items)
    if not parts:
        raise _refuse("edit_nothing")
    if len(parts) > MAX_PARTS:
        raise _refuse("edit_too_many", max=MAX_PARTS)
    lengths = references.validate(db, user_id, [p.ref for p in parts])
    out: list[Part] = []
    for number, (part, ref) in enumerate(zip(parts, lengths), start=1):
        length = float(ref.seconds or 0)
        start = part.start or 0.0
        end = length if part.end is None else min(part.end, length)
        if start >= length or end - start < MIN_PART_S:
            raise _refuse("edit_range_invalid", part=number, seconds=round(length, 1))
        out.append(Part(ref, start if start > 0 else None, end if end < length - 0.05 else None))
    if len(out) == 1 and out[0].whole and not with_track:
        raise _refuse("edit_nothing")
    return out


def kind_of(parts: Sequence[Part], track: Optional[Track] = None) -> str:
    """``sound`` (one whole clip, a track over it), ``join`` (whole clips), ``trim`` (one range of one clip), ``cut``
    (ranges of one clip), else ``replace``."""
    if track is not None and len(parts) == 1 and parts[0].whole:
        return "sound"
    if all(p.whole for p in parts):
        return "join"
    if len(parts) == 1:
        return "trim"
    if len({(p.ref.kind, p.ref.id) for p in parts}) == 1:
        return "cut"
    return "replace"


def _recent_count(db: Session, user_id, since) -> int:
    return db.query(func.count(VideoGeneration.id)).filter(
        VideoGeneration.user_id == user_id, VideoGeneration.model == EDIT_MODEL,
        VideoGeneration.created_at > since).scalar() or 0


def _require_room(db: Session, user_id) -> None:
    from app.services.coded_http_error import CodedHTTPException
    from app.services.videos import jobs

    now = datetime.now(timezone.utc)
    open_edits = db.query(func.count(VideoGeneration.id)).filter(
        VideoGeneration.user_id == user_id, VideoGeneration.model == EDIT_MODEL,
        jobs._live_clause(now)).scalar() or 0
    if open_edits >= RUNNING_LIMIT:
        db.rollback()
        raise CodedHTTPException(status.HTTP_429_TOO_MANY_REQUESTS, {"code": "too_many_running"},
                                 code="too_many_running", fields={"limit": RUNNING_LIMIT})
    recent = _recent_count(db, user_id, now - _HOUR)
    if recent >= HOURLY_LIMIT:
        # room comes back when the start that keeps the count at the limit leaves the hour
        freeing = db.query(VideoGeneration.created_at).filter(
            VideoGeneration.user_id == user_id, VideoGeneration.model == EDIT_MODEL,
            VideoGeneration.created_at > now - _HOUR,
        ).order_by(VideoGeneration.created_at).offset(recent - HOURLY_LIMIT).limit(1).scalar()
        wait = max(1, math.ceil(((freeing + _HOUR) - now).total_seconds())) if freeing else 3600
        db.rollback()
        raise CodedHTTPException(status.HTTP_429_TOO_MANY_REQUESTS, {"code": "rate_limited"},
                                 code="rate_limited", fields={"retry_after": wait, "limit": HOURLY_LIMIT})


def preview(db: Session, user_id, items: Sequence, audio=None) -> dict:
    """What an edit of these parts will be, for the chat's card before it starts: ``{seconds, aspect, resolution,
    parts, audio}`` (the first clip's shape, the ranges and the track as checked; ``audio`` None without one). The
    checks are :func:`request_edit`'s."""
    parts = checked(db, user_id, items, with_track=bool(audio))
    seconds = sum(p.seconds for p in parts)
    track = checked_track(db, user_id, audio, seconds)
    first = references.sources(db, user_id, [parts[0].ref])[0]
    return {"seconds": max(1, round(seconds)), "aspect": shape(first.width, first.height),
            "resolution": resolution_of(first.width, first.height), "parts": [p.as_json() for p in parts],
            "audio": track.as_json() if track else None}


def request_edit(
    db: Session, user: User, items: Sequence, *, session_id: Optional[str] = None,
    folder_id: Optional[uuid.UUID] = None, idempotency_key: uuid.UUID, source: Optional[str] = None,
    offer_id: Optional[uuid.UUID] = None, audio=None,
) -> tuple[VideoGeneration, bool]:
    """Write a queued edit and enqueue it, or answer the one this key made: ``(row, created)``. ``audio``: its sound
    track, ``{kind, id, at?, start?, end?, mode?, loop?, fade_out?}`` (:func:`checked_track`).

    ``session_id`` puts it in that chat (one of the user's: ``session_not_found``) as its next video; without it the
    clip goes to the library (``folder_id`` optional). Refusals: :func:`checked`'s, ``session_not_found``, 429
    ``too_many_running`` and ``rate_limited`` (``retry_after``)."""
    from app.services.plan_limits.extra_credits import acquire_credits_lock
    from app.services.videos import jobs

    existing = jobs.by_key(db, user.id, idempotency_key) or jobs.by_offer(db, user.id, offer_id)
    if existing is not None:
        return existing, False
    parts = checked(db, user.id, items, with_track=bool(audio))
    track = checked_track(db, user.id, audio, sum(p.seconds for p in parts))
    first = references.sources(db, user.id, [parts[0].ref])[0]
    target = "chat" if session_id else "library"
    if session_id:
        jobs._require_chat(db, user.id, session_id)

    acquire_credits_lock(db, user.id)  # one start at a time per user, as an AI video's
    existing = jobs.by_key(db, user.id, idempotency_key) or jobs.by_offer(db, user.id, offer_id)
    if existing is not None:
        db.commit()
        return existing, False
    _require_room(db, user.id)
    created = db.execute(
        pg_insert(VideoGeneration.__table__)
        .values(
            id=uuid.uuid4(), user_id=user.id, status="queued", model=EDIT_MODEL, prompt="",
            aspect=shape(first.width, first.height), duration_s=max(1, round(sum(p.seconds for p in parts))),
            resolution=resolution_of(first.width, first.height), sound=track is not None,
            reference_videos=[p.as_json() for p in parts],
            reference_audios=[track.as_json()] if track else None,
            target=target, folder_id=None if session_id else folder_id,
            session_id=session_id if target == "chat" else None,
            price_credits=Decimal("0"), credits_charged=Decimal("0"), idempotency_key=idempotency_key,
            source=((source or SOURCE)[:16]), offer_id=offer_id,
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
            logger.error("Edit videos: not queued for %s", row.id, exc_info=True,
                         extra={"failure_kind": "ai_video_queue"})
            jobs.mark_failed(db, row.id, "internal_error")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail={"code": "queue_unavailable"}) from None
    return row, created


# --------------------------------------------------------------------------- the worker


@dataclass(frozen=True)
class Streams:
    """What a clip must share with the others for a copy to play: the picture and the sound."""

    video: tuple
    audio: Optional[tuple]
    width: int
    height: int


def _failure(failed: ffmpeg.FfmpegFailed) -> VideoFailure:
    return VideoFailure("timeout" if failed.code == "timeout" else "edit_failed")


def _run(cmd: list[str], timeout: int):
    try:
        return ffmpeg.run(cmd, timeout)
    except ffmpeg.FfmpegFailed as failed:
        raise _failure(failed) from None


def _ffmpeg(args: list[str], out: str, what: str, *, timeout: int = FFMPEG_TIMEOUT_S, made: Optional[str] = None) -> None:
    try:
        ffmpeg.write(args, out, f"Edit videos: {what}", timeout=timeout, made=made)
    except ffmpeg.FfmpegFailed as failed:
        raise _failure(failed) from None


def probe(path: str) -> Streams:
    """The clip's first picture and first sound stream as ``ffprobe`` reads them; ``edit_failed`` for a file it cannot
    read or one with no picture."""
    done = _run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", *MOV, path], FFPROBE_TIMEOUT_S)
    if done.returncode != 0:
        raise VideoFailure("edit_failed")
    try:
        streams = json.loads(done.stdout or b"{}").get("streams") or []
    except ValueError:
        raise VideoFailure("edit_failed") from None
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not (s.get("disposition") or {}).get("attached_pic")), None)
    if video is None:
        raise VideoFailure("edit_failed")
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    rotation = next((int(float(d.get("rotation", 0))) for d in video.get("side_data_list") or []
                     if isinstance(d, dict) and "rotation" in d), 0)
    width, height = int(video.get("width") or 0), int(video.get("height") or 0)
    return Streams(
        video=(video.get("codec_name"), width, height, video.get("pix_fmt"), rotation % 360),
        audio=(audio.get("codec_name"), audio.get("sample_rate"), audio.get("channels")) if audio else None,
        width=width, height=height)


def seconds_of(path: str, *, picture: bool = False) -> float:
    """The file's length (s); ``picture``: its picture's alone (a copied cut's sound runs a frame or two longer)."""
    entries = ["-select_streams", "v:0", "-show_entries", "stream=duration"] if picture else [
        "-show_entries", "format=duration"]
    done = _run(["ffprobe", "-v", "error", *entries, "-of", "csv=p=0", *MOV, path], FFPROBE_TIMEOUT_S)
    try:
        return float((done.stdout or b"0").decode().strip() or 0)
    except ValueError:
        return 0.0


def key_frames(path: str) -> list[float]:
    """When the picture's key frames are (s), read from the packets — nothing is decoded."""
    done = _run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time,flags",
                 "-of", "csv=p=0", *MOV, path], FFPROBE_TIMEOUT_S)
    out: list[float] = []
    for line in (done.stdout or b"").decode("utf-8", "replace").splitlines():
        time, _, flags = line.partition(",")
        if "K" in flags:
            try:
                out.append(float(time))
            except ValueError:
                continue
    return sorted(out)


def differs(clips: Sequence[Streams]) -> Optional[str]:
    """What keeps these clips from one copied file: ``size`` (frame size or turn), ``format`` (picture codec or pixel
    format), ``sound`` (two sound formats); None when they copy together. A silent clip differs in nothing."""
    first = clips[0].video
    if any((c.video[1], c.video[2], c.video[4]) != (first[1], first[2], first[4]) for c in clips[1:]):
        return "size"
    if any((c.video[0], c.video[3]) != (first[0], first[3]) for c in clips[1:]):
        return "format"
    if len({c.audio for c in clips if c.audio}) > 1:
        return "sound"
    return None


def snap(start: float, frames: Sequence[float], end: float, slack: float = CUT_SLACK_LONG_S) -> float:
    """The key frame nearest ``start`` before ``end``; ``edit_cut_not_possible`` when none is within ``slack``."""
    near = min((f for f in frames if f < end - MIN_PART_S), key=lambda f: abs(f - start), default=None)
    if near is None or abs(near - start) > slack:
        raise VideoFailure("edit_cut_not_possible")
    return near


def needs_writing(paths: Sequence[str], parts: Sequence[Part], facts: Sequence[Streams]) -> bool:
    """Some part starts too far from a key frame for a copy, and the edit is small enough to be written anew."""
    frame = facts[0].width * facts[0].height
    if frame > encode.MAX_FRAME:
        return False
    frames: dict[str, list[float]] = {}
    for path, part in zip(paths, parts):
        if not part.start:
            continue
        if path not in frames:
            frames[path] = key_frames(path)
        end = part.end if part.end is not None else float(part.ref.seconds or 0) or seconds_of(path)
        try:
            snap(part.start, frames[path], end, CUT_SLACK_S)
        except VideoFailure:
            return frame * sum(p.seconds for p in parts) <= ANEW_MAX_WORK
    return False


def write_anew(paths: Sequence[str], parts: Sequence[Part], facts: Sequence[Streams], out: str) -> None:
    """The edit as one new H.264 / AAC file, each part cut at its exact seconds; clips turned as they show, a silent one
    silent among clips with sound. Every clip has one frame size (:func:`differs`).

    The parts' pictures are written one after another (opened together, each adds its own frames to the worker's memory:
    ``videos.encode``), then copied one behind the other under a sound written in one go, so no joint is heard."""
    until = time.monotonic() + ANEW_TIMEOUT_S
    workdir = os.path.dirname(out)
    lengths = [part.seconds or seconds_of(path) for path, part in zip(paths, parts)]
    clips = [[*(["-ss", f"{part.start:.3f}"] if part.start else []), "-t", f"{length:.3f}", *MOV, "-i", path]
             for path, part, length in zip(paths, parts, lengths)]
    listing = os.path.join(workdir, "anew.txt")
    with open(listing, "w", encoding="utf-8") as fh:
        for index, (clip, length) in enumerate(zip(clips, lengths)):
            # One time scale for all (the join needs it); ``duration``: the next part starts at its exact second.
            _ffmpeg([*encode.READ, *clip, "-map", "0:v:0", "-vf", "setpts=PTS-STARTPTS,setsar=1", "-fps_mode", "vfr",
                     *encode.H264, "-crf", "16", "-video_track_timescale", "90000"],
                    os.path.join(workdir, f"anew-{index}.mp4"), "the part written anew",
                    timeout=max(1, int(until - time.monotonic())))
            fh.write(f"file 'anew-{index}.mp4'\nduration {length:.3f}\n")
    sound: list[str] = []
    args: list[str] = []
    if any(f.audio for f in facts):
        graph = []
        for index, (clip, fact, length) in enumerate(zip(clips, facts, lengths)):
            args += ["-vn", *clip]
            source = f"[{index}:a:0]" if fact.audio else "anullsrc=r=48000:cl=stereo,"
            graph.append(f"{source}aresample=48000,aformat=channel_layouts=stereo,apad,atrim=0:{length:.3f},"
                         f"asetpts=PTS-STARTPTS[a{index}]")
        graph.append(f"{''.join(f'[a{n}]' for n in range(len(clips)))}concat=n={len(clips)}:v=0:a=1[a]")
        sound = ["-filter_complex", ";".join(graph), "-map", "[a]", "-c:a", "aac", "-b:a", "192k"]
    _ffmpeg([*args, "-f", "concat", "-format_whitelist", "concat,mov", "-i", listing, *sound, "-map",
             f"{len(clips) if sound else 0}:v:0", "-c:v", "copy", "-movflags", "+faststart"], out,
            "the edit written anew", timeout=max(1, int(until - time.monotonic())))


def cut(path: str, part: Part, out: str) -> tuple[str, Part]:
    """The part's range of ``path`` copied to ``out`` (a whole clip is used as it is): ``(file, the part with its real
    range)``. Its start moves to a key frame (:func:`snap`); its end is cut by the copy."""
    if part.whole:
        return path, part
    length = float(part.ref.seconds or 0) or seconds_of(path)
    end = length if part.end is None else part.end
    start = snap(part.start, key_frames(path), end) if part.start else 0.0
    args = (["-ss", f"{start + 0.001:.3f}"] if start > 0 else []) + [
        *MOV, "-i", path, "-t", f"{end - start:.3f}", "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy",
        "-avoid_negative_ts", "make_zero", "-movflags", "+faststart"]
    _ffmpeg(args, out, "the cut")
    made = seconds_of(out, picture=True) or seconds_of(out)
    real_end = None if part.end is None else round(start + made, 3)
    return out, replace(part, start=round(start, 3) if start > 0 else None, end=real_end)


def concat(paths: Sequence[str], out: str, workdir: str, *, cuts: bool = False, rotation: int = 0) -> None:
    """``ffmpeg -f concat -c copy``: the streams as they are, in order, the index first in the file (fast start).

    ``cuts``: some piece was cut, so its last packets overlap the next piece's in time (B-frames): each piece goes
    through MPEG-TS first, whose concat keeps the times rising (an MP4 concat of cuts writes repeated timestamps).
    TS keeps no turn, so ``rotation`` (degrees) is set on the result again."""
    pieces = list(paths)
    if cuts:
        pieces = []
        for index, path in enumerate(paths):
            ts = os.path.join(workdir, f"piece-{index}.ts")
            _ffmpeg([*MOV, "-i", path, "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy", "-f", "mpegts"], ts, "the piece")
            pieces.append(ts)
    listing = os.path.join(workdir, "list.txt")
    with open(listing, "w", encoding="utf-8") as fh:
        for path in pieces:
            fh.write(f"file '{os.path.basename(path)}'\n")  # our own names: no quote to escape
    turn = ["-display_rotation:v:0", str(rotation)] if cuts and rotation else []
    _ffmpeg([*turn, "-f", "concat", "-format_whitelist", "concat,mov,mpegts", "-i", listing, "-c", "copy",
             "-avoid_negative_ts", "make_zero", "-movflags", "+faststart"], out, "the join")


def give_silent_clips_sound(paths: list[str], facts: list[Streams], workdir: str) -> tuple[list[str], list[Streams]]:
    """Clips with no sound among clips with sound: each silent one gets a silent AAC track like the others' (the
    picture is copied, only silence is written), so the whole plays. Left alone when no clip has AAC sound."""
    sound = next((f.audio for f in facts if f.audio and f.audio[0] == "aac" and f.audio[1] and f.audio[2]), None)
    if sound is None or all(f.audio is not None for f in facts):
        return paths, facts
    layout = "mono" if int(sound[2]) == 1 else "stereo"
    out_paths, out_facts = list(paths), list(facts)
    for index, fact in enumerate(facts):
        if fact.audio is not None:
            continue
        path = os.path.join(workdir, f"part-{index}-sound.mp4")
        _ffmpeg([*MOV, "-i", paths[index], "-f", "lavfi", "-i", f"anullsrc=r={sound[1]}:cl={layout}", "-map", "0:v:0",
                 "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-shortest"], path, "the silent track")
        out_paths[index], out_facts[index] = path, probe(path)
    return out_paths, out_facts


def lay_track(video: str, audio: str, track: Track, out: str) -> None:
    """``audio`` laid over ``video`` as ``track`` says: the picture copied, the sound written anew as AAC, the
    video's length kept (a longer track cut, a shorter one ended in silence)."""
    length = seconds_of(video, picture=True) or seconds_of(video)
    delay = int(round(track.at * 1000))
    laid = f"[1:a]aresample=48000,adelay={delay}:all=1,apad[t]" if delay else "[1:a]aresample=48000,apad[t]"
    own = probe(video).audio is not None
    if track.mode == "replace" or not own:
        graph, sound = laid, "[t]"
    elif track.mode == "under":
        graph = f"{laid};[t]volume={QUIET}[q];[0:a]aresample=48000[o];[o][q]amix=inputs=2:duration=longest:normalize=0[m]"
        sound = "[m]"
    else:  # over: the clip's own sound quiet under the track
        graph = f"{laid};[0:a]aresample=48000,volume={QUIET}[o];[o][t]amix=inputs=2:duration=longest:normalize=0[m]"
        sound = "[m]"
    _ffmpeg([*MOV, "-i", video, *(["-ss", f"{track.start:.3f}"] if track.start else []),
             "-format_whitelist", AUDIO_FORMATS, "-i", audio, "-filter_complex", graph, "-map", "0:v:0", "-map", sound,
             "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-t", f"{length:.3f}", "-movflags", "+faststart"], out, "the sound track")


def _prepared(video: str, audio: str, track: Track, workdir: str) -> tuple[str, Track]:
    """The track's file and what is left of ``track`` to lay: its range, repeats and fade are written into a file of
    their own first (``audio.edit.bed``), which then starts at its second 0."""
    if track.plain:
        return audio, track
    from app.services.audio import edit as audio_edit

    length = (seconds_of(video, picture=True) or seconds_of(video)) - track.at
    try:
        made = audio_edit.bed(audio, start=track.start, end=track.end, length=max(length, MIN_PART_S), loop=track.loop,
                              fade_out=track.fade_out, workdir=workdir, timeout=FFMPEG_TIMEOUT_S)
    except ffmpeg.FfmpegFailed as failed:
        raise _failure(failed) from None
    return made, replace(track, start=0.0, end=None, loop=False, fade_out=0.0)


def _download_track(db: Session, user_id, track: Track, workdir: str, room: int) -> str:
    """The track's file in ``workdir``; ``video_too_large`` past ``room`` bytes."""
    from app.services import r2_storage

    source = references.sources(db, user_id, [track.ref], media="audio")[0]
    db.rollback()
    path = os.path.join(workdir, f"track.{extension_for(source.mime_type)}")
    try:
        with open(path, "wb") as fh:
            r2_storage.download_fileobj(source.r2_key, fh)
    except Exception as exc:  # noqa: BLE001 - storage down or the object gone
        logger.error("Edit videos: the sound track not read", exc_info=True, extra={"failure_kind": "ai_video_edit"})
        raise VideoFailure("storage_unavailable") from exc
    if os.path.getsize(path) > room:
        raise VideoFailure("video_too_large")
    return path


def _download(db: Session, user_id, parts: Sequence[Part], workdir: str) -> tuple[list[str], list[references.Source]]:
    from app.services import r2_storage

    sources = references.sources(db, user_id, [p.ref for p in parts])
    db.rollback()  # nothing open across storage
    paths: list[str] = []
    fetched: dict[str, str] = {}
    total = 0
    for index, source in enumerate(sources):
        if source.r2_key in fetched:  # a clip that comes twice is read once
            paths.append(fetched[source.r2_key])
            continue
        path = os.path.join(workdir, f"clip-{index}.mp4")
        try:
            with open(path, "wb") as fh:
                r2_storage.download_fileobj(source.r2_key, fh)
        except Exception as exc:  # noqa: BLE001 - storage down or the object gone
            logger.error("Edit videos: clip %s not read", index, exc_info=True, extra={"failure_kind": "ai_video_edit"})
            raise VideoFailure("storage_unavailable") from exc
        total += os.path.getsize(path)
        if total > MAX_TOTAL_BYTES:
            raise VideoFailure("video_too_large")
        fetched[source.r2_key] = path
        paths.append(path)
    return paths, sources


def _copied(paths: list[str], parts: Sequence[Part], facts: list[Streams], out: str, workdir: str) -> list[Part]:
    """The edit at ``out`` by copying streams; the parts with the ranges really cut (:func:`cut`)."""
    pieces, real = [], []
    for index, (path, part) in enumerate(zip(paths, parts)):
        piece, made = cut(path, part, os.path.join(workdir, f"part-{index}.mp4"))
        pieces.append(piece)
        real.append(made)
    pieces, facts = give_silent_clips_sound(pieces, [facts[i] if pieces[i] == paths[i] else probe(pieces[i])
                                                     for i in range(len(pieces))], workdir)
    if differs(facts):  # a sound no silent track could match (not AAC)
        raise VideoFailure(DIFFERS["sound"])
    if len(pieces) == 1:
        shutil.copyfile(pieces[0], out)  # one range of one clip: already its own file
    else:
        concat(pieces, out, workdir, cuts=any(not p.whole for p in parts), rotation=facts[0].video[4])
    return real


@dataclass(frozen=True)
class Made:
    path: str
    size: int
    streams: Streams
    parts: list[Part]
    seconds: float
    #: The library file's ``source``: "ai" when any clip was AI-made, else "upload".
    origin: str


def make(db: Session, user_id, parts: Sequence[Part], workdir: str, track: Optional[Track] = None) -> Made:
    """The edited file in ``workdir``, ``track`` laid over it (:func:`lay_track`). ``VideoFailure`` for a clip that is gone (``reference_unavailable``), too heavy
    (``video_too_large``), clips a copy cannot put together (:data:`DIFFERS`), a start with no key frame near in an edit too
    long to write anew (``edit_cut_not_possible``) or a file ffmpeg cannot read (``edit_failed``)."""
    paths, sources = _download(db, user_id, parts, workdir)
    facts = [probe(p) for p in paths]
    reason = differs(facts)
    if reason:
        raise VideoFailure(DIFFERS[reason])
    out = os.path.join(workdir, "edited.mp4")
    if needs_writing(paths, parts, facts):
        with encode.one_at_a_time():
            write_anew(paths, parts, facts, out)
        real = list(parts)
    else:
        real = _copied(paths, parts, facts, out, workdir)
    if track is not None:
        audio = _download_track(db, user_id, track, workdir, MAX_TOTAL_BYTES - os.path.getsize(out))
        laid = os.path.join(workdir, "with-sound.mp4")
        audio, track = _prepared(out, audio, track, workdir)
        lay_track(out, audio, track, laid)
        out = laid
    origin = "ai" if any(s.origin == "ai" for s in sources) else "upload"
    return Made(out, os.path.getsize(out), probe(out), real, seconds_of(out), origin)


def _capture(row_values: dict, outcome: str) -> None:
    """``video_edited`` (Product analytics): what kind of edit, how big, how it ended — never a clip or a name."""
    from app.services.analytics import capture, generation_surface

    capture(distinct_id=row_values["user_id"], event="video_edited", properties={
        "kind": row_values["kind"], "parts": row_values["parts"], "duration_s": row_values["duration_s"],
        "outcome": outcome, "target": row_values["target"], "source": row_values["source"],
        "surface": generation_surface(row_values["source"], row_values["target"]),
    }, uuid=uuid.uuid5(row_values["id"], "video_edited"))


def run(db: Session, generation_id) -> str:
    """The edit's one worker step, after ``pipeline.run_submit`` claimed the row (``running``): make the file, take
    the finalisation, store it, settle at 0 credits. The result is ``pipeline``'s own: ``succeeded``, ``failed`` or
    ``skipped`` (taken over)."""
    from app.services.videos import pipeline, store

    row = db.get(VideoGeneration, generation_id)
    parts, user_id, values = stored(row.reference_videos), row.user_id, pipeline._values(row)
    track = stored_track(row.reference_audios)
    facts = {"id": row.id, "user_id": row.user_id, "kind": kind_of(parts, track), "parts": len(parts),
             "duration_s": row.duration_s, "target": row.target, "source": row.source}
    db.rollback()
    workdir = tempfile.mkdtemp(prefix="edit-video-")
    try:
        try:
            made = make(db, user_id, parts, workdir, track)
        except VideoFailure as failure:
            _capture(facts, failure.code)
            return pipeline.fail(db, generation_id, failure.code, values)
        claim = pipeline._claim_finalize(db, generation_id)
        if claim is None:
            return "skipped"
        pipeline._reserve(db, generation_id)
        db.execute(update(VideoGeneration).where(VideoGeneration.id == generation_id).values(
            aspect=shape(made.streams.width, made.streams.height),
            resolution=resolution_of(made.streams.width, made.streams.height),
            sound=made.streams.audio is not None, duration_s=max(1, round(made.seconds)),
            reference_videos=[p.as_json() for p in made.parts]))
        db.commit()
        row = db.get(VideoGeneration, generation_id)
        try:
            fence = pipeline._fence(generation_id, claim)
            if row.target == "chat":
                landed = store.in_chat(db, row, made.path, made.size, fence, source=made.origin)
            else:
                landed = store.Landed(store.in_library(db, row, made.path, made.size, fence, source=made.origin).id)
            result = pipeline._settle(db, generation_id, claim, landed, None)
            _capture({**facts, "duration_s": round(made.seconds, 1)}, result)
            return result
        except pipeline.Superseded:
            db.rollback()
            logger.info("Edit videos: %s taken over; this worker stops", generation_id)
            return "skipped"
        except VideoFailure as failure:
            _capture(facts, failure.code)
            return pipeline.fail(db, generation_id, failure.code, values)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


__all__ = ["DIFFERS", "EDIT_MODEL", "HOURLY_LIMIT", "MAX_PARTS", "Part", "RUNNING_LIMIT", "SOURCE", "TRACK_MODES",
           "Track", "checked", "checked_track", "concat", "cut", "differs", "is_edit", "key_frames", "kind_of",
           "lay_track", "make", "parse_track", "preview", "probe", "request_edit", "resolution_of", "run", "shape",
           "snap", "stored", "stored_track"]
