"""A video longer than one upscaler job takes: split, its parts made 1080p, joined back — the cuts, the
files, the jobs' states and what every surface is told first."""
from __future__ import annotations

import os
import shutil
import subprocess
from decimal import Decimal

import pytest

from app.services.videos import fal, generate, upscale, upscale_parts
from app.services.videos.edit import key_frames, probe, seconds_of
from app.services.videos.models import UPSCALE_JOIN_SECONDS, UPSCALE_MAX_PARTS, UPSCALERS, expected_seconds
from app.services.videos.references import Source, VideoRef
from app.services.videos.upscale_parts import plan

pytestmark = pytest.mark.unit
needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="ffmpeg is not in this image")
STANDARD = UPSCALERS["bytedance_standard"]


def _clip(path, *, seconds, gop, size="160x284", sound=True):
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc=size={size}:rate=24:duration={seconds}",
                    *(["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}", "-c:a", "aac"] if sound else []),
                    "-c:v", "libx264", "-g", str(gop), "-keyint_min", str(gop), "-sc_threshold", "0", "-pix_fmt", "yuv420p",
                    "-y", str(path)], check=True)
    return str(path)


def _frames(path) -> int:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries",
                          "stream=nb_read_frames", "-of", "csv=p=0", path], capture_output=True, text=True, check=True)
    return int(out.stdout.strip().strip(","))


def test_how_many_parts_a_video_takes():
    assert [STANDARD.parts(s) for s in (3, 30, 30.04, 30.2, 32.042, 60, 61)] == [1, 1, 1, 2, 2, 2, 3]
    assert STANDARD.max_seconds == STANDARD.part_seconds * UPSCALE_MAX_PARTS


def test_the_time_is_one_part_s_and_the_join():
    base, per_second = STANDARD.expected
    assert expected_seconds(STANDARD.id, 32, "1080p") == round(base + per_second * 16 + UPSCALE_JOIN_SECONDS)
    assert expected_seconds(STANDARD.id, 30, "1080p") == round(base + per_second * 30)


def test_cuts_fall_on_key_frames_that_leave_no_part_too_long():
    every_10 = [0.0, 10.417, 20.833, 31.25]  # the 32 s HappyWan clip of 12-14
    assert plan(every_10, 32.042, 2, 30) == [20.833]
    assert plan([0.0, 5.0, 16.0, 25.0], 32.0, 2, 30) == [16.0]
    assert plan([0.0], 32.0, 2, 30) is None
    assert plan(every_10, 32.042, 2, 20) is None  # Flux: no key frame leaves both within 20 s, so it is keyed anew
    cuts = plan([float(s) for s in range(0, 175)], 175.0, 6, 30)
    edges = [0.0, *cuts, 175.0]
    assert len(cuts) == 5 and all(1 <= b - a <= 30.05 for a, b in zip(edges, edges[1:]))


@needs_ffmpeg
@pytest.mark.parametrize("gop", [24, 1000])
def test_split_and_join_lose_no_frame_and_keep_the_sound(tmp_path, gop):
    clip = _clip(tmp_path / "video.mp4", seconds=9, gop=gop)
    pieces = upscale_parts.split(clip, 9.0, 3, 3.5, str(tmp_path))
    assert len(pieces) == 3 and all(seconds_of(p) <= 3.6 and probe(p).audio is None for p in pieces)
    assert sum(_frames(p) for p in pieces) == _frames(clip)
    out = str(tmp_path / "joined.mp4")
    assert upscale_parts.join(pieces, clip, out, str(tmp_path)) == os.path.getsize(out)
    assert _frames(out) == _frames(clip) and abs(seconds_of(out, picture=True) - 9) < 0.1
    assert probe(out).audio == probe(clip).audio and len(key_frames(out)) >= 3


