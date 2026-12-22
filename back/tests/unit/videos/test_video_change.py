"""Change something inside a video (``videos.change``): the changers' prices, the refusals, the words
each model gets, the bodies, the scale-up Kling needs and the rows known by their model id."""
from __future__ import annotations

import subprocess

import pytest

from app.services.videos import change
from app.services.videos.models import CHANGERS, changer_of, expected_seconds, model_label

pytestmark = pytest.mark.unit

FLUX, KLING = CHANGERS["flux"], CHANGERS["kling"]


def test_words_alone_go_to_flux_and_photos_to_kling():
    assert change.get_changer(None).key == "flux"
    assert change.get_changer(None, photos=1).key == "kling"
    with pytest.raises(Exception) as caught:
        change.get_changer("magic")
    assert caught.value.detail["code"] == "changer_unknown"


@pytest.mark.parametrize(("changer", "seconds", "photos", "code"), [
    (FLUX, 4, 1, "change_photos_not_supported"),
    (KLING, 4, 5, "too_many_reference_photos"),
    (FLUX, 15.6, 0, "change_too_long"),
    (KLING, 20.6, 1, "change_too_long"),
    (KLING, 2, 1, "change_too_short"),
])
def test_refusals(changer, seconds, photos, code):
    with pytest.raises(Exception) as caught:
        change._check(changer, seconds, photos)
    assert caught.value.detail["code"] == code


def test_a_stored_length_a_hair_past_the_limit_passes():
    change._check(FLUX, 15.02, 0)
    change._check(KLING, 2.98, 0)


def test_a_clip_a_little_past_the_longest_is_taken_cut_and_priced_at_the_longest():
    # A Seedance "20 s" clip reads 20.167 s.
    change._check(KLING, 20.167, 1)
    assert change.sent_seconds(KLING, 20.167) == 20 and change.sent_seconds(FLUX, 3.04) == 3.04
    assert change._over(KLING, 20.167) and not change._over(KLING, 20.03) and not change._over(KLING, None)


def test_the_words_each_model_gets():
    assert change.sent_words(FLUX, "make the flowers sunflowers", 0) == "make the flowers sunflowers"
    kling = change.sent_words(KLING, "swap the man for the woman in the photo", 2)
    assert kling.startswith("Edit @Video1: swap the man for the woman in the photo")
    assert "@Image1, @Image2" in kling and "@Image3" not in kling


def test_request_bodies():
    assert change.request_body(FLUX, "sunflowers", "https://x/c.mp4", [], 3) == {
        "model": "black-forest-labs/flux-video-edit", "prompt": "sunflowers",
        "input_references": [{"type": "video_url", "video_url": {"url": "https://x/c.mp4"}}]}
    assert change.request_body(KLING, "Edit @Video1", "https://f/c.mp4", ["https://f/p.jpg"], 12) == {
        "prompt": "Edit @Video1", "video_url": "https://f/c.mp4", "keep_audio": True, "resolution": "720p",
        "duration": 12, "image_urls": ["https://f/p.jpg"]}
    # Kling's duration is held to 3-20 s.
    assert change.request_body(KLING, "p", "u", [], 2)["duration"] == 3


def test_rows_are_known_by_model_id():
    assert changer_of("kling/v4/flash/video-to-video") is KLING and changer_of("bytedance/seedance-2.6") is None
    assert model_label("black-forest-labs/flux-video-edit") == "FLUX Video Edit"
    assert change.on_fal(KLING.id) and not change.on_fal(FLUX.id)
    assert expected_seconds(FLUX.id, 10, None) == 80


def _clip(tmp_path, w, h, d=1) -> str:
    path = str(tmp_path / f"c{w}x{h}-{d}.mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=c=red:s={w}x{h}:d={d}:r=24",
                    "-f", "lavfi", "-i", f"sine=d={d}", "-shortest", "-c:v", "libx264", "-c:a", "aac", path],
                   check=True)
    return path


def _seconds(path) -> float:
    return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                                capture_output=True, check=True).stdout.decode().strip())


def _size(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                          "-of", "csv=p=0", path], capture_output=True, check=True).stdout.decode().strip()
    return tuple(int(v) for v in out.split(","))


