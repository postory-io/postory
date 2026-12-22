"""``generate_video`` and ``POST /api/v1/videos/quote``: a frame never goes with references (Seedance,
given a start or end frame, drops ``input_references`` unsaid: a logo not drawn, a reference video not billed).
A frame with ``reference_images`` or ``reference_videos`` is refused ``frame_with_references`` before any quote,
token or row; a ``@slug`` item's videos beside a frame are left out and said (``left_out``), the
quote priced and the start sent without them. Seedance 2.0 Fast is quoted at its own price. ``generate`` and the
prompt writer are stubbed; R2 is moto. No model call.
"""

from __future__ import annotations

import uuid
from uuid import uuid4

import httpx
import pytest
from fastmcp.exceptions import ToolError

from app.mcp import tools_videos
from app.models.element import Element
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
    make_credit_purchase(db, user, credits=1000)
    as_caller(monkeypatch, db, user)
    return user


def _file(db, r2, user, *, video=False, seconds=3.0) -> MediaAsset:
    asset_id = uuid4()
    ext, mime = ("mp4", "video/mp4") if video else ("png", "image/png")
    key = f"{user.id}/library/{asset_id}.{ext}"
    r2.put_object(Bucket=r2_storage.settings.r2_bucket_name, Key=key, Body=b"file")
    asset = MediaAsset(id=asset_id, user_id=user.id, r2_key=key, public_url=f"http://media/{key}",
                       media_type="video" if video else "image", mime_type=mime, file_size=4, file_name=f"l.{ext}",
                       status="uploaded", width=None if video else 512, height=None if video else 512,
                       duration_seconds=seconds if video else None)
    db.add(asset)
    db.commit()
    return asset


@pytest.mark.parametrize("given", ["reference_images", "reference_videos", "end_with_photo"])
async def test_a_frame_with_references_is_refused_before_any_quote(db, writer, provider, r2, given):
    start, logo, clip = _file(db, r2, writer), _file(db, r2, writer), _file(db, r2, writer, video=True)
    args = dict(ASK, start_image=str(start.id))
    if given == "reference_images":
        args["reference_images"] = [str(logo.id)]
    elif given == "reference_videos":
        args["reference_videos"] = [str(clip.id)]
    else:  # an end frame alone counts as a frame too
        args = dict(ASK, end_image=str(start.id), reference_images=[str(logo.id)])
    with pytest.raises(ToolError) as raised:
        await tools_videos.generate_video(**args)
    body = error(raised)
    assert body["code"] == "frame_with_references", body
    assert "confirmation_token" not in body
    assert db.query(VideoGeneration).count() == 0


async def test_a_slug_items_videos_beside_a_frame_are_left_out_and_said(db, writer, provider, r2):
    start, clip = _file(db, r2, writer), _file(db, r2, writer, video=True, seconds=2.0)
    db.add(Element(user_id=writer.id, name="Cup", slug="cup", asset_ids=[str(clip.id)]))
    db.commit()
    framed = dict(ASK, prompt="A cup of coffee @cup", start_image=str(start.id))
    quote = await tools_videos.generate_video(**framed)
    assert "reference_videos" not in quote
    assert quote["left_out"] == [{"slug": "cup", "name": "Cup", "kind": "video", "count": 1, "reason": "frame"}]
    assert quote["left_out_notes"] == ["It starts on a photo, so @cup's videos are left out: a video that starts or "
                                      "ends on a photo uses no references."]
    # Priced on the frame alone: the dropped reference's seconds are no part of it.
    assert quote["price_credits"] == price_credits(SEEDANCE, resolution="720p", aspect="9:16", seconds=4, sound=True,
                                                   photos=1)
    started = await tools_videos.generate_video(confirmation_token=quote["confirmation_token"])
    row = db.get(VideoGeneration, uuid.UUID(started["generation_id"]))
    assert row.reference_videos is None and row.start_ref["id"] == str(start.id)
    assert row.price_credits == quote["price_credits"]

    # No frame: the item's video joins as before, said nowhere as left out.
    plain = await tools_videos.generate_video(**dict(ASK, prompt="A cup of coffee @cup"))
    assert [c["id"] for c in plain["reference_videos"]] == [str(clip.id)] and "left_out" not in plain


async def test_rest_quote_refuses_a_frame_with_references(fastapi_app, db, fake_redis, provider, r2):
    user = make_user(db)
    make_credit_purchase(db, user, credits=1000)
    start, logo = _file(db, r2, user), _file(db, r2, user)
    _, key = api_keys.create_key(db, user, name="k004", scopes=[])
    headers = {"Authorization": f"Bearer {key}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(fastapi_app), base_url="http://test") as client:
        refused = await client.post("/api/v1/videos/quote", headers=headers,
                                    json={**ASK, "model": SEEDANCE.id, "start_image": str(start.id),
                                          "reference_images": [str(logo.id)]})
        fine = await client.post("/api/v1/videos/quote", headers=headers,
                                 json={**ASK, "reference_images": [str(logo.id)]})
    assert refused.status_code == 422 and refused.json()["code"] == "frame_with_references", refused.text
    assert fine.status_code == 200 and fine.json()["reference_images"] == [str(logo.id)]
    assert db.query(VideoGeneration).count() == 0
