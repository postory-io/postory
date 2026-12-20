"""MP4 / QuickTime (ISO-BMFF) boxes: what a video's moov says, and fast-start.

Threads refused a ``.mov`` whose ``moov`` box came after its
``mdat`` (FAILED_PROCESSING_VIDEO) and a 393 s video (INVALID_DURATION); X and
Bluesky took both. Two jobs, both pure Python so the image needs no ffmpeg:

* :func:`read_video_facts` — the duration, displayed width/height and average
  frame rate a platform checks, from the ``moov`` box alone (a few KB to a few
  MB even for a long video), so a caller can fetch just that box by range.
* :func:`faststart` — qt-faststart's box reorder without re-encoding: move
  ``moov`` in front of the first ``mdat`` and shift every chunk offset
  (``stco``/``co64``) that pointed into the moved span by the moov's size. The
  file keeps its size; ``mdat`` is streamed, only ``moov`` is held in memory.

Every malformed or unsupported input raises :class:`VideoContainerError`; the
callers (``services/media_video.py``) log it and keep the original file — but one
whose top level holds no whole moov (:class:`NoMovieError`) plays nowhere, and an
upload's confirm refuses it.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import BinaryIO, Callable, Iterator, Optional

#: The largest moov we read into memory. A 10-minute phone video's moov is
#: ~1-3 MB; anything near this is not a file we want to parse in an API worker.
MAX_MOOV_BYTES = 32 * 1024 * 1024

#: Top-level boxes walked before giving up (each one is a ranged read on R2).
MAX_TOP_LEVEL_BOXES = 64

_COPY_CHUNK = 1024 * 1024

#: Boxes that hold only child boxes on the path to tkhd / mdhd / hdlr / stts /
#: stco. ``udta`` and ``meta`` are not walked: nothing we read lives there.
_CONTAINERS = frozenset({b"moov", b"trak", b"mdia", b"minf", b"stbl"})


class VideoContainerError(ValueError):
    """The bytes are not an MP4/MOV we can read or reorder safely."""


class NoMovieError(VideoContainerError):
    """The file was walked and holds no whole moov: no MP4/MOV at all, or one cut short."""


@dataclass(frozen=True)
class Box:
    type: bytes
    offset: int
    size: int
    header: int  # 8, or 16 for a 64-bit size

    @property
    def end(self) -> int:
        return self.offset + self.size


@dataclass(frozen=True)
class VideoFacts:
    duration_seconds: Optional[float]
    width: Optional[int]
    height: Optional[int]
    frame_rate: Optional[float]


@dataclass(frozen=True)
class TopLevel:
    """Where the file's ``moov`` sits and whether it needs moving."""

    moov: Box
    first_mdat: Optional[Box]
    #: Where a fast-start moov goes: right before the first mdat.
    insert_at: int

    @property
    def needs_faststart(self) -> bool:
        return self.first_mdat is not None and self.moov.offset > self.first_mdat.offset


# --------------------------------------------------------------------------- #
# Box walking
# --------------------------------------------------------------------------- #
def _header(data: bytes, offset: int, limit: int) -> Box:
    if limit - offset < 8:
        raise VideoContainerError("truncated box header")
    size, kind = struct.unpack_from(">I4s", data, offset)
    header = 8
    if size == 1:
        if limit - offset < 16:
            raise VideoContainerError("truncated 64-bit box header")
        size = struct.unpack_from(">Q", data, offset + 8)[0]
        header = 16
    elif size == 0:
        size = limit - offset
    if size < header or offset + size > limit:
        raise VideoContainerError(f"box {kind!r} overruns its parent")
    return Box(kind, offset, size, header)


def iter_top_level(read: Callable[[int, int], bytes], total: int) -> Iterator[Box]:
    """Each top-level box, reading only its header (``read(offset, length)``)."""
    offset = 0
    for _ in range(MAX_TOP_LEVEL_BOXES):
        if offset >= total:
            return
        head = read(offset, min(16, total - offset))
        try:
            box = _header(head, 0, total - offset)
        except VideoContainerError as exc:
            raise NoMovieError(str(exc)) from exc
        yield Box(box.type, offset, box.size, box.header)
        offset += box.size
    raise VideoContainerError("too many top-level boxes")


def locate_moov(read: Callable[[int, int], bytes], total: int) -> TopLevel:
    """The moov and the first mdat, walking only as far as the moov."""
    first_mdat: Optional[Box] = None
    for box in iter_top_level(read, total):
        if box.type == b"mdat" and first_mdat is None:
            first_mdat = box
        if box.type == b"moov":
            insert_at = first_mdat.offset if first_mdat is not None else box.offset
            return TopLevel(box, first_mdat, insert_at)
    raise NoMovieError("no moov box")


