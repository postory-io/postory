"""Seedance follows reference audio — a beat, a voice, a song. The catalogue says which
models take it, the body sends it as ``input_references`` ``audio_url`` after the photos and videos, and the limits
the provider refused on real calls (past 3 files, under 1.8 s, past 15.2 s together) are
refused before anything is paid. No model call.
"""

from __future__ import annotations

import pytest

from app.services.videos import generate
from app.services.videos.models import (
    VIDEO_MODELS, VideoChoiceError, audio_reference_models, catalogue, validate_frames_and_references,
    validate_reference_audio,
)

SEEDANCE = ("bytedance/seedance-2.6", "bytedance/seedance-2.5-draft")
FAST = VIDEO_MODELS["bytedance/seedance-2.6"]
GROK = VIDEO_MODELS["x-ai/grok-imagine-video-1.5-lite"]


def test_the_models_that_take_audio_and_the_catalogue_says_so():
    entries = {m["id"]: m for m in catalogue()["models"]}
    for model_id in SEEDANCE:
        m = entries[model_id]
        assert (m["takes_reference_audio"], m["max_reference_audios"], m["max_reference_audio_seconds"]) == (True, 3, 15)
    for model in (GROK,):
        m = entries[model.id]
        assert (m["takes_reference_audio"], m["max_reference_audios"], m["max_reference_audio_seconds"]) == (False, 0, 0)
    happywan = entries["alibaba/happywan"]
    assert (happywan["takes_reference_audio"], happywan["max_reference_audios"],
            happywan["max_reference_audio_seconds"]) == (True, 5, 45)
    assert audio_reference_models() == [*SEEDANCE, "alibaba/happywan"]


def _code(model, seconds, **kw) -> str | None:
    try:
        validate_reference_audio(model, seconds, **kw)
    except VideoChoiceError as exc:
        return exc.code
    return None


def test_the_limits_the_provider_refused_are_refused_first():
    assert _code(FAST, []) is None and _code(GROK, []) is None  # no audio: nothing to check
    assert _code(FAST, [6.0]) is None and _code(FAST, [2.0, 5.0, 8.0]) is None
    assert _code(GROK, [6.0]) == "reference_audio_not_supported"
    assert _code(FAST, [3.0] * 4) == "too_many_reference_audios"
    assert _code(FAST, [1.0]) == "reference_audio_length"  # under the provider's 1.8 s
    assert _code(FAST, [16.0]) == "reference_audio_length"
    assert _code(FAST, [8.0, 8.0]) == "reference_audio_length"  # 16 s together
    assert _code(FAST, [6.0]) is None  # Seedance 2.6 makes a clip from audio alone


def test_a_frame_with_audio_is_refused_the_provider_would_drop_it():
    with pytest.raises(VideoChoiceError) as refused:
        validate_frames_and_references(["first_frame"], audios=1)
    assert refused.value.code == "frame_with_references"
    validate_frames_and_references([], audios=1)  # no frame: fine


def test_the_body_sends_audio_after_the_photos_and_videos_and_a_model_without_it_refuses():
    body = generate.request_body(FAST, prompt="p", aspect="9:16", seconds=4, resolution="480p", sound=True,
                                 photos=["data:image/jpeg;base64,AA"], references=["https://r2.example/c.mp4"],
                                 audios=["https://r2.example/a.mp3"])
    assert body["input_references"] == [
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AA"}},
        {"type": "video_url", "video_url": {"url": "https://r2.example/c.mp4"}},
        {"type": "audio_url", "audio_url": {"url": "https://r2.example/a.mp3"}},
    ]
    assert "frame_images" not in body
    for model in (GROK,):
        with pytest.raises(ValueError):
            generate.request_body(model, prompt="p", aspect="16:9", seconds=4, resolution="720p", sound=True,
                                  audios=["https://r2.example/a.mp3"])


def test_the_writer_is_told_the_clip_follows_audio_it_never_heard():
    from app.services.videos.prompt_writer import payload

    text = payload("a dancer on a rooftop", None, (), photos=1, audios=1)
    assert "reference audio" in text and "never say what it holds" in text
    assert "reference audio" not in payload("a dancer on a rooftop", None, ())
