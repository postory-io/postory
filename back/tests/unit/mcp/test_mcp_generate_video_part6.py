"""``generate_video`` with ``@slug`` elements: the quote freezes the whole set — the request's own, then
the elements' photos and videos — with who is who (``element_map``); the start re-resolves it and refuses
``quote_changed`` when an element's files changed since; else it starts with exactly that set. ``generate`` and the
prompt writer are stubbed; R2 is moto. No model call.
"""

from __future__ import annotations

import uuid

import pytest
from fastmcp.exceptions import ToolError

from app.mcp import tools_videos
from app.models.element import Element
from app.models.video_generation import VideoGeneration
from app.services import analytics
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._media_support import error
from tests.unit.mcp.test_mcp_generate_video_part3 import ASK, _file, provider, writer  # noqa: F401  (fixtures)

pytestmark = pytest.mark.db


async def test_the_quote_freezes_the_elements_photos_and_the_start_sends_them(db, writer, provider, r2, monkeypatch):
    sent = []
    monkeypatch.setattr(analytics, "capture", lambda **kw: sent.append(kw))
    own, mascot, cafe = _file(db, r2, writer), _file(db, r2, writer), _file(db, r2, writer)
    item = Element(user_id=writer.id, name="Mo", slug="mo", category="character", asset_ids=[str(mascot.id)])
    db.add_all([item, Element(user_id=writer.id, name="Cafe", slug="cafe", category="location",
                              asset_ids=[str(cafe.id)])])
    db.commit()
    quote = await tools_videos.generate_video(**dict(ASK, prompt="@mo walks into @cafe",
                                                     reference_images=[str(own.id)]))
    assert quote["reference_images"] == [str(own.id), str(mascot.id), str(cafe.id)]
    assert quote["element_map"] == [
        {"slug": "mo", "name": "Mo", "category": "character", "photos": [2], "videos": []},
        {"slug": "cafe", "name": "Cafe", "category": "location", "photos": [3], "videos": []},
    ]
    assert "left_out" not in quote

    # An element given another photo since the quote: another set, nothing started.
    extra = _file(db, r2, writer)
    item.asset_ids = [str(mascot.id), str(extra.id)]
    db.commit()
    with pytest.raises(ToolError) as raised:
        await tools_videos.generate_video(confirmation_token=quote["confirmation_token"])
    assert error(raised)["code"] == "quote_changed"
    assert db.query(VideoGeneration).count() == 0

    # Back as quoted: the same token starts with exactly the quoted set.
    item.asset_ids = [str(mascot.id)]
    db.commit()
    started = await tools_videos.generate_video(confirmation_token=quote["confirmation_token"])
    row = db.get(VideoGeneration, uuid.UUID(started["generation_id"]))
    assert [r["id"] for r in row.reference_photos] == quote["reference_images"]
    used = [s for s in sent if s.get("event") == "element_used"]
    assert sorted(s["properties"]["category"] for s in used) == ["character", "location"]
    assert {s["properties"]["surface"] for s in used} == {"mcp"}


async def test_on_a_model_without_references_the_quote_says_what_is_left_out(db, writer, provider, r2):
    mascot = _file(db, r2, writer)
    db.add(Element(user_id=writer.id, name="Mo", slug="mo", category="character", asset_ids=[str(mascot.id)]))
    db.commit()
    quote = await tools_videos.generate_video(prompt="@mo waves", model="x-ai/grok-imagine-video-1.5-lite",
                                              aspect_ratio="9:16", duration=4)
    assert "reference_images" not in quote
    assert quote["left_out"] == [{"slug": "mo", "name": "Mo", "kind": "photo", "count": 1, "reason": "model"}]
    assert quote["left_out_notes"] == ["Grok Imagine Lite doesn't take @mo's photos — Seedance or HappyWan does."]


