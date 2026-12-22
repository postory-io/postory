"""``generate_video`` and ``POST /api/v1/videos/quote`` take ``continue_video``: a video id this clip
carries on from its end. On Seedance it is reference video 1, priced by its length, the shape its own; on Grok its
last frame starts the clip, priced as a start frame, and a start_image beside it is refused. The token keeps it and
the row stores it. ``generate`` and the prompt writer are stubbed; R2 is moto. No model call."""

from __future__ import annotations

import uuid

import httpx
import pytest
from fastmcp.exceptions import ToolError

from app.mcp import tools_videos
from app.models.video_generation import VideoGeneration
from app.services import api_keys
from app.services.videos.models import VIDEO_MODELS, price_credits
from tests.factories import make_credit_purchase, make_user
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._media_support import error
from tests.unit.mcp.test_mcp_generate_video_part2 import _file, provider, writer  # noqa: F401  (fixtures)

pytestmark = pytest.mark.db

GROK = VIDEO_MODELS["x-ai/grok-imagine-video-1.5-lite"]
SEEDANCE = VIDEO_MODELS["bytedance/seedance-2.6"]
ASK = dict(prompt="she picks up the cup", model=SEEDANCE.id, aspect_ratio="16:9", duration=4, resolution="720p")


def _clip(db, r2, user, seconds=5.0):
    clip = _file(db, r2, user, "video", seconds=seconds)
    clip.width, clip.height = 480, 854
    db.commit()
    return clip


async def test_a_seedance_continuation_is_reference_video_one_in_the_clips_shape(db, writer, provider, r2):
    clip = _clip(db, r2, writer)
    quote = await tools_videos.generate_video(**ASK, continue_video=str(clip.id))
    assert quote["continue_video"] == str(clip.id) and quote["continues_by"] == "reference"
    no_resolution = await tools_videos.generate_video(**{k: v for k, v in ASK.items() if k != "resolution"},
                                                      continue_video=str(clip.id))
    assert no_resolution["resolution"] == "720p"  # the model's nearest to the clip's 480p, which it does not make
    assert quote["aspect_ratio"] == "9:16" and [r["id"] for r in quote["reference_videos"]] == [str(clip.id)]
    assert quote["price_credits"] == price_credits(SEEDANCE, resolution="720p", aspect="9:16", seconds=4, sound=True,
                                                   reference_seconds=5.0)
    started = await tools_videos.generate_video(confirmation_token=quote["confirmation_token"])
    row = db.get(VideoGeneration, uuid.UUID(started["generation_id"]))
    assert row.continue_ref["id"] == str(clip.id) and row.aspect == "9:16"
    assert row.price_credits == quote["price_credits"]


async def test_a_grok_continuation_starts_on_its_last_frame_and_takes_no_start_image(db, writer, provider, r2):
    clip, photo = _clip(db, r2, writer), _file(db, r2, writer)
    ask = dict(ASK, model=GROK.id, duration=1, aspect_ratio="1:1")
    own = await tools_videos.generate_video(**{k: v for k, v in ask.items() if k != "resolution"},
                                            continue_video=str(clip.id))
    assert own["resolution"] == "480p"  # the clip's own (QA of: it defaulted to 720p)
    quote = await tools_videos.generate_video(**ask, continue_video=str(clip.id))
    assert quote["continues_by"] == "frame" and quote["aspect_ratio"] == "9:16" and "reference_videos" not in quote
    assert quote["price_credits"] == price_credits(GROK, resolution="720p", aspect="9:16", seconds=1, sound=True,
                                                   photos=1)
    started = await tools_videos.generate_video(confirmation_token=quote["confirmation_token"])
    row = db.get(VideoGeneration, uuid.UUID(started["generation_id"]))
    assert row.price_credits == quote["price_credits"] and row.continue_ref["id"] == str(clip.id)
    with pytest.raises(ToolError) as raised:
        await tools_videos.generate_video(**ask, continue_video=str(clip.id), start_image=str(photo.id))
    assert error(raised)["code"] == "continue_with_start_frame"
    with pytest.raises(ToolError) as raised:
        await tools_videos.generate_video(**ask, continue_video=str(uuid.uuid4()))
    assert error(raised)["code"] == "reference_unavailable"


async def test_rest_quote_takes_continue_video(fastapi_app, db, fake_redis, provider, r2):
    user = make_user(db)
    make_credit_purchase(db, user, credits=1000)
    clip = _clip(db, r2, user)
    _, key = api_keys.create_key(db, user, name="t049", scopes=[])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(fastapi_app), base_url="http://test") as client:
        quote = await client.post("/api/v1/videos/quote", headers={"Authorization": f"Bearer {key}"},
                                  json={**ASK, "continue_video": str(clip.id)})
    assert quote.status_code == 200, quote.text
    assert quote.json()["continue_video"] == str(clip.id) and quote.json()["continues_by"] == "reference"


