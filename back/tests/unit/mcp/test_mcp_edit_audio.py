"""``edit_audio`` and the sound track's ``end``, ``loop``, ``fade_out`` in ``edit_video``, with
``/api/v1/audio/edit`` and ``/api/v1/videos/edit``: the same edit as the chat's, real ffmpeg, R2 is moto."""

from __future__ import annotations

import shutil
import subprocess
import uuid

import httpx
import pytest
from fastmcp.exceptions import ToolError

from app.mcp import tools_videos
from app.models.media_asset import MediaAsset
from app.models.video_generation import VideoGeneration
from app.services import api_keys
from app.services.audio import edit as audio_edit
from app.services.media_library_folders import create_folder
from app.services.media_library_uploads import save_file
from app.services.videos import jobs
from tests.factories import make_credit_purchase, make_user
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._media_support import error
from tests.unit.services.test_video_container import moov_at_end

pytestmark = [pytest.mark.db, pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="no ffmpeg")]


@pytest.fixture()
def writer(db, monkeypatch, fake_redis, r2):
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    as_caller(monkeypatch, db, user)
    return user


def _song(db, user, tmp_path, name="song.m4a", mime="audio/mp4", seconds=3, folder_id=None) -> MediaAsset:
    path = tmp_path / name
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}", "-y",
                    str(path)], check=True)
    db.commit()
    return save_file(db, user, path.read_bytes(), file_name=name, mime_type=mime, source="upload",
                     folder_id=folder_id)[0]


async def test_an_audio_is_looped_to_a_length_beside_its_source_once(db, writer, tmp_path):
    folder = create_folder(db, writer.id, None, "Songs")
    song = _song(db, writer, tmp_path, folder_id=folder.id)
    ask = dict(parts=[{"audio_id": str(song.id), "start": 1, "end": 3}], length=5, fade_out=1)
    made = await tools_videos.edit_audio(**ask)
    assert made["seconds"] == 5 and made["duplicate"] is False
    assert made["asset"]["mime_type"] == "audio/mpeg" and made["asset"]["folder"]["name"] == "Songs"
    again = await tools_videos.edit_audio(**ask)
    assert again["duplicate"] is True and again["asset"]["id"] == made["asset"]["id"]


async def test_the_refusals_name_what_to_fix(db, writer, tmp_path, monkeypatch):
    song = _song(db, writer, tmp_path)
    stranger = _song(db, make_user(db), tmp_path, "b.m4a")
    for parts, code in (([{"audio_id": str(song.id), "start": 9}], "audio_range_invalid"),
                        ([{"audio_id": str(stranger.id)}, {"audio_id": str(song.id)}], "reference_unavailable"),
                        ([{"audio_id": str(uuid.uuid4())}], "reference_unavailable")):
        with pytest.raises(ToolError) as refused:
            await tools_videos.edit_audio(parts=parts)
        assert error(refused)["code"] == code
        assert error(refused)["part"] == 1
    assert db.query(MediaAsset).filter(MediaAsset.user_id == writer.id).count() == 1


async def test_the_api_edits_audio_and_answers_a_busy_server_with_when(fastapi_app, db, writer, tmp_path, monkeypatch):
    song = _song(db, writer, tmp_path, "a.mp3", "audio/mpeg")
    _, secret = api_keys.create_key(db, writer, name="t062", scopes=[])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(fastapi_app), base_url="http://test",
                                 headers={"Authorization": f"Bearer {secret}"}) as http:
        body = {"parts": [{"audio_id": str(song.id), "end": 1}, {"audio_id": str(song.id), "start": 2}]}
        done = await http.post("/api/v1/audio/edit", json=body)
        assert done.status_code == 200 and done.json()["seconds"] == pytest.approx(2, abs=0.1)
        whole = await http.post("/api/v1/audio/edit", json={"parts": [{"audio_id": str(song.id)}]})
        assert (whole.status_code, whole.json()["code"]) == (422, "audio_edit_nothing")

        def busy(*a, **k):
            raise audio_edit.AudioRefused("audio_edit_busy", retry_after=10)

        monkeypatch.setattr(audio_edit, "to_library", busy)
        full = await http.post("/api/v1/audio/edit", json=body)
        assert (full.status_code, full.json()["code"], full.json()["retry_after"]) == (503, "audio_edit_busy", 10)


async def test_a_track_loops_only_when_asked(db, writer, tmp_path, monkeypatch):
    async def no_wait(_caller, body, _seconds):
        return body

    monkeypatch.setattr(tools_videos, "_wait", no_wait)
    monkeypatch.setattr(jobs, "enqueue_submit", lambda *a, **k: None)
    song = _song(db, writer, tmp_path)
    clip, _ = save_file(db, writer, moov_at_end(seconds=2, width=480, height=480), file_name="v.mp4",
                        mime_type="video/mp4", source="upload")
    clip.duration_seconds = 2
    db.commit()
    parts = [{"video_id": str(clip.id)}]
    for audio, stored in (({"mode": "under"}, {}),
                          ({"mode": "under", "end": 1.5, "loop": True, "fade_out": 2},
                           {"end": 1.5, "loop": True, "fade_out": 2.0})):
        body = await tools_videos.edit_video(parts=parts, audio={"audio_id": str(song.id), **audio})
        track = db.get(VideoGeneration, uuid.UUID(body["generation_id"])).reference_audios[0]
        assert {k: track[k] for k in ("end", "loop", "fade_out") if k in track} == stored
