"""Edit audio: the user's own sounds trimmed, a part cut out, joined, looped to a length and
faded — one list of parts, no model, free, as ``videos.edit`` does with clips.

Every edit is one list of parts, each an audio and an optional range: keep 10-20 s ``[A 10-20]``; cut 5-8 s out
``[A 0-5, A 8-]``; join ``[A, B]``. ``length`` then repeats the whole up to that many seconds, or cuts it there;
``fade_in`` and ``fade_out`` are seconds at its ends. The result is a new MP3 in the media library (:data:`BITRATE`,
44.1 kHz, stereo), the sources stay. The same edit of the same files writes the same bytes, so the library answers the
file it already has.

**At once, no queue** (as ``video_frames``): the caller waits, so the work is bounded — :data:`MAX_SECONDS`,
:data:`MAX_TOTAL_BYTES`, :data:`DEADLINE_S` of ffmpeg and :data:`SLOTS` edits at a time in a container
(``audio_edit_busy``). Ranges are cut after decoding: a seek in an MP3 lands where its frames fall, not at the second.
Joints get :data:`SMOOTH_S` of fade on each side, or the jump between two waves clicks.

:func:`bed` is the same work for a video's sound track (``videos.edit``): a range looped and faded to the picture's
length, on that queue's own limits.
"""

from __future__ import annotations

import fcntl
import math
import os
import shutil
import tempfile
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Iterator, Optional, Sequence

from fastapi import status
from sqlalchemy.orm import Session

from app.services import ffmpeg
from app.services.coded_http_error import CodedHTTPException
from app.services.media_types import extension_for
from app.services.videos import references

MAX_PARTS = 20
#: How far past its file's end a part may be asked to go (a length said in round seconds): it stops at the end.
END_SLACK_S = 1.0
#: The result's longest, in seconds.
MAX_SECONDS = 600
#: All the files together: they are copied to local disk first.
MAX_TOTAL_BYTES = 100 * 1024 * 1024
#: ffmpeg's time for one edit, all steps together (a tool call's own limit is 30 s).
DEADLINE_S = 20
SLOTS = 2
#: How long an edit waits for a slot before ``audio_edit_busy``.
SLOT_WAIT_S = 4
MIN_PART_S = 0.1
SMOOTH_S = 0.01
BITRATE = "192k"
RATE = 44100
MIME = "audio/mpeg"
_MP3 = ("-c:a", "libmp3lame", "-b:a", BITRATE, "-map_metadata", "-1", "-fflags", "+bitexact", "-flags:a", "+bitexact")
#: Working files: exact to the sample, half a WAV's size.
_FLAC = ("-c:a", "flac", "-compression_level", "0", "-sample_fmt", "s16")
_FORMAT = f"aresample={RATE},aformat=sample_fmts=s16:channel_layouts=stereo"

#: Each refusal in words (MCP and API; the app says its own).
MESSAGES = {
    "reference_unavailable": "One of these audio files is not among this user's files any more.",
    "reference_not_audio": "One of these files is not an audio.",
    "audio_edit_nothing": "Nothing to change: give a range, two or more audios, a length or a fade.",
    "audio_edit_too_many": f"An edit takes at most {MAX_PARTS} parts.",
    "audio_range_invalid": "A part's start and end must be inside that audio, end after start, at least 0.1 s apart.",
    "audio_too_long": f"The new audio can be at most {MAX_SECONDS // 60} minutes long.",
    "audio_too_large": f"These audio files are over {MAX_TOTAL_BYTES // (1024 * 1024)} MB together.",
    "audio_unreadable": "One of these audio files couldn't be read: it may be damaged.",
    "audio_edit_busy": "Other audio edits are running; try again in a few seconds.",
    "audio_edit_timeout": "This edit takes too long; use a shorter part or fewer files.",
    "storage_unavailable": "The file storage didn't answer; try again.",
}
_STATUS = {
    "audio_edit_busy": status.HTTP_503_SERVICE_UNAVAILABLE,
    "storage_unavailable": status.HTTP_503_SERVICE_UNAVAILABLE,
}


class AudioRefused(CodedHTTPException):
    """An edit that cannot be made: ``code`` (:data:`MESSAGES`) and the numbers that explain it."""

    def __init__(self, code: str, **fields):
        super().__init__(_STATUS.get(code, status.HTTP_422_UNPROCESSABLE_CONTENT), MESSAGES[code], code=code,
                         fields=fields)


@dataclass(frozen=True)
class Part:
    """One audio of the edit and the range of it kept (seconds; None: its start, its end)."""

    ref: references.VideoRef
    start: Optional[float] = None
    end: Optional[float] = None

    @property
    def whole(self) -> bool:
        return not self.start and self.end is None


