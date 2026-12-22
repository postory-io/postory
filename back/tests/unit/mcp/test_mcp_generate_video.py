"""``generate_video`` and ``POST /api/v1/videos/quote`` take ``reference_images``: photos of what
must appear IN the clip (a logo, a product), on a model that takes them — priced as none, kept on the token,
stored on the row and answered back; a model that takes none is ``reference_photo_not_supported`` with the
``models`` that do, never a clip without them. ``generate`` and the prompt writer are stubbed; R2 is moto.
No model call.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastmcp.exceptions import ToolError

from app.mcp import tools_videos
from app.models.media_asset import MediaAsset
from app.models.video_generation import VideoGeneration
from app.services import r2_storage
from app.services.videos import generate, jobs, prompt_writer
from app.services.videos.models import VIDEO_MODELS, price_credits
from tests.factories import make_credit_purchase, make_user
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._media_support import error

pytestmark = pytest.mark.db

GROK = VIDEO_MODELS["x-ai/grok-imagine-video-1.5-lite"]
SEEDANCE = VIDEO_MODELS["bytedance/seedance-2.6"]
ASK = dict(prompt="a cat surfs, the logo on the board", model=SEEDANCE.id, aspect_ratio="9:16", duration=4,
           resolution="720p")


@pytest.fixture()
def provider(monkeypatch):
    state = {"queued": []}
    monkeypatch.setattr(generate, "submit", lambda body: "job-1")
    monkeypatch.setattr(prompt_writer, "write", lambda *a, **k: prompt_writer.Written("A cat.", None))
    monkeypatch.setattr(jobs, "enqueue_submit", lambda gid, **kw: state["queued"].append(str(gid)))
    monkeypatch.setattr(jobs, "enqueue_poll", lambda gid, countdown: None)
    monkeypatch.setattr(tools_videos, "WAIT_S", 0)
    return state


@pytest.fixture()
def writer(db, monkeypatch, fake_redis):
    user = make_user(db)
    make_credit_purchase(db, user, credits=200)
    as_caller(monkeypatch, db, user)
    return user


def _file(db, r2, user, *, video=False) -> MediaAsset:
    asset_id = uuid4()
    ext, mime = ("mp4", "video/mp4") if video else ("png", "image/png")
    key = f"{user.id}/library/{asset_id}.{ext}"
    r2.put_object(Bucket=r2_storage.settings.r2_bucket_name, Key=key, Body=b"file")
    asset = MediaAsset(id=asset_id, user_id=user.id, r2_key=key, public_url=f"http://media/{key}",
                       media_type="video" if video else "image", mime_type=mime, file_size=4, file_name=f"l.{ext}",
                       status="uploaded", width=None if video else 512, height=None if video else 512,
                       duration_seconds=3.0 if video else None)
    db.add(asset)
    db.commit()
    return asset


async def test_reference_images_are_priced_as_none_kept_and_stored(db, writer, provider, r2):
    logo = _file(db, r2, writer)
    quote = await tools_videos.generate_video(**ASK, reference_images=[str(logo.id)])

    assert quote["reference_images"] == [str(logo.id)]
    assert quote["price_credits"] == price_credits(SEEDANCE, resolution="720p", aspect="9:16", seconds=4, sound=True)
    offered = {m["id"]: m for m in quote["models"]}
    assert offered[SEEDANCE.id]["takes_reference_photos"] is True and offered[SEEDANCE.id]["max_reference_photos"] == 9
    # A model that can't put the photo into the clip can't make this one.
    assert offered[GROK.id]["takes_reference_photos"] is False and offered[GROK.id]["price_credits"] is None

    started = await tools_videos.generate_video(confirmation_token=quote["confirmation_token"])
    row = db.get(VideoGeneration, uuid.UUID(started["generation_id"]))
    assert row.reference_photos == [{"kind": "library", "id": str(logo.id)}]
    assert started["reference_images"] == [str(logo.id)] and row.price_credits == quote["price_credits"]


async def test_a_model_that_takes_none_refuses_naming_the_models_that_do(db, writer, provider, r2):
    logo = _file(db, r2, writer)
    with pytest.raises(ToolError) as raised:
        await tools_videos.generate_video(**dict(ASK, model=GROK.id, aspect_ratio="1:1", duration=1),
                                          reference_images=[str(logo.id)])
    body = error(raised)
    assert body["code"] == "reference_photo_not_supported"
    assert body["models"] == ["bytedance/seedance-2.6", "bytedance/seedance-2.5-draft", "alibaba/happywan"]
    assert db.query(VideoGeneration).count() == 0


async def test_a_video_as_a_reference_image_and_too_many_are_refused(db, writer, provider, r2):
    clip = _file(db, r2, writer, video=True)
    with pytest.raises(ToolError) as raised:
        await tools_videos.generate_video(**ASK, reference_images=[str(clip.id)])
    assert error(raised)["code"] == "reference_not_image"  # their live library video: no image, never "unavailable"

    logos = [str(_file(db, r2, writer).id) for _ in range(10)]
    with pytest.raises(ToolError) as raised:
        await tools_videos.generate_video(**ASK, reference_images=logos[:10])
    assert error(raised)["code"] in ("too_many_reference_photos", "invalid_argument")


async def test_a_reference_image_deleted_after_the_quote_is_quote_changed(db, writer, provider, r2):
    logo = _file(db, r2, writer)
    quote = await tools_videos.generate_video(**ASK, reference_images=[str(logo.id)])
    db.get(MediaAsset, logo.id).deleted_at = datetime.now(timezone.utc)
    db.commit()
    with pytest.raises(ToolError) as raised:
        await tools_videos.generate_video(confirmation_token=quote["confirmation_token"])
    assert error(raised)["code"] == "quote_changed"
    assert db.query(VideoGeneration).count() == 0


async def test_what_made_a_library_clip_names_its_reference_photo_for_an_edit(db, writer, provider, r2):
    from app.services import media_ai_inputs

    logo, made = _file(db, r2, writer), _file(db, r2, writer, video=True)
    quote = await tools_videos.generate_video(**ASK, reference_images=[str(logo.id)])
    started = await tools_videos.generate_video(confirmation_token=quote["confirmation_token"])
    db.get(VideoGeneration, uuid.UUID(started["generation_id"])).asset_id = made.id
    db.commit()
    detail = media_ai_inputs.ai_detail(db, writer.id, made.id)
    [ref] = detail["inputs"]
    assert (ref["role"], ref["kind"], ref["id"], ref["media_type"], ref["available"]) == (
        "reference_photo", "library", logo.id, "image", True)
    assert media_ai_inputs.for_agents(detail)["inputs"][0]["asset_id"] == str(logo.id)