def _children(data: bytes, start: int, end: int) -> Iterator[Box]:
    offset = start
    while offset < end:
        box = _header(data, offset, end)
        yield box
        offset = box.end


def _walk(data: bytes, start: int, end: int) -> Iterator[Box]:
    """Every box under ``data[start:end]``, descending into the containers."""
    for box in _children(data, start, end):
        yield box
        if box.type in _CONTAINERS:
            yield from _walk(data, box.offset + box.header, box.end)


def _payload(data: bytes, box: Box) -> bytes:
    return data[box.offset + box.header:box.end]


# --------------------------------------------------------------------------- #
# Facts
# --------------------------------------------------------------------------- #
def _times(payload: bytes) -> tuple[int, int]:
    """(timescale, duration) of an mvhd or mdhd payload."""
    version = payload[0]
    if version == 1:
        timescale, duration = struct.unpack_from(">IQ", payload, 20)
    else:
        timescale, duration = struct.unpack_from(">II", payload, 12)
    return timescale, duration


def _tkhd_size(payload: bytes) -> tuple[float, float, bool]:
    """(width, height, rotated) of a tkhd payload; rotated = a 90/270 matrix."""
    matrix_at = 52 if payload[0] == 1 else 40
    a, b, _u, c, d = struct.unpack_from(">iiiii", payload, matrix_at)
    width, height = struct.unpack_from(">II", payload, matrix_at + 36)
    rotated = a == 0 and d == 0 and b != 0 and c != 0
    return width / 65536, height / 65536, rotated


def _stts_rate(payload: bytes, timescale: int) -> Optional[float]:
    (count,) = struct.unpack_from(">I", payload, 4)
    if len(payload) < 8 + 8 * count:
        raise VideoContainerError("truncated stts")
    samples = 0
    ticks = 0
    for index in range(count):
        sample_count, delta = struct.unpack_from(">II", payload, 8 + 8 * index)
        samples += sample_count
        ticks += sample_count * delta
    if not samples or not ticks or not timescale:
        return None
    return samples * timescale / ticks


def read_video_facts(moov: bytes) -> VideoFacts:
    """Duration, displayed size and average frame rate from a whole moov box.

    The size and rate are the first video track's (handler ``vide``). A field
    the file does not state (a fragmented MP4 has a zero mvhd duration) is None.
    """
    try:
        top = _header(moov, 0, len(moov))
        if top.type != b"moov":
            raise VideoContainerError("not a moov box")
        duration: Optional[float] = None
        for box in _children(moov, top.header, top.end):
            if box.type == b"cmov":
                raise VideoContainerError("compressed moov")
            if box.type == b"mvhd":
                timescale, ticks = _times(_payload(moov, box))
                if timescale and ticks and ticks not in (0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF):
                    duration = ticks / timescale
        for trak in _children(moov, top.header, top.end):
            if trak.type != b"trak":
                continue
            facts = _video_track(moov, trak)
            if facts is not None:
                width, height, rate = facts
                return VideoFacts(duration, width, height, rate)
        return VideoFacts(duration, None, None, None)
    except (struct.error, IndexError) as exc:
        raise VideoContainerError(f"malformed moov: {exc}") from exc


def _video_track(moov: bytes, trak: Box) -> Optional[tuple[Optional[int], Optional[int], Optional[float]]]:
    boxes = {}
    for box in _walk(moov, trak.offset + trak.header, trak.end):
        boxes.setdefault(box.type, box)
    hdlr = boxes.get(b"hdlr")
    if hdlr is None or _payload(moov, hdlr)[8:12] != b"vide":
        return None
    width = height = None
    if b"tkhd" in boxes:
        w, h, rotated = _tkhd_size(_payload(moov, boxes[b"tkhd"]))
        if rotated:
            w, h = h, w
        width = round(w) or None
        height = round(h) or None
    rate = None
    if b"mdhd" in boxes and b"stts" in boxes:
        timescale, _ = _times(_payload(moov, boxes[b"mdhd"]))
        rate = _stts_rate(_payload(moov, boxes[b"stts"]), timescale)
    return width, height, rate


# --------------------------------------------------------------------------- #
# Fast-start
# --------------------------------------------------------------------------- #
def _shift_chunk_offsets(moov: bytearray, start: int, end: int, shift: int) -> None:
    """Add ``shift`` to every stco/co64 entry pointing into ``[start, end)``."""
    top = _header(moov, 0, len(moov))
    for box in _walk(moov, top.header, top.end):
        if box.type == b"cmov":
            raise VideoContainerError("compressed moov")
        if box.type not in (b"stco", b"co64"):
            continue
        base = box.offset + box.header
        (count,) = struct.unpack_from(">I", moov, base + 4)
        width, fmt, ceiling = (4, ">I", 0xFFFFFFFF) if box.type == b"stco" else (8, ">Q", 2**64 - 1)
        if base + 8 + width * count > box.end:
            raise VideoContainerError(f"truncated {box.type!r}")
        for index in range(count):
            at = base + 8 + width * index
            (value,) = struct.unpack_from(fmt, moov, at)
            if start <= value < end:
                value += shift
                if value > ceiling:
                    raise VideoContainerError("chunk offset overflows stco")
                struct.pack_into(fmt, moov, at, value)