@dataclass(frozen=True)
class Plan:
    """An edit as asked, its numbers checked; what needs the files themselves is checked on them."""

    parts: tuple[Part, ...]
    length: Optional[float] = None
    fade_in: float = 0.0
    fade_out: float = 0.0

    @property
    def untouched(self) -> bool:
        return len(self.parts) == 1 and self.parts[0].whole and self.length is None and not (
            self.fade_in or self.fade_out)


@dataclass(frozen=True)
class Edited:
    asset: Any
    #: The library already held this very file.
    duplicate: bool
    seconds: float


# --------------------------------------------------------------------------- the request


def _number(value, code: str = "audio_range_invalid") -> Optional[float]:
    if value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        raise AudioRefused(code) from None
    if not math.isfinite(out) or out < 0:
        raise AudioRefused(code)
    return out


def plan_of(items: Sequence, *, length=None, fade_in=None, fade_out=None) -> Plan:
    """``[{kind, id, start?, end?}]`` (dicts or objects; ``references.AUDIO_KINDS``) and the numbers, checked as
    far as they go without the files; :class:`AudioRefused`."""
    parts: list[Part] = []
    for number, item in enumerate(items or (), start=1):
        get = item.get if isinstance(item, dict) else (lambda name, _item=item: getattr(_item, name, None))
        try:
            ref_id = uuid.UUID(str(get("id")))
        except (TypeError, ValueError):
            raise AudioRefused("reference_unavailable") from None
        if get("kind") not in references.AUDIO_KINDS:
            raise AudioRefused("reference_unavailable")
        start, end = _number(get("start")), _number(get("end"))
        if end is not None and end - (start or 0.0) < MIN_PART_S:
            raise AudioRefused("audio_range_invalid", part=number)
        parts.append(Part(references.VideoRef(get("kind"), ref_id), start, end))
    if not parts:
        raise AudioRefused("audio_edit_nothing")
    if len(parts) > MAX_PARTS:
        raise AudioRefused("audio_edit_too_many", max=MAX_PARTS)
    wanted = _number(length)
    if wanted is not None and wanted < MIN_PART_S:
        raise AudioRefused("audio_range_invalid")
    if wanted is not None and wanted > MAX_SECONDS:
        raise AudioRefused("audio_too_long", max_seconds=MAX_SECONDS)
    return Plan(tuple(parts), wanted, _number(fade_in) or 0.0, _number(fade_out) or 0.0)


# --------------------------------------------------------------------------- the files


class _Clock:
    """ffmpeg's one deadline over an edit's steps."""

    def __init__(self, seconds: float):
        self._until = time.monotonic() + seconds

    def left(self) -> float:
        left = self._until - time.monotonic()
        if left <= 0:
            raise ffmpeg.FfmpegFailed("timeout")
        return left


def seconds_of(path: str, timeout: float = 10) -> float:
    """The audio's length as its file says it; ``FfmpegFailed`` ``refused`` when it holds no readable sound."""
    done = ffmpeg.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                       "stream=duration:format=duration", "-of", "default=nw=1:nk=1", "-format_whitelist",
                       ffmpeg.AUDIO_FORMATS, path], timeout)
    lengths = []
    for line in (done.stdout or b"").decode("utf-8", "replace").split():
        try:
            lengths.append(float(line))
        except ValueError:
            continue
    if done.returncode != 0 or not lengths or max(lengths) <= 0:
        raise ffmpeg.FfmpegFailed("refused")
    return max(lengths)


def _cut(path: str, ranges: Sequence[tuple[float, Optional[float]]], outs: Sequence[str], clock: _Clock) -> None:
    """Every range of one file, each to its own working file, the file decoded once."""
    ends = [end for _, end in ranges]
    until = [] if None in ends else ["-t", f"{max(ends) + 0.1:.3f}"]
    split = "".join(f"[s{n}]" for n in range(len(ranges)))
    graph = [f"[0:a:0]{_FORMAT},asplit={len(ranges)}{split}"]
    maps: list[str] = []
    for n, (start, end) in enumerate(ranges):
        stop = "" if end is None else f":end={end:.4f}"
        graph.append(f"[s{n}]atrim=start={start:.4f}{stop},asetpts=PTS-STARTPTS[o{n}]")
        maps += ["-map", f"[o{n}]", *_FLAC, *([outs[n]] if n < len(ranges) - 1 else [])]
    ffmpeg.write([*until, "-format_whitelist", ffmpeg.AUDIO_FORMATS, "-i", path, "-filter_complex", ";".join(graph),
                  *maps], outs[-1], "the audio cut", timeout=clock.left())


