"""An uploaded video read for what it says and shows (``services/videos/read.py``): which frames, one call a part, an
answer Gemini ended itself asked again in other words. No model is called: ``_generate`` is the seam."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from google.genai import errors, types

from app.plans import video_price
from app.services.llm import gemini_media
from app.services.videos import read

pytestmark = pytest.mark.unit

REAL_SOUNDS = read._sounds


@pytest.mark.parametrize("seconds, expected", [
    (3, [0.6, 1.57, 2.55]),
    (15, [1.5, 4.31, 7.12, 9.94, 12.75]),
])
def test_a_short_clip_is_seen_every_few_seconds_from_near_its_start_to_near_its_end(seconds, expected):
    assert read.moments(seconds) == pytest.approx(expected, abs=0.02)


@pytest.mark.parametrize("seconds, count", [(25, 8), (36, 12), (180, 12), (3600, 12)])
def test_a_longer_video_gives_more_frames_and_never_past_the_cap(seconds, count):
    at = read.moments(seconds)
    assert len(at) == count and at == sorted(at) and at[-1] == pytest.approx(seconds - min(10, seconds * 0.15))


def _answer(finish=types.FinishReason.STOP, **fields):
    body = {"language": "uk", "transcript": "Привіт.", "on_screen_text": "", "summary": "a greeting", "details": "a man",
            **fields}
    return types.GenerateContentResponse(
        candidates=[types.Candidate(finish_reason=finish, content=types.Content(
            role="model", parts=[types.Part(text=json.dumps(body))]))],
        usage_metadata=types.GenerateContentResponseUsageMetadata(prompt_token_count=10, candidates_token_count=5))


@pytest.fixture()
def gemini(monkeypatch):
    """The answers in turn (an exception is raised), and what was asked."""
    box = SimpleNamespace(answers=[], asked=[], sounds=None)

    async def generate(_client, contents):
        box.asked.append(contents)
        answer = box.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    @asynccontextmanager
    async def aio():
        yield object()

    async def no_sleep(_s):
        return None

    monkeypatch.setattr("app.config.settings.gemini_api_key", "k")
    monkeypatch.setattr(gemini_media, "client", lambda timeout: SimpleNamespace(aio=aio()))
    monkeypatch.setattr(gemini_media, "track", lambda *a: 0.0)
    monkeypatch.setattr(read, "_generate", generate)
    monkeypatch.setattr(read, "_sounds", lambda url, parts, folder: box.sounds or [b"ogg"] * len(parts))
    monkeypatch.setattr(read, "_frame", lambda url, at: b"jpg")
    monkeypatch.setattr(read.asyncio, "sleep", no_sleep)
    return box


def _run(seconds=20.0):
    return asyncio.run(read.read_video("https://r2/v.mp4", seconds))


def _text(contents) -> str:
    return " ".join(p.text or "" for p in contents.parts)


def test_a_short_video_is_one_call_with_its_sound_and_frames(gemini):
    gemini.answers = [_answer()]
    note = _run()
    [asked] = gemini.asked
    kinds = [p.inline_data.mime_type for p in asked.parts if p.inline_data]
    assert kinds == ["audio/ogg"] + ["image/jpeg"] * len(read.moments(20))
    assert (note.transcript, note.language, note.verbatim) == ("Привіт.", "uk", True)


def test_a_video_with_no_sound_is_read_by_its_frames(gemini):
    gemini.sounds, gemini.answers = [None], [_answer(language="en", transcript="", on_screen_text="50% off")]
    note = _run()
    assert "it has no sound" in _text(gemini.asked[0])
    assert (note.transcript, note.language, note.on_screen_text) == ("", "", "50% off")


def test_a_recited_answer_is_asked_once_more_in_other_words(gemini):
    gemini.answers = [_answer(types.FinishReason.RECITATION), _answer()]
    note = _run()
    assert read._OWN_WORDS not in _text(gemini.asked[0]) and read._OWN_WORDS in _text(gemini.asked[1])
    assert note.verbatim is False


def test_a_video_the_model_never_answers_is_unreadable(gemini):
    gemini.answers = [_answer(types.FinishReason.SAFETY), _answer(types.FinishReason.SAFETY)]
    with pytest.raises(read.VideoReadError) as raised:
        _run()
    assert raised.value.code == read.UNREADABLE and not raised.value.misconfigured


def test_a_refused_key_is_our_fault_and_is_not_asked_twice(gemini):
    gemini.answers = [errors.ClientError(403, {"error": {"code": 403, "status": "PERMISSION_DENIED", "message": "x"}})]
    with pytest.raises(read.VideoReadError) as raised:
        _run()
    assert raised.value.misconfigured and len(gemini.asked) == 1


def test_a_lost_connection_is_the_route_down_and_is_asked_once_more(gemini):
    import aiohttp

    gemini.answers = [aiohttp.ServerDisconnectedError(), _answer()]
    assert asyncio.run(read.read_video("http://v", 20)).summary == "a greeting"
    gemini.answers = [aiohttp.ServerDisconnectedError(), aiohttp.ServerDisconnectedError()]
    with pytest.raises(read.VideoReadError) as raised:
        asyncio.run(read.read_video("http://v", 20))
    assert (raised.value.code, raised.value.misconfigured) == (read.ROUTE_DOWN, False)


def test_a_long_video_is_read_in_parts_under_their_ranges(gemini):
    gemini.answers = [_answer(transcript="one", summary="first"), _answer(transcript="two", summary="second")]
    note = _run(600.0)
    assert len(gemini.asked) == 2
    assert sum(1 for c in gemini.asked for p in c.parts if p.inline_data and p.inline_data.mime_type == "image/jpeg") == 12
    assert note.summary == "first · second" and note.transcript.count("[") == 2


def test_one_failed_part_fails_the_whole_read(gemini):
    gemini.answers = [_answer()] + [_answer(types.FinishReason.SAFETY)] * 3
    with pytest.raises(read.VideoReadError):
        _run(600.0)


@pytest.mark.parametrize("audio,code", [(None, 1), (("aac",), 0)])
def test_ffmpeg_finding_no_sound_track_leaves_no_sound(monkeypatch, tmp_path, audio, code):
    _ffmpeg(monkeypatch, audio, code)
    assert REAL_SOUNDS("u", read.parts_of(20), str(tmp_path)) == [None]


def test_a_sound_that_broke_off_is_a_failed_read_never_a_silent_video(monkeypatch, tmp_path):
    (tmp_path / "000.ogg").write_bytes(b"half")
    _ffmpeg(monkeypatch, ("aac",), 1)
    with pytest.raises(read.VideoReadError) as raised:
        REAL_SOUNDS("u", read.parts_of(20), str(tmp_path))
    assert raised.value.code == read.UNREADABLE


def _ffmpeg(monkeypatch, audio, code):
    from types import SimpleNamespace

    monkeypatch.setattr("app.services.videos.edit._run", lambda cmd, timeout: SimpleNamespace(returncode=code, stderr=b"x"))
    monkeypatch.setattr("app.services.videos.edit.probe", lambda url: SimpleNamespace(audio=audio))