async def test_a_finished_prompt_brings_its_elements_photos_and_names_them_in_the_words(db, writer, provider, r2):
    # The plugin's Video Director writes the whole prompt (``prompt_as_is``): its @element still brings the element's
    # photos, and the words sent name it by them, as the chat's finished prompt does (``element_refs.name_in_prompt``).
    mascot = _file(db, r2, writer)
    db.add(Element(user_id=writer.id, name="Mo", slug="mo", category="character", asset_ids=[str(mascot.id)]))
    db.commit()
    quote = await tools_videos.generate_video(**dict(ASK, prompt="Shot 1: @mo waves at the camera."),
                                              prompt_as_is=True)
    assert quote["reference_images"] == [str(mascot.id)]
    assert quote["element_map"][0]["slug"] == "mo"
    started = await tools_videos.generate_video(confirmation_token=quote["confirmation_token"])
    row = db.get(VideoGeneration, uuid.UUID(started["generation_id"]))
    assert [r["id"] for r in row.reference_photos] == [str(mascot.id)]
    assert row.prompt == "Shot 1: Mo (reference photo 1) waves at the camera."


def _sample(db, r2, user):
    from app.models.media_asset import MediaAsset
    from app.services import r2_storage

    asset_id = uuid.uuid4()
    key = f"{user.id}/library/{asset_id}.mp3"
    r2.put_object(Bucket=r2_storage.settings.r2_bucket_name, Key=key, Body=b"mp3")
    asset = MediaAsset(id=asset_id, user_id=user.id, r2_key=key, public_url=f"http://media/{key}", media_type="audio",
                       mime_type="audio/mpeg", file_size=3, file_name="maya.mp3", status="uploaded",
                       duration_seconds=6.0)
    db.add(asset)
    db.commit()
    return asset


async def test_a_voice_element_is_quoted_as_reference_audio_and_started_with_it(db, writer, provider, r2):
    """@maya-voice brings its sample beside @maya's photo; the start sends exactly it,
    and a voice given another sample since the quote starts nothing."""
    face, sample = _file(db, r2, writer), _sample(db, r2, writer)
    voice = Element(user_id=writer.id, name="Maya voice", slug="maya-voice", category="voice",
                    asset_ids=[str(sample.id)])
    db.add_all([Element(user_id=writer.id, name="Maya", slug="maya", category="character", asset_ids=[str(face.id)]),
                voice])
    db.commit()
    quote = await tools_videos.generate_video(**dict(ASK, prompt="@maya says hi in the voice of @maya-voice"))
    assert quote["reference_audio"] == [str(sample.id)] and quote["reference_images"] == [str(face.id)]
    assert quote["element_map"][1]["audios"] == [1]
    other = _sample(db, r2, writer)
    voice.asset_ids = [str(other.id)]
    db.commit()
    with pytest.raises(ToolError) as raised:
        await tools_videos.generate_video(confirmation_token=quote["confirmation_token"])
    assert error(raised)["code"] == "quote_changed"
    voice.asset_ids = [str(sample.id)]
    db.commit()
    started = await tools_videos.generate_video(confirmation_token=quote["confirmation_token"])
    row = db.get(VideoGeneration, uuid.UUID(started["generation_id"]))
    assert [(r["id"], r["seconds"]) for r in row.reference_audios] == [(str(sample.id), 6.0)]


async def test_a_voice_on_a_model_without_audio_is_said_never_sent(db, writer, provider, r2):
    sample = _sample(db, r2, writer)
    db.add(Element(user_id=writer.id, name="Maya voice", slug="maya-voice", category="voice",
                   asset_ids=[str(sample.id)]))
    db.commit()
    quote = await tools_videos.generate_video(prompt="she speaks in @maya-voice", model="x-ai/grok-imagine-video-1.5-lite",
                                              aspect_ratio="9:16", duration=4)
    assert "reference_audio" not in quote
    assert quote["left_out_notes"] == ["Grok Imagine Lite doesn't take @maya-voice's voice — Seedance or HappyWan does."]
