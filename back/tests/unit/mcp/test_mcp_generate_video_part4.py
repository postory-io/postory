"""``generate_video`` and ``POST /api/v1/videos/quote`` take a ``skill`` and ``reference_videos``
as ``generate_image`` takes a skill: priced at the quote, kept on the token, applied
at the start, the same refusal codes as the web. ``generate`` and the prompt writer are stubbed;
R2 is moto. No model call.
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
from app.models.skill import Skill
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
SEEDANCE = VIDEO_MODELS["bytedance/seedance-2.6"]
ASK = dict(prompt="a cat on a desk", model=SEEDANCE.id, aspect_ratio="9:16", duration=4, resolution="720p")


@pytest.fixture()
def provider(monkeypatch):
    state = {"queued": [], "submits": []}
    monkeypatch.setattr(generate, "submit", lambda body: state["submits"].append(body) or "job-1")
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


def _skill(db, user, slug, kind):
    row = Skill(id=uuid.uuid4(), user_id=user.id, name=slug, slug=slug, kind=kind, description="", instructions="x",
                is_default=False, enabled=True, order=0)
    db.add(row)
    db.commit()
    return row


def _file(db, r2, user, *, video=True, seconds=3.0) -> MediaAsset:
    asset_id = uuid4()
    ext, mime = ("mp4", "video/mp4") if video else ("jpg", "image/jpeg")
    key = f"{user.id}/library/{asset_id}.{ext}"
    r2.put_object(Bucket=r2_storage.settings.r2_bucket_name, Key=key, Body=b"clip")
    asset = MediaAsset(id=asset_id, user_id=user.id, r2_key=key, public_url=f"http://media/{key}",
                       media_type="video" if video else "image", mime_type=mime, file_size=4, file_name=f"c.{ext}",
                       status="uploaded", duration_seconds=seconds if video else None)
    db.add(asset)
    db.commit()
    return asset


async def test_a_skill_and_a_reference_are_priced_kept_and_applied(db, writer, provider, r2):
    skill = _skill(db, writer, "slow-zoom", "video")
    clip = _file(db, r2, writer)
    quote = await tools_videos.generate_video(**ASK, reference_videos=[str(clip.id)], skill="slow-zoom")

    assert quote["reference_videos"] == [{"kind": "library", "id": str(clip.id), "seconds": 3.0}]
    assert quote["skill"] == {"id": str(skill.id), "slug": "slow-zoom", "name": "slow-zoom"}
    assert quote["price_credits"] == price_credits(SEEDANCE, resolution="720p", aspect="9:16", seconds=4, sound=True,
                                                   reference_seconds=3)
    # What the clip adds is said, so the user can choose the cheaper one.
    assert quote["reference_videos_credits"] == quote["price_credits"] - price_credits(
        SEEDANCE, resolution="720p", aspect="9:16", seconds=4, sound=True) > 0
    offered = {m["id"]: m for m in quote["models"]}
    assert offered[SEEDANCE.id]["takes_reference_video"] is True and offered[SEEDANCE.id]["max_reference_videos"] == 3
    assert offered[GROK.id]["takes_reference_video"] is False and offered[GROK.id]["price_credits"] is None

    started = await tools_videos.generate_video(confirmation_token=quote["confirmation_token"])
    row = db.get(VideoGeneration, uuid.UUID(started["generation_id"]))
    assert row.reference_videos == [{"kind": "library", "id": str(clip.id), "seconds": 3.0}]
    assert [s["slug"] for s in row.skills] == ["slow-zoom"]
    assert started["skills"][0]["slug"] == "slow-zoom" and started["reference_videos"] == row.reference_videos
    assert row.price_credits == quote["price_credits"]


async def test_a_reference_deleted_after_the_quote_is_quote_changed(db, writer, provider, r2):
    from datetime import datetime, timezone

    clip = _file(db, r2, writer)
    quote = await tools_videos.generate_video(**ASK, reference_videos=[str(clip.id)])
    db.get(MediaAsset, clip.id).deleted_at = datetime.now(timezone.utc)
    db.commit()
    with pytest.raises(ToolError) as raised:
        await tools_videos.generate_video(confirmation_token=quote["confirmation_token"])
    assert error(raised)["code"] == "quote_changed"
    assert db.query(VideoGeneration).count() == 0


@pytest.mark.parametrize("edit", ["video added", "video removed"])
async def test_a_slug_items_videos_changed_after_the_quote_is_quote_changed(db, writer, provider, r2, edit):
    """qa round 1 (money): the start resolves the @slug items' videos again; a set the quote did not
    price — an item given a video, or losing one — is 409 quote_changed, nothing made, the token kept."""
    first, second = _file(db, r2, writer, seconds=1.0), _file(db, r2, writer, seconds=1.0)
    item = Element(user_id=writer.id, name="Cup", slug="cup",
                     asset_ids=[str(first.id)] + ([str(second.id)] if edit == "video removed" else []))
    db.add(item)
    db.commit()
    quote = await tools_videos.generate_video(**dict(ASK, prompt="A cup of coffee @cup"))
    assert len(quote["reference_videos"]) == (1 if edit == "video added" else 2)
    item.asset_ids = [str(first.id), str(second.id)] if edit == "video added" else [str(first.id)]
    db.commit()
    with pytest.raises(ToolError) as raised:
        await tools_videos.generate_video(confirmation_token=quote["confirmation_token"])
    assert error(raised)["code"] == "quote_changed"
    assert db.query(VideoGeneration).count() == 0

    # Back as quoted, the same token starts — at the quoted price, with the quoted clips only.
    item.asset_ids = [str(first.id)] + ([str(second.id)] if edit == "video removed" else [])
    db.commit()
    started = await tools_videos.generate_video(confirmation_token=quote["confirmation_token"])
    row = db.get(VideoGeneration, uuid.UUID(started["generation_id"]))
    assert row.reference_videos == quote["reference_videos"] and row.price_credits == quote["price_credits"]


async def test_the_start_adds_no_element_video_past_the_checked_set(db, writer, provider, r2, monkeypatch):
    """The quoted start hands jobs the checked set with ``element_references=False``: an item edited between
    the check and the insert adds nothing unpriced."""
    clip = _file(db, r2, writer, seconds=1.0)
    db.add(Element(user_id=writer.id, name="Cup", slug="cup", asset_ids=[str(clip.id)]))
    db.commit()
    quote = await tools_videos.generate_video(**dict(ASK, prompt="A cup of coffee @cup"))
    seen = []
    real = jobs.request_generation
    monkeypatch.setattr(jobs, "request_generation",
                        lambda *a, **k: seen.append(k.get("element_references", True)) or real(*a, **k))
    await tools_videos.generate_video(confirmation_token=quote["confirmation_token"])
    assert seen == [False]


async def test_the_refusals_are_the_web_s_codes(db, writer, provider, r2):
    clip, photo = _file(db, r2, writer), _file(db, r2, writer, video=False)
    long_ = _file(db, r2, writer, seconds=14.0)
    _skill(db, writer, "quote-card", "image")
    cases = [
        (dict(prompt="a cat", model=GROK.id, aspect_ratio="1:1", duration=1, reference_videos=[str(clip.id)]),
         "reference_not_supported"),
        (dict(ASK, reference_videos=[str(photo.id)]), "reference_not_video"),
        (dict(ASK, reference_videos=[str(clip.id), str(long_.id)]), "reference_too_long"),
        (dict(ASK, reference_videos=[str(uuid.uuid4())]), "reference_unavailable"),
        (dict(ASK, skill="quote-card"), "invalid_argument"),
    ]
    for args, code in cases:
        with pytest.raises(ToolError) as raised:
            await tools_videos.generate_video(**args)
        assert error(raised)["code"] == code, (args, error(raised))
    assert db.query(VideoGeneration).count() == 0


async def test_rest_quote_takes_the_same_fields(fastapi_app, db, fake_redis, provider, r2):
    user = make_user(db)
    make_credit_purchase(db, user, credits=200)
    _skill(db, user, "slow-zoom", "video")
    clip = _file(db, r2, user)
    _, key = api_keys.create_key(db, user, name="t031", scopes=[])
    headers = {"Authorization": f"Bearer {key}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(fastapi_app), base_url="http://test") as client:
        quote = await client.post("/api/v1/videos/quote", headers=headers,
                                  json={**ASK, "reference_videos": [str(clip.id)], "skill": "slow-zoom"})
        refused = await client.post("/api/v1/videos/quote", headers=headers,
                                    json={**ASK, "model": GROK.id, "aspect_ratio": "1:1", "duration": 1,
                                          "reference_videos": [str(clip.id)]})
        blank = await client.post("/api/v1/videos/quote", headers=headers, json={**ASK, "skill": " "})
    assert quote.status_code == 200, quote.text
    assert quote.json()["reference_videos"][0]["id"] == str(clip.id) and quote.json()["skill"]["slug"] == "slow-zoom"
    assert refused.status_code == 422 and refused.json()["code"] == "reference_not_supported"
    assert blank.status_code == 422 and blank.json()["code"] == "invalid_argument"


async def test_the_built_in_director_named_as_the_skill_is_taken_as_no_skill(db, writer, provider, r2):
    # Call:4920: the model reads list_skills `video-director` and names it as the clip's skill.
    quote = await tools_videos.generate_video(**ASK, skill="video-director")
    assert quote["status"] == "quote" and "skill" not in quote
    started = await tools_videos.generate_video(confirmation_token=quote["confirmation_token"])
    assert db.get(VideoGeneration, uuid.UUID(started["generation_id"])) is not None