def test_kling_gets_a_small_clip_scaled_up_and_its_sound_kept(tmp_path):
    small = _clip(tmp_path, 480, 854)
    ready = change.prepare(small, KLING)
    assert ready != small and _size(ready) == (720, 1282)  # 854 × 1.5, even
    streams = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0",
                              ready], capture_output=True, check=True).stdout.decode().split()
    assert "audio" in streams
    # Square pixels: Kling refuses any other; the even rounding alone would leave SAR 1281:1282.
    sar = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=sample_aspect_ratio", "-of", "csv=p=0", ready], capture_output=True,
                         check=True).stdout.decode().strip()
    assert sar == "1:1"
    assert _size(change.prepare(_clip(tmp_path, 854, 480), KLING)) == (1282, 720)
    # Big enough, or FLUX: as it is.
    big = _clip(tmp_path, 720, 1280)
    assert change.prepare(big, KLING) == big and change.prepare(small, FLUX) == small


def test_a_kling_result_with_no_length_costs_the_rate_times_the_seconds_sent(monkeypatch):
    from decimal import Decimal

    from app.services.videos import fal
    from app.services.videos.generate import JobStatus

    monkeypatch.setattr(fal, "status", lambda endpoint, job_id, rate: JobStatus(
        status=fal.COMPLETED, error=None, cost=None, content_url="https://v3.fal.media/x.mp4"))

    class _Db:
        def query(self, *_):
            return self

        def filter(self, *_):
            return self

        def scalar(self):
            return 2  # a 2 s row is sent (and billed) as Kling's shortest, 3 s

        def rollback(self):
            pass

    state = change.job_status(_Db(), KLING.id, "req-1")
    assert state.cost == Decimal("0.378000") and change.job_status(_Db(), FLUX.id, "req-1") is None


def test_a_clip_past_the_longest_is_cut_to_it(tmp_path):
    from dataclasses import replace

    short_flux = replace(FLUX, max_seconds=1)
    long = _clip(tmp_path, 480, 854, d=2)
    ready = change.prepare(long, short_flux, 2.0)
    assert ready != long and _seconds(ready) < 1.1 and _size(ready) == (480, 854)  # FLUX: cut, never scaled
    assert change.prepare(long, FLUX, 2.0) == long  # within FLUX's 15 s: as it is


def test_the_pill_s_changer_stands_where_the_words_name_none():
    from app.agents.graph.agent_v2.actions import VideoAction
    from app.agents.graph.agent_v2.video_change_adapters import asked_changer
    from app.agents.shared.constants import TURN_VIDEO_DEFAULTS_KEY

    auto = VideoAction(kind="video", quote="make the flowers sunflowers", from_video=1, change="auto",
                       prompt="make the flowers sunflowers")
    named = VideoAction(kind="video", quote="with flux", from_video=1, change="flux", prompt="red boat")
    picked = {TURN_VIDEO_DEFAULTS_KEY: {"model": None, "changer": "kling"}}
    assert asked_changer(picked, auto) == "kling"
    assert asked_changer(picked, named) == "flux"
    assert asked_changer({TURN_VIDEO_DEFAULTS_KEY: None}, auto) is None


def test_a_changer_picked_on_the_pill_is_told_to_the_agent_as_no_video_model():
    from app.agents.graph.agent_v2.named_settings import _video_pill
    from app.agents.shared.constants import TURN_VIDEO_DEFAULTS_KEY

    said = _video_pill({TURN_VIDEO_DEFAULTS_KEY: {"model": None, "changer": "kling"}})
    assert "Kling 4 Flash Edit" in said and "change" in said
    assert "no model picked" in _video_pill({TURN_VIDEO_DEFAULTS_KEY: {"model": None}})



def test_the_pill_s_changer_or_upscaler_is_no_video_model():
    from app.services.sessions.chat import video_pill_state

    assert video_pill_state({"model": "kling/v4/flash/video-to-video"}) == {"model": None, "changer": "kling"}
    assert video_pill_state({"model": "x-ai/grok-imagine-video-1.5-lite", "sound": False}) == {
        "model": "x-ai/grok-imagine-video-1.5-lite", "sound": False}
    assert video_pill_state(None) is None
