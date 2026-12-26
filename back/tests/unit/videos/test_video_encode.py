"""A picture written anew fits the worker's memory: ``videos.encode`` — its threads, its one turn at a
time — and the edit whose parts it writes one after another."""

from __future__ import annotations

import multiprocessing
import os
import shutil
import subprocess
import time
import uuid

import pytest

from app.edition import source_files
from app.services import ffmpeg
from app.services.videos import edit, encode, references
from app.services.videos.generate import VideoFailure

pytestmark = pytest.mark.unit
needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="ffmpeg is not in this image")


def _hold(path, ready):
    encode._LOCK = path
    with encode.one_at_a_time():
        ready.set()
        time.sleep(60)


def test_one_picture_is_written_at_a_time(tmp_path, monkeypatch):
    monkeypatch.setattr(encode, "_LOCK", str(tmp_path / "lock"))
    ctx = multiprocessing.get_context("fork")
    ready = ctx.Event()
    other = ctx.Process(target=_hold, args=(encode._LOCK, ready), daemon=True)
    other.start()
    try:
        assert ready.wait(10)
        with pytest.raises(VideoFailure) as exc:
            with encode.one_at_a_time(wait_s=0.3):
                pytest.fail("two at once")
        assert exc.value.code == "timeout"
        other.kill()  # a worker that dies leaves the turn free
        other.join(10)
        with encode.one_at_a_time(wait_s=5):
            pass
    finally:
        other.kill()


def test_every_encoder_is_the_bounded_one():
    assert [p.name for p in source_files() if "libx264" in p.read_text(encoding="utf-8")] == ["encode.py"]


def test_the_submit_s_limit_holds_the_wait_and_the_writing():
    from app.tasks.videos import SUBMIT_SOFT_TIME_LIMIT_S

    assert SUBMIT_SOFT_TIME_LIMIT_S >= encode.WAIT_S + 300 + 60  # ``change.prepare``'s 300 s, the longest


def test_no_read_closes_a_submit_its_worker_is_still_at():
    from app.services.videos import recovery
    from app.tasks.videos import SUBMIT_TIME_LIMIT_S

    assert recovery.SUBMIT_DEADLINE.total_seconds() > SUBMIT_TIME_LIMIT_S


def _clip(path, size, *, seconds=4, rate=24, tone=440):
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc=size={size}:rate={rate}:duration={seconds}",
                    "-f", "lavfi", "-i", f"sine=frequency={tone}:duration={seconds}:sample_rate=48000", "-c:a", "aac",
                    "-c:v", "libx264", "-preset", "ultrafast", "-g", "1000", "-pix_fmt", "yuv420p", "-y", str(path)], check=True)
    return str(path)


def _part(start, end, seconds=4.0):
    return edit.Part(references.VideoRef("library", uuid.uuid4(), seconds), start, end)


def test_a_frame_past_4k_is_copied_never_written(monkeypatch):
    monkeypatch.setattr(edit, "key_frames", lambda path: [0.0])
    facts = lambda w, h: [edit.Streams(("h264", w, h, "yuv420p", 0), None, w, h)]  # noqa: E731
    assert edit.needs_writing(["a"], [_part(2, 4)], facts(3840, 2160)) is True
    assert edit.needs_writing(["a"], [_part(2, 4)], facts(7680, 4320)) is False


@needs_ffmpeg
def test_parts_written_one_by_one_keep_their_exact_seconds(tmp_path):
    """Ten parts of two frame rates: each starts where its seconds say, so the lips stay with the sound."""
    a, b = _clip(tmp_path / "a.mp4", "160x90"), _clip(tmp_path / "b.mp4", "160x90", rate=30, tone=880)
    paths = [a, b] * 5
    parts = [_part(1.01, 1.72) for _ in paths]
    out = str(tmp_path / "out.mp4")
    edit.write_anew(paths, parts, [edit.probe(p) for p in paths], out)
    assert abs(edit.seconds_of(out, picture=True) - 7.1) < 0.06 and abs(edit.seconds_of(out) - 7.1) < 0.06
    starts = edit.key_frames(out)
    assert len(starts) == 10 and all(abs(s - 0.71 * n) < 0.005 for n, s in enumerate(starts))
    decoded = subprocess.run(["ffmpeg", "-v", "error", "-i", out, "-f", "null", "-"], capture_output=True, text=True)
    assert decoded.returncode == 0 and "error" not in decoded.stderr.lower()
    times = [float(t) for t in subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "frame=pts_time", "-of", "csv=p=0", out],
        capture_output=True, text=True, check=True).stdout.replace(",", " ").split()]
    assert all(y > x for x, y in zip(times, times[1:]))


@needs_ffmpeg
def test_a_reference_is_brought_down_to_1080p_and_a_small_one_left(tmp_path):
    for size, want in (("3840x2160", (1920, 1080)), ("2160x3840", (1080, 1920)), ("720x1280", (720, 1280))):
        out = str(tmp_path / "out.mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc=size={size}:rate=5:duration=0.4", "-vf",
                        encode.within(1920), *encode.H264, "-y", out], check=True)
        made = edit.probe(out)
        assert (made.width, made.height) == want


def _made(path, *codec) -> int:
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x568:rate=24:duration=1",
                    "-f", "lavfi", "-i", "sine=duration=1", *codec, "-c:a", "aac", str(path)], check=True)
    return path.stat().st_size


def _picture_of(path) -> list[str]:
    return subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,pix_fmt,width,height",
                           "-of", "csv=p=0", str(path)], capture_output=True, text=True, check=True).stdout.split()


@needs_ffmpeg
def test_a_ten_bit_hevc_clip_is_stored_as_h264_with_its_sound(tmp_path):
    """Seedance 2.6 gives 1080p as 10-bit HEVC, which X refuses and some browsers cannot show."""
    path = tmp_path / "clip.mp4"
    size = _made(path, "-c:v", "libx265", "-pix_fmt", "yuv420p10le", "-tag:v", "hvc1", "-x265-params", "log-level=error")
    made = encode.playable(str(path), size)
    assert _picture_of(path) == ["h264,320,568,yuv420p", "aac"]
    assert made == path.stat().st_size and os.listdir(tmp_path) == ["clip.mp4"]


@needs_ffmpeg
def test_an_ordinary_clip_and_one_that_cannot_be_written_stay_byte_for_byte(tmp_path, monkeypatch):
    path = tmp_path / "clip.mp4"
    size = _made(path, "-c:v", "libx264", "-pix_fmt", "yuv420p")
    before = path.read_bytes()
    assert encode.playable(str(path), size) == size and path.read_bytes() == before

    size = _made(path, "-c:v", "libx264", "-pix_fmt", "yuv420p10le")
    before = path.read_bytes()

    def refuse(*args, **kwargs):
        raise ffmpeg.FfmpegFailed("refused")

    monkeypatch.setattr(ffmpeg, "write", refuse)
    assert encode.playable(str(path), size) == size and path.read_bytes() == before