def _edges(seconds: float, before: float, after: float) -> str:
    """Fades of ``before`` and ``after`` seconds at a piece's ends, as a filter (empty for none)."""
    before, after = min(before, seconds), min(after, seconds)
    return ",".join([*([f"afade=t=in:d={before:.3f}"] if before else []),
                     *([f"afade=t=out:st={max(0.0, seconds - after):.4f}:d={after:.3f}"] if after else [])])


def _join(pieces: Sequence[tuple[str, float]], workdir: str, name: str, clock: _Clock) -> tuple[str, float]:
    """The pieces one after another, each joint smoothed."""
    if len(pieces) == 1:
        return pieces[0]
    graph, args = [], []
    for n, (path, seconds) in enumerate(pieces):
        args += ["-i", path]
        edges = _edges(seconds, SMOOTH_S if n else 0, SMOOTH_S if n < len(pieces) - 1 else 0)
        graph.append(f"[{n}:a]{edges}[p{n}]")
    graph.append(f"{''.join(f'[p{n}]' for n in range(len(pieces)))}concat=n={len(pieces)}:v=0:a=1[a]")
    out = os.path.join(workdir, f"{name}.flac")
    ffmpeg.write([*args, "-filter_complex", ";".join(graph), "-map", "[a]", *_FLAC], out, "the audio join",
                 timeout=clock.left())
    return out, sum(seconds for _, seconds in pieces)


def _finish(piece: tuple[str, float], length: float, fade_in: float, fade_out: float, out: str, codec: Sequence[str],
            workdir: str, clock: _Clock) -> None:
    """``piece`` for ``length`` seconds — repeated when it is shorter, cut when it is longer — with its fades."""
    path, seconds = piece
    source = ["-i", path]
    if length > seconds + 0.001:
        seam = os.path.join(workdir, "seam.flac")
        ffmpeg.write(["-i", path, "-af", _edges(seconds, SMOOTH_S, SMOOTH_S), *_FLAC], seam, "the audio loop",
                     timeout=clock.left())
        listing = os.path.join(workdir, "loop.txt")
        with open(listing, "w", encoding="utf-8") as fh:
            fh.write("file 'seam.flac'\n" * math.ceil(length / seconds + 0.001))
        source = ["-f", "concat", "-i", listing]
    # An end cut mid-wave clicks too: the shortest fade stands where none was asked.
    edges = _edges(length, fade_in, fade_out or (SMOOTH_S if abs(length - seconds) > 0.001 else 0))
    ffmpeg.write([*source, "-af", f"atrim=end={length:.4f}{',' + edges if edges else ''}", *codec], out,
                 "the edited audio", timeout=clock.left())


def make(paths: Sequence[str], plan: Plan, workdir: str) -> tuple[str, float]:
    """The edit of the local files ``paths`` (one a part) as an MP3 in ``workdir``, and its length.
    :class:`AudioRefused` for a range outside its file or a result past :data:`MAX_SECONDS`; ``FfmpegFailed``."""
    clock = _Clock(DEADLINE_S)
    lengths = {path: seconds_of(path, clock.left()) for path in dict.fromkeys(paths)}
    ranges: list[tuple[float, Optional[float]]] = []
    for number, (path, part) in enumerate(zip(paths, plan.parts), start=1):
        start = part.start or 0.0
        end = None if part.end is None or part.end >= lengths[path] else part.end
        if (lengths[path] if end is None else end) - start < MIN_PART_S or (part.end or 0) > lengths[path] + END_SLACK_S:
            raise AudioRefused("audio_range_invalid", part=number, seconds=round(lengths[path], 1))
        ranges.append((start, end))
    total = sum((lengths[path] if end is None else end) - start for path, (start, end) in zip(paths, ranges))
    if (total if plan.length is None else min(plan.length, total)) > MAX_SECONDS + 1:
        raise AudioRefused("audio_too_long", seconds=round(total, 1), max_seconds=MAX_SECONDS)
    pieces = [os.path.join(workdir, f"piece-{n}.flac") for n in range(len(ranges))]
    for path in lengths:
        mine = [n for n, p in enumerate(paths) if p == path]
        _cut(path, [ranges[n] for n in mine], [pieces[n] for n in mine], clock)
    joined = _join([(piece, seconds_of(piece, clock.left())) for piece in pieces], workdir, "joined", clock)
    out = os.path.join(workdir, "edited.mp3")
    length = plan.length if plan.length is not None else joined[1]
    _finish(joined, length, plan.fade_in, plan.fade_out, out, _MP3, workdir, clock)
    return out, round(length, 3)