async def test_a_clip_past_15_s_is_quoted_and_started_from_its_last_15_s(db, writer, provider, r2):
    """MCP and API v1 refused a 20 s clip's continuation (reference_too_long) that the web
    takes as its last 15 s; now the quote prices 15 s and the start's re-check and charge match it."""
    clip = _clip(db, r2, writer, seconds=20.0)
    quote = await tools_videos.generate_video(**ASK, continue_video=str(clip.id))
    assert quote["reference_videos"] == [{"kind": "library", "id": str(clip.id), "seconds": 15.0, "start": 5.0}]
    assert quote["price_credits"] == price_credits(SEEDANCE, resolution="720p", aspect="9:16", seconds=4, sound=True,
                                                   reference_seconds=15)
    started = await tools_videos.generate_video(confirmation_token=quote["confirmation_token"])
    row = db.get(VideoGeneration, uuid.UUID(started["generation_id"]))
    assert row.price_credits == quote["price_credits"]
    assert row.reference_videos == [{"kind": "library", "id": str(clip.id), "seconds": 15.0, "start": 5.0}]


async def test_a_continuation_with_no_words_is_refused_at_the_quote(db, writer, provider, r2):
    """A Grok continuation with no prompt was quoted, then its start refused
    prompt_required with the token spent."""
    clip = _clip(db, r2, writer)
    with pytest.raises(ToolError) as raised:
        await tools_videos.generate_video(**dict(ASK, model=GROK.id, duration=1, prompt=""),
                                          continue_video=str(clip.id))
    assert error(raised)["code"] == "prompt_required"


async def test_a_token_for_one_clip_sent_with_another_continue_video_is_refused(db, writer, provider, r2):
    """A token for clip A started with continue_video=B silently continued A; now the
    mismatch is refused before the token is spent, and the same id (or none) still starts it."""
    a, b = _clip(db, r2, writer), _clip(db, r2, writer)
    quote = await tools_videos.generate_video(**ASK, continue_video=str(a.id))
    with pytest.raises(ToolError) as raised:
        await tools_videos.generate_video(continue_video=str(b.id), confirmation_token=quote["confirmation_token"])
    assert error(raised)["code"] == "confirmation_mismatch"
    fresh = await tools_videos.generate_video(**ASK)
    with pytest.raises(ToolError) as raised:
        await tools_videos.generate_video(continue_video=str(a.id), confirmation_token=fresh["confirmation_token"])
    assert error(raised)["code"] == "confirmation_mismatch"
    started = await tools_videos.generate_video(continue_video=str(a.id), confirmation_token=quote["confirmation_token"])
    row = db.get(VideoGeneration, uuid.UUID(started["generation_id"]))
    assert row.continue_ref["id"] == str(a.id)
    # A replay after the record is gone reads the row's continue_ref: the other clip is still refused.
    with pytest.raises(ToolError) as raised:
        await tools_videos.generate_video(continue_video=str(b.id), confirmation_token=quote["confirmation_token"])
    assert error(raised)["code"] == "confirmation_mismatch"


async def test_the_quote_shows_the_voice_a_seedance_continuation_keeps(db, writer, provider, r2):
    """(minor): the start carried part 1's voice onto a Seedance continuation unasked, the quote's
    reference_audio did not show it; now both carry it, at the same price, and the start sends that set."""
    clip, voice = _clip(db, r2, writer), _file(db, r2, writer, "audio", seconds=5.0)
    made = VideoGeneration(user_id=writer.id, model=SEEDANCE.id, prompt="part 1", aspect="9:16", duration_s=4,
                           resolution="720p", sound=True, target="library", status="succeeded", asset_id=clip.id,
                           price_credits=1, idempotency_key=uuid.uuid4(), reference_audios=[{"kind": "library", "id": str(voice.id), "seconds": 5.0}])
    db.add(made)
    db.commit()
    quote = await tools_videos.generate_video(**ASK, continue_video=str(clip.id))
    assert quote["reference_audio"] == [str(voice.id)]
    assert quote["price_credits"] == price_credits(SEEDANCE, resolution="720p", aspect="9:16", seconds=4, sound=True,
                                                   reference_seconds=5.0)
    started = await tools_videos.generate_video(confirmation_token=quote["confirmation_token"])
    row = db.get(VideoGeneration, uuid.UUID(started["generation_id"]))
    assert [a["id"] for a in row.reference_audios] == [str(voice.id)] and row.price_credits == quote["price_credits"]


async def test_a_happywan_continuation_goes_without_the_sample(db, writer, provider, r2):
    """HappyWan extends by its own task, which takes the clip alone: part 1's sample beside it started the scene over,
    so neither the quote nor the start carries it."""
    clip, voice = _clip(db, r2, writer), _file(db, r2, writer, "audio", seconds=5.0)
    db.add(VideoGeneration(user_id=writer.id, model="alibaba/happywan", prompt="part 1", aspect="9:16", duration_s=4,
                           resolution="720p", sound=True, target="library", status="succeeded", asset_id=clip.id,
                           price_credits=1, idempotency_key=uuid.uuid4(),
                           reference_audios=[{"kind": "library", "id": str(voice.id), "seconds": 5.0}]))
    db.commit()
    quote = await tools_videos.generate_video(**{**ASK, "model": "alibaba/happywan"}, continue_video=str(clip.id))
    assert not quote.get("reference_audio")
    started = await tools_videos.generate_video(confirmation_token=quote["confirmation_token"])
    row = db.get(VideoGeneration, uuid.UUID(started["generation_id"]))
    assert row.model == "alibaba/happywan" and row.continue_ref["id"] == str(clip.id) and not row.reference_audios