@needs_ffmpeg
def test_a_silent_video_joins_and_unlike_parts_do_not(tmp_path):
    silent = _clip(tmp_path / "video.mp4", seconds=4, gop=24, sound=False)
    pieces = upscale_parts.split(silent, 4.0, 2, 3, str(tmp_path))
    out = str(tmp_path / "joined.mp4")
    upscale_parts.join(pieces, silent, out, str(tmp_path))
    assert probe(out).audio is None
    other = _clip(tmp_path / "other.mp4", seconds=2, gop=24, size="200x284", sound=False)
    with pytest.raises(generate.VideoFailure) as caught:
        upscale_parts.join([pieces[0], other], silent, out, str(tmp_path))
    assert caught.value.code == "provider_failed"


def _job(status, cost=None, url=None, code=None):
    return generate.JobStatus(status=status, error=None, cost=cost, content_url=url, code=code)


def test_the_parts_are_one_job(monkeypatch):
    now = {}
    monkeypatch.setattr(fal, "status", lambda endpoint, part, rate: now[part])
    now.update(a=_job(generate.COMPLETED, Decimal("0.1"), "https://x.fal.media/a"), b=_job(generate.IN_PROGRESS))
    assert not upscale.job_status(STANDARD.id, "a,b").terminal
    now["b"] = _job(generate.COMPLETED, Decimal("0.2"), "https://x.fal.media/b")
    done = upscale.job_status(STANDARD.id, "a,b")
    assert done.status == generate.COMPLETED and done.cost == Decimal("0.3")
    assert done.parts == (("a", "https://x.fal.media/a"), ("b", "https://x.fal.media/b"))
    now["b"] = _job(generate.COMPLETED, None, "https://x.fal.media/b")  # a cost unread: the shown price is charged
    assert upscale.job_status(STANDARD.id, "a,b").cost is None
    now.update(a=_job(generate.IN_PROGRESS), b=_job(generate.FAILED, code="request_rejected"))
    assert upscale.job_status(STANDARD.id, "a,b").failure == "request_rejected"
    now["a"] = _job(generate.COMPLETED, Decimal("0.1"), "https://x.fal.media/a")
    assert upscale.job_status(STANDARD.id, "a").parts == ()  # one job: as before


def _options(monkeypatch, seconds):
    ref = VideoRef("library", "0", seconds)
    monkeypatch.setattr(upscale, "clip_of", lambda db, user_id, item: (
        ref, Source("k", seconds, width=480, height=854, origin="ai")))
    monkeypatch.setattr(VideoRef, "as_json", lambda self: {"kind": self.kind, "id": self.id, "seconds": self.seconds})
    return {o["key"]: o for o in upscale.options(None, "user", {})["upscalers"]}


def test_a_long_video_is_priced_whole_and_says_its_parts(monkeypatch):
    offer = _options(monkeypatch, 32.042)
    standard = offer["bytedance_standard"]
    assert standard["refusal"] is None and standard["parts"] == 2
    assert standard["price_credits"] == upscale.price_credits(STANDARD, 480, 854, 32.042)
    assert offer["flux"]["parts"] == 2 and offer["flux"]["refusal"] is None
    note = upscale.split_note("ByteDance Standard", 32.042, 30, 2)
    assert "32 s" in note and "2 parts" in note and upscale.split_note("x", 10, 30, 1) is None
    assert _options(monkeypatch, 10)["bytedance_standard"]["parts"] == 1
    too_long = _options(monkeypatch, 181)["bytedance_standard"]
    assert too_long["refusal"] == "upscale_too_long" and too_long["max_seconds"] == 180


def test_a_length_just_over_a_part_is_said_with_its_tenth():
    from app.services.videos.upscale import split_note

    assert "is 30.3 s long" in split_note("ByteDance Standard", 30.209, 30, 2)
    assert "is 32 s long" in split_note("ByteDance Standard", 32.04, 30, 2)
    assert split_note("ByteDance Standard", 12.0, 30, 1) is None


def test_a_clip_just_over_one_part_is_timed_as_two():
    from app.services.videos.models import UPSCALERS, expected_seconds
    from app.services.videos.upscale import _whole_seconds

    pick = UPSCALERS["bytedance_standard"]
    assert [_whole_seconds(pick, s) for s in (12.04, 30.0, 30.209, 32.04)] == [12, 30, 31, 32]
    assert expected_seconds(pick.id, 31, "1080p") < expected_seconds(pick.id, 30, "1080p")