def bed(path: str, *, start: float, end: Optional[float], length: float, loop: bool, fade_out: float, workdir: str,
        timeout: float) -> str:
    """A video's sound track ready to lay: ``path`` from ``start`` to ``end``, at most ``length`` seconds — repeated to
    fill them with ``loop`` — faded at the end of what sounds. A file in ``workdir``; ``FfmpegFailed``."""
    clock = _Clock(timeout)
    piece = os.path.join(workdir, "bed-piece.flac")
    stop = start + length if end is None else min(end, start + length)
    _cut(path, [(start, stop)], [piece], clock)
    seconds = seconds_of(piece, clock.left())
    out = os.path.join(workdir, "bed.flac")
    _finish((piece, seconds), length if loop and seconds >= MIN_PART_S else min(length, seconds), 0.0, fade_out, out,
            _FLAC, workdir, clock)
    return out


# --------------------------------------------------------------------------- the library file


@contextmanager
def _slot() -> Iterator[None]:
    """One of this container's :data:`SLOTS`; ``audio_edit_busy`` when none frees up. File locks: the system frees
    them with a worker that dies."""
    until = time.monotonic() + SLOT_WAIT_S
    while True:
        for number in range(SLOTS):
            fd = os.open(os.path.join(tempfile.gettempdir(), f"postory-audio-edit-{number}.lock"),
                         os.O_RDWR | os.O_CREAT, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                os.close(fd)
                continue
            try:
                yield
            finally:
                os.close(fd)
            return
        if time.monotonic() >= until:
            raise AudioRefused("audio_edit_busy", retry_after=10)
        time.sleep(0.2)


def _download(sources: Sequence[references.Source], workdir: str) -> list[str]:
    from app.services import r2_storage

    fetched: dict[str, str] = {}
    total = 0
    for source in sources:
        if source.r2_key in fetched:
            continue
        path = os.path.join(workdir, f"audio-{len(fetched)}.{extension_for(source.mime_type)}")
        try:
            with open(path, "wb") as fh:
                r2_storage.download_fileobj(source.r2_key, fh)
        except Exception as exc:  # noqa: BLE001 - storage down or the object gone
            raise AudioRefused("storage_unavailable") from exc
        total += os.path.getsize(path)
        if total > MAX_TOTAL_BYTES:
            raise AudioRefused("audio_too_large", max_mb=MAX_TOTAL_BYTES // (1024 * 1024))
        fetched[source.r2_key] = path
    return [fetched[source.r2_key] for source in sources]


def file_name(name: str) -> str:
    """``"<audio> edited.mp3"``, once however many times it is edited."""
    stem = name.rsplit(".", 1)[0].strip() or "Audio"
    return f"{stem if stem.endswith(' edited') else stem[:200] + ' edited'}.mp3"


#: ``to_library``'s folder when none is named: the first audio's own.
SAME_FOLDER = object()


def to_library(db: Session, user, items: Sequence, *, length=None, fade_in=None, fade_out=None, source: str = "api",
               folder_id=SAME_FOLDER) -> Edited:
    """The edit as a new file of the user's media library, beside its first audio unless ``folder_id`` (None: where
    new files land). ``source``: ``ai`` whatever is given when a part is AI-made. The library's own rules judge it
    (``save_file``). :class:`AudioRefused`."""
    from app.models.media_asset import MediaAsset
    from app.services import media_library_uploads
    from app.services.videos.generate import VideoFailure

    plan = plan_of(items, length=length, fade_in=fade_in, fade_out=fade_out)
    refs = [part.ref for part in plan.parts]
    try:
        sources = references.sources(db, user.id, refs, media="audio")
    except VideoFailure:
        raise AudioRefused("reference_unavailable") from None
    if plan.untouched and extension_for(sources[0].mime_type) == "mp3":
        raise AudioRefused("audio_edit_nothing")
    if folder_id is SAME_FOLDER:
        folder_id = db.query(MediaAsset.folder_id).filter(
            MediaAsset.id == refs[0].id, MediaAsset.user_id == user.id).scalar()
    db.rollback()  # nothing open across storage and the work
    workdir = tempfile.mkdtemp(prefix="edit-audio-")
    try:
        with _slot():
            paths = _download(sources, workdir)
            try:
                path, seconds = make(paths, plan, workdir)
            except ffmpeg.FfmpegFailed as failed:
                raise AudioRefused("audio_edit_timeout" if failed.code == "timeout" else "audio_unreadable") from failed
        with open(path, "rb") as fh:
            body = fh.read()
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    asset, duplicate = media_library_uploads.save_file(
        db, user, body, file_name=file_name(sources[0].name), mime_type=MIME,
        source="ai" if any(s.origin == "ai" for s in sources) else source, folder_id=folder_id)
    return Edited(asset, duplicate, seconds)


__all__ = ["AudioRefused", "Edited", "MAX_PARTS", "MAX_SECONDS", "MESSAGES", "Part", "Plan", "SAME_FOLDER", "bed",
           "file_name", "make", "plan_of", "seconds_of", "to_library"]
