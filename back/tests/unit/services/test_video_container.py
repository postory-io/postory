"""A video's moov facts, the fast-start reorder, the Threads pre-flight.

The fixtures are built box by box (no ffmpeg in the image): an ``ftyp``, an
``mdat`` holding two recognisable chunks, and a ``moov`` whose ``stco`` points
at them. Box order and the chunk offsets are what Threads reads, so that is
what these tests assert.
"""

import io
import struct
from types import SimpleNamespace

import pytest

from app.services.publish_media_preflight import collect_threads_media_issues
from app.services.video_container import (
    NoMovieError,
    VideoContainerError,
    drop_audio,
    faststart,
    locate_moov,
    read_video_facts,
)

pytestmark = pytest.mark.unit

CHUNK_A = b"AAAA-first-chunk"
CHUNK_B = b"BBBB-second-chunk"


def box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


def full(kind: bytes, payload: bytes, version: int = 0) -> bytes:
    return box(kind, bytes([version, 0, 0, 0]) + payload)


def mvhd(timescale: int, duration: int) -> bytes:
    return full(b"mvhd", struct.pack(">IIII", 0, 0, timescale, duration) + bytes(80))


def tkhd(width: int, height: int, *, rotated: bool = False) -> bytes:
    one, zero, minus = 0x10000, 0, -0x10000
    a, b, c, d = (zero, one, minus, zero) if rotated else (one, zero, zero, one)
    matrix = struct.pack(">iiiiiiiii", a, b, 0, c, d, 0, 0, 0, 0x40000000)
    head = struct.pack(">IIIII", 0, 0, 1, 0, 0) + bytes(8) + bytes(8)
    return full(b"tkhd", head + matrix + struct.pack(">II", width << 16, height << 16))


def mdhd(timescale: int, duration: int) -> bytes:
    return full(b"mdhd", struct.pack(">IIII", 0, 0, timescale, duration) + bytes(4))


def hdlr(kind: bytes) -> bytes:
    return full(b"hdlr", bytes(4) + kind + bytes(12) + b"\0")


def stts(samples: int, delta: int) -> bytes:
    return full(b"stts", struct.pack(">III", 1, samples, delta))


def stco(offsets: list[int], *, co64: bool = False) -> bytes:
    fmt = ">Q" if co64 else ">I"
    body = struct.pack(">I", len(offsets)) + b"".join(struct.pack(fmt, o) for o in offsets)
    return full(b"co64" if co64 else b"stco", body)


def moov(offsets: list[int], *, seconds: float = 10, width: int = 1280, height: int = 720,
         fps: float = 30, rotated: bool = False, co64: bool = False) -> bytes:
    timescale = 600
    frames = int(seconds * fps)
    stbl = box(b"stbl", stts(frames, int(timescale / fps)) + stco(offsets, co64=co64))
    video = box(b"trak", tkhd(width, height, rotated=rotated) + box(
        b"mdia", mdhd(timescale, frames * int(timescale / fps)) + hdlr(b"vide")
        + box(b"minf", stbl)))
    audio = box(b"trak", tkhd(0, 0) + box(
        b"mdia", mdhd(44100, int(seconds * 44100)) + hdlr(b"soun")
        + box(b"minf", box(b"stbl", stts(10, 1024) + stco(offsets, co64=co64)))))
    return box(b"moov", mvhd(1000, int(seconds * 1000)) + audio + video)


FTYP = box(b"ftyp", b"qt  " + bytes(4) + b"qt  ")


def moov_at_end(**facts) -> bytes:
    """ftyp · wide · mdat(A, B) · moov — QuickTime's default layout."""
    wide = box(b"wide", b"")
    mdat_at = len(FTYP) + len(wide)
    offsets = [mdat_at + 8, mdat_at + 8 + len(CHUNK_A)]
    return FTYP + wide + box(b"mdat", CHUNK_A + CHUNK_B) + moov(offsets, **facts)


def already_faststart() -> bytes:
    size = len(moov([0, 0]))
    mdat_at = len(FTYP) + size
    offsets = [mdat_at + 8, mdat_at + 8 + len(CHUNK_A)]
    return FTYP + moov(offsets) + box(b"mdat", CHUNK_A + CHUNK_B)


def top_level(data: bytes) -> list[bytes]:
    kinds, offset = [], 0
    while offset < len(data):
        size, kind = struct.unpack_from(">I4s", data, offset)
        kinds.append(kind)
        offset += size
    return kinds


def chunk_offsets(data: bytes) -> list[int]:
    at = data.index(b"stco") + 4 + 4  # skip type, version/flags
    (count,) = struct.unpack_from(">I", data, at)
    return list(struct.unpack_from(f">{count}I", data, at + 4))


def run_faststart(data: bytes) -> tuple[bool, bytes]:
    out = io.BytesIO()
    changed = faststart(io.BytesIO(data), out, len(data))
    return changed, out.getvalue()


def test_a_moov_at_end_mov_comes_out_with_moov_before_mdat():
    original = moov_at_end()
    assert top_level(original) == [b"ftyp", b"wide", b"mdat", b"moov"]

    changed, result = run_faststart(original)

    assert changed
    assert top_level(result) == [b"ftyp", b"wide", b"moov", b"mdat"]
    assert len(result) == len(original)
    # Every chunk offset still lands on its own bytes after the move.
    a, b = chunk_offsets(result)
    assert result[a:a + len(CHUNK_A)] == CHUNK_A
    assert result[b:b + len(CHUNK_B)] == CHUNK_B
    # The facts survive the move.
    assert read_video_facts(result[result.index(b"moov") - 4:]) == read_video_facts(
        original[original.index(b"moov") - 4:]
    )


