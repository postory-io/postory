"""``generate_video`` and ``POST /api/v1/videos/quote`` take ``reference_audio``: MP3 / WAV ids a
Seedance clip moves to, beside a reference image or video — priced as none, kept on the token, stored on the row
and answered back; a model that takes none is ``reference_audio_not_supported`` with the ``models`` that do; alone,
beside a frame, past its limits or not MP3 / WAV it is refused before the quote. ``generate`` and the prompt
writer are stubbed; R2 is moto. No model call.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from uuid import uuid4

import httpx
import pytest
from fastmcp.exceptions import ToolError

from app.mcp import tools_videos
from app.models.media_asset import MediaAsset
from app.models.video_generation import VideoGeneration
from app.services import api_keys, r2_storage
from app.services.videos import generate, jobs, prompt_writer
from app.services.videos.models import VIDEO_MODELS, price_credits
from tests.factories import make_credit_purchase, make_user
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._media_support import error

pytestmark = pytest.mark.db

GROK = VIDEO_MODELS["x-ai/grok-imagine-video-1.5-lite"]
FAST = VIDEO_MODELS["bytedance/seedance-2.6"]
ASK = dict(prompt="the cat dances to the beat", model=FAST.id, aspect_ratio="9:16", duration=4, resolution="720p")
SEEDANCE = ["bytedance/seedance-2.6", "bytedance/seedance-2.5-draft"]


@pytest.fixture()
def provider(monkeypatch):
    monkeypatch.setattr(generate, "submit", lambda body: "job-1")
    monkeypatch.setattr(prompt_writer, "write", lambda *a, **k: prompt_writer.Written("A cat.", None))
    monkeypatch.setattr(jobs, "enqueue_submit", lambda gid, **kw: None)
    monkeypatch.setattr(jobs, "enqueue_poll", lambda gid, countdown: None)
    monkeypatch.setattr(tools_videos, "WAIT_S", 0)


@pytest.fixture()
def writer(db, monkeypatch, fake_redis):
    user = make_user(db)
    make_credit_purchase(db, user, credits=1000)
    as_caller(monkeypatch, db, user)
    return user


def _file(db, r2, user, kind="image", *, seconds=6.0, mime=None) -> MediaAsset:
    asset_id = uuid4()
    ext, default = {"image": ("png", "image/png"), "audio": ("mp3", "audio/mpeg"), "video": ("mp4", "video/mp4")}[kind]
    key = f"{user.id}/library/{asset_id}.{ext}"
    r2.put_object(Bucket=r2_storage.settings.r2_bucket_name, Key=key, Body=b"file")
    asset = MediaAsset(id=asset_id, user_id=user.id, r2_key=key, public_url=f"http://media/{key}", media_type=kind,
                       mime_type=mime or default, file_size=4, file_name=f"f.{ext}", status="uploaded",
                       width=512 if kind == "image" else None, height=512 if kind == "image" else None,
                       duration_seconds=None if kind == "image" else seconds)
    db.add(asset)
    db.commit()
    return asset


async def test_reference_audio_is_priced_as_none_kept_and_stored(db, writer, provider, r2):
    cat, beat = _file(db, r2, writer), _file(db, r2, writer, "audio")
    quote = await tools_videos.generate_video(**ASK, reference_images=[str(cat.id)], reference_audio=[str(beat.id)])

    assert quote["reference_audio"] == [str(beat.id)]
    assert quote["price_credits"] == price_credits(FAST, resolution="720p", aspect="9:16", seconds=4, sound=True)
    offered = {m["id"]: m for m in quote["models"]}
    assert offered[FAST.id]["takes_reference_audio"] is True and offered[FAST.id]["max_reference_audios"] == 3
    assert offered[GROK.id]["takes_reference_audio"] is False and offered[GROK.id]["price_credits"] is None

    started = await tools_videos.generate_video(confirmation_token=quote["confirmation_token"])
    row = db.get(VideoGeneration, uuid.UUID(started["generation_id"]))
    assert row.reference_audios == [{"kind": "library", "id": str(beat.id), "seconds": 6.0, "name": "f.mp3"}]
    assert started["reference_audio"] == [str(beat.id)] and row.price_credits == quote["price_credits"]


async def test_the_refusals_come_before_any_quote(db, writer, provider, r2):
    cat, beat = str(_file(db, r2, writer).id), str(_file(db, r2, writer, "audio").id)
    cases = [
        (dict(ASK, model=GROK.id, aspect_ratio="1:1", duration=1, reference_images=None, reference_audio=[beat]),
         "reference_audio_not_supported"),
        (dict(ASK, start_image=cat, reference_audio=[beat]), "frame_with_references"),
        (dict(ASK, reference_images=[cat], reference_audio=[str(_file(db, r2, writer, "audio", seconds=1.0).id)]),
         "reference_audio_length"),
        (dict(ASK, reference_images=[cat],
              reference_audio=[str(_file(db, r2, writer, "audio", mime="audio/ogg").id)]), "reference_audio_format"),
        (dict(ASK, reference_images=[cat], reference_audio=[cat]), "reference_not_audio"),
        (dict(ASK, reference_images=[cat], reference_audio=[str(uuid.uuid4())]), "reference_unavailable"),
    ]
    for args, code in cases:
        with pytest.raises(ToolError) as raised:
            await tools_videos.generate_video(**args)
        body = error(raised)
        assert body["code"] == code, (args, body)
        if code == "reference_audio_not_supported":
            assert body["models"] == [*SEEDANCE, "alibaba/happywan"]
    assert db.query(VideoGeneration).count() == 0


async def test_an_audio_deleted_after_the_quote_is_quote_changed(db, writer, provider, r2):
    cat, beat = _file(db, r2, writer), _file(db, r2, writer, "audio")
    quote = await tools_videos.generate_video(**ASK, reference_images=[str(cat.id)], reference_audio=[str(beat.id)])
    db.get(MediaAsset, beat.id).deleted_at = datetime.now(timezone.utc)
    db.commit()
    with pytest.raises(ToolError) as raised:
        await tools_videos.generate_video(confirmation_token=quote["confirmation_token"])
    assert error(raised)["code"] in ("quote_changed", "reference_unavailable")
    assert db.query(VideoGeneration).count() == 0


async def test_rest_quote_takes_reference_audio(fastapi_app, db, fake_redis, provider, r2):
    user = make_user(db)
    make_credit_purchase(db, user, credits=1000)
    cat, beat = _file(db, r2, user), _file(db, r2, user, "audio")
    _, key = api_keys.create_key(db, user, name="d007", scopes=[])
    headers = {"Authorization": f"Bearer {key}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(fastapi_app), base_url="http://test") as client:
        quote = await client.post("/api/v1/videos/quote", headers=headers,
                                  json={**ASK, "reference_images": [str(cat.id)], "reference_audio": [str(beat.id)]})
        refused = await client.post("/api/v1/videos/quote", headers=headers,
                                    json={**ASK, "model": GROK.id, "aspect_ratio": "1:1", "duration": 1,
                                          "reference_audio": [str(beat.id)]})
        alone = await client.post("/api/v1/videos/quote", headers=headers,
                                  json={**ASK, "reference_audio": [str(beat.id)]})
    assert quote.status_code == 200, quote.text
    assert quote.json()["reference_audio"] == [str(beat.id)]
    assert refused.status_code == 422 and refused.json()["code"] == "reference_audio_not_supported"
    assert alone.status_code == 200, alone.text  # Seedance 2.6 takes audio alone