def _copy(src: BinaryIO, dst: BinaryIO, start: int, end: int) -> None:
    src.seek(start)
    left = end - start
    while left > 0:
        chunk = src.read(min(_COPY_CHUNK, left))
        if not chunk:
            raise VideoContainerError("source ended early")
        dst.write(chunk)
        left -= len(chunk)


def faststart(src: BinaryIO, dst: BinaryIO, total: int) -> bool:
    """Write ``src`` to ``dst`` with its moov before the first mdat.

    Returns False — and writes nothing — when the file is already fast-start
    (or has no mdat). Both streams must be seekable binary files; ``total`` is
    ``src``'s size. The output is exactly ``total`` bytes.
    """

    def read(offset: int, length: int) -> bytes:
        src.seek(offset)
        return src.read(length)

    layout = locate_moov(read, total)
    if not layout.needs_faststart:
        return False
    moov_box = layout.moov
    if moov_box.size > MAX_MOOV_BYTES:
        raise VideoContainerError("moov too large to move")
    moov = bytearray(read(moov_box.offset, moov_box.size))
    if len(moov) != moov_box.size:
        raise VideoContainerError("source ended early")
    try:
        _shift_chunk_offsets(moov, layout.insert_at, moov_box.offset, moov_box.size)
    except (struct.error, IndexError) as exc:
        raise VideoContainerError(f"malformed moov: {exc}") from exc

    _copy(src, dst, 0, layout.insert_at)
    dst.write(moov)
    _copy(src, dst, layout.insert_at, moov_box.offset)
    _copy(src, dst, moov_box.end, total)
    return True


# --------------------------------------------------------------------------- #
# Sound off
# --------------------------------------------------------------------------- #
def _handler(moov: bytes, trak: Box) -> Optional[bytes]:
    for box in _walk(moov, trak.offset + trak.header, trak.end):
        if box.type == b"hdlr":
            return _payload(moov, box)[8:12]
    return None


def drop_audio(src: BinaryIO, dst: BinaryIO, total: int) -> bool:
    """Write ``src`` to ``dst`` with its sound tracks (handler ``soun``) removed, without re-encoding.

    For a model that always makes sound (Grok Imagine has no sound-off switch): each sound ``trak`` leaves
    the moov, so no player plays it; its samples stay unreferenced in mdat. A moov in front of the mdat shrinks, so
    every chunk offset past it moves back by what was removed. Returns False — and writes nothing — when the file has
    no sound track. Both streams must be seekable binary files; ``total`` is ``src``'s size.
    """

    def read(offset: int, length: int) -> bytes:
        src.seek(offset)
        return src.read(length)

    layout = locate_moov(read, total)
    moov_box = layout.moov
    if moov_box.size > MAX_MOOV_BYTES:
        raise VideoContainerError("moov too large to rewrite")
    moov = read(moov_box.offset, moov_box.size)
    if len(moov) != moov_box.size:
        raise VideoContainerError("source ended early")
    try:
        top = _header(moov, 0, len(moov))
        kept: list[bytes] = []
        removed = 0
        for box in _children(moov, top.header, top.end):
            if box.type == b"cmov":
                raise VideoContainerError("compressed moov")
            if box.type == b"trak" and _handler(moov, box) == b"soun":
                removed += box.size
                continue
            kept.append(moov[box.offset:box.end])
        if not removed:
            return False
        size = top.size - removed
        head = struct.pack(">I4sQ", 1, b"moov", size) if top.header == 16 else struct.pack(">I4s", size, b"moov")
        out = bytearray(head + b"".join(kept))
        if not any(_handler(out, t) == b"vide" for t in _children(out, top.header, len(out)) if t.type == b"trak"):
            raise VideoContainerError("no video track left")
        # Everything after the moov moves back by what was removed: chunk offsets pointing past it follow.
        _shift_chunk_offsets(out, moov_box.end, 2**64, -removed)
    except (struct.error, IndexError) as exc:
        raise VideoContainerError(f"malformed moov: {exc}") from exc

    _copy(src, dst, 0, moov_box.offset)
    dst.write(out)
    _copy(src, dst, moov_box.end, total)
    return True