def test_co64_offsets_are_shifted_too():
    original = moov_at_end(co64=True)
    changed, result = run_faststart(original)
    assert changed
    at = result.index(b"co64") + 8
    first = struct.unpack_from(">Q", result, at + 4)[0]
    assert result[first:first + len(CHUNK_A)] == CHUNK_A


def test_an_already_faststart_mp4_is_left_as_is():
    original = already_faststart()
    assert top_level(original) == [b"ftyp", b"moov", b"mdat"]
    changed, result = run_faststart(original)
    assert not changed
    assert result == b""  # nothing written: the caller keeps the original object


@pytest.mark.parametrize("data", [
    b"just some plain text",  # 4 letters read as a huge box
    b"\x89PNG\r\n\x1a\n" + bytes(64),
    b"short",
    FTYP + box(b"mdat", b"frames"),  # a recording never finished: no moov written
    moov_at_end()[:-20],  # cut short inside its moov
], ids=["text", "png", "stub", "no-moov", "cut"])
def test_a_file_with_no_whole_moov_holds_no_movie(data):
    with pytest.raises(NoMovieError):
        locate_moov(lambda o, n: data[o:o + n], len(data))


def test_a_movie_is_found_past_an_unusual_first_box_and_before_junk():
    # QuickTime's old preview box first; bytes after the moov are never walked.
    for data in (box(b"pnot", bytes(12)) + moov_at_end(), moov_at_end() + b"trailing junk"):
        assert locate_moov(lambda o, n, data=data: data[o:o + n], len(data)).moov.type == b"moov"


def test_not_a_video_is_refused_not_rewritten():
    with pytest.raises(VideoContainerError):
        run_faststart(b"\x89PNG\r\n\x1a\n" + bytes(64))


def handlers(data: bytes) -> list[bytes]:
    out, at = [], 0
    while (at := data.find(b"hdlr", at + 1)) != -1:
        out.append(data[at + 12:at + 16])
    return out


def run_drop_audio(data: bytes) -> tuple[bool, bytes]:
    out = io.BytesIO()
    changed = drop_audio(io.BytesIO(data), out, len(data))
    return changed, out.getvalue()


@pytest.mark.parametrize("layout", [already_faststart, moov_at_end])
def test_sound_off_drops_the_sound_track_and_every_chunk_still_lands(layout):
    """A Grok clip asked without sound loses its sound track, re-muxed, never re-encoded; a moov in
    front of the mdat shrinks, so the chunk offsets past it move back (a real Grok clip: ffprobe shows h264 only)."""
    original = layout()
    assert handlers(original) == [b"soun", b"vide"]

    changed, result = run_drop_audio(original)

    assert changed
    assert handlers(result) == [b"vide"]
    assert top_level(result) == top_level(original)
    a, b = chunk_offsets(result)
    assert result[a:a + len(CHUNK_A)] == CHUNK_A
    assert result[b:b + len(CHUNK_B)] == CHUNK_B
    assert read_video_facts(result[result.index(b"moov") - 4:]) == read_video_facts(
        original[original.index(b"moov") - 4:])


def test_sound_off_on_a_silent_clip_writes_nothing():
    _, silent = run_drop_audio(already_faststart())
    changed, result = run_drop_audio(silent)
    assert not changed and result == b""


def test_facts_read_duration_width_and_frame_rate():
    data = moov_at_end(seconds=393, width=1920, height=1080, fps=30)
    layout = locate_moov(lambda o, n: data[o:o + n], len(data))
    assert layout.needs_faststart
    facts = read_video_facts(data[layout.moov.offset:layout.moov.end])
    assert facts.duration_seconds == pytest.approx(393)
    assert (facts.width, facts.height) == (1920, 1080)
    assert facts.frame_rate == pytest.approx(30)


def test_a_rotated_portrait_video_reports_its_displayed_width():
    data = moov(offsets=[0], width=1920, height=1080, rotated=True)
    facts = read_video_facts(data)
    assert (facts.width, facts.height) == (1080, 1920)


def _video(**facts):
    base = dict(media_type="video", mime_type="video/quicktime", file_size=1000,
                duration_seconds=None, width=None, height=None, frame_rate=None)
    return SimpleNamespace(**{**base, **facts})


def _codes(*items):
    return [issue.code for issue in collect_threads_media_issues(list(items))]


def test_threads_preflight_flags_a_six_minute_video():
    assert _codes(_video(duration_seconds=360)) == ["video_too_long"]
    assert collect_threads_media_issues([_video(duration_seconds=393)])[0].message == (
        "Threads doesn't accept videos longer than 5 minutes"
    )


def test_threads_preflight_passes_any_width_and_frame_rate():
    """Threads fits them itself: a 2784 px video was refused here for nothing."""
    assert _codes(_video(width=2784), _video(width=7680), _video(frame_rate=240), _video(frame_rate=10)) == []


def test_threads_preflight_passes_a_video_inside_the_specs_or_without_facts():
    assert _codes(_video(duration_seconds=299.9, width=1920, frame_rate=59.94)) == []
    assert _codes(_video(frame_rate=23.976)) == []
    assert _codes(_video()) == []  # facts unknown: never blocks
    # An item without the attributes at all (the MCP URL attach's candidate).
    assert _codes(SimpleNamespace(media_type="video", mime_type="video/mp4", file_size=10)) == []
