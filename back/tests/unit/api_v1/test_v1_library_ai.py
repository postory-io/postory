"""An AI file in the library listing carries what made it (the web preview's facts): the model
it is made with now, the user's words, the settings, the skills they picked and each input — its library
``asset_id`` while it lives — so an AI app can make it again. Over ``GET /api/v1/media-library`` and MCP's
``list_media_library`` (one operation)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest

from app.models.image_generation import ImageGeneration
from app.models.video_generation import VideoGeneration
from app.services import api_keys
from tests.factories import make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._media_support import make_asset, store  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db


def _library(db, store):  # noqa: F811
    user = make_user(db)
    made = make_asset(db, user, store, name="made.mp4", media_type="video", source="ai", age_s=1)
    start = make_asset(db, user, store, name="start.png", age_s=5)
    gone = make_asset(db, user, store, name="end.png", age_s=6, deleted=True)
    picture = make_asset(db, user, store, name="drawn.png", source="ai")
    db.add(VideoGeneration(
        id=uuid.uuid4(), user_id=user.id, status="succeeded", model="google/veo-3.1-fast", prompt="A cat jumps",
        sent_prompt="One shot: a cat jumps", aspect="9:16", duration_s=8, resolution="720p", sound=True,
        target="library", price_credits=Decimal("30"), idempotency_key=uuid.uuid4(),
        asset_id=made.id, start_ref={"kind": "library", "id": str(start.id)},
        end_ref={"kind": "library", "id": str(gone.id)},
        skills=[{"id": str(uuid.uuid4()), "slug": "noir", "name": "Noir"},
                {"id": str(uuid.uuid4()), "slug": "picked", "name": "Picked", "auto": True}],
    ))
    db.add(ImageGeneration(
        id=uuid.uuid4(), user_id=user.id, prompt="A red bike", model="google/gemini-nano-banana-3", aspect="1:1",
        resolution="1K", status="succeeded", price_credits=Decimal("6"), idempotency_key=uuid.uuid4(),
        asset_id=picture.id, references=[],
    ))
    db.commit()
    return user, made, start, gone, picture


def _check(items, made, start, gone, picture):
    by_id = {i["id"]: i for i in items}
    video = by_id[str(made.id)]["ai"]
    assert video == {
        "kind": "video", "model": "x-ai/grok-imagine-video-1.5-lite", "model_name": "Veo 3.1 Fast", "prompt": "A cat jumps",
        "sent_prompt": "One shot: a cat jumps", "aspect": "9:16", "duration_s": 8,
        "resolution": "720p", "sound": True, "skills": ["noir"],
        "inputs": [
            {"role": "start", "kind": "library", "id": str(start.id), "type": "image", "asset_id": str(start.id),
             "available": True},
            {"role": "end", "kind": "library", "id": str(gone.id), "type": "image", "available": False},
        ],
    }
    image = by_id[str(picture.id)]["ai"]
    assert image["kind"] == "image" and image["prompt"] == "A red bike" and "inputs" not in image
    assert "ai" not in by_id[str(start.id)]  # an upload carries none


async def test_the_api_listing_says_what_made_an_ai_file(fastapi_app, db, fake_redis, store):  # noqa: F811
    user, made, start, gone, picture = _library(db, store)
    _, key = api_keys.create_key(db, user, name="library", scopes=[])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(fastapi_app), base_url="http://test") as client:
        listed = await client.get("/api/v1/media-library", headers={"Authorization": f"Bearer {key}"})
    assert listed.status_code == 200, listed.text
    _check(listed.json()["items"], made, start, gone, picture)


async def test_mcp_listing_says_what_made_an_ai_file(db, fake_redis, store, monkeypatch):  # noqa: F811
    from app.mcp.tools_media_library import list_media_library

    user, made, start, gone, picture = _library(db, store)
    as_caller(monkeypatch, db, user)
    _check((await list_media_library())["items"], made, start, gone, picture)


def test_a_changed_video_says_its_words_and_changer_but_no_one_remakes_it(db, store):  # noqa: F811
    # The Media preview shows what a change was asked and with which model; nothing makes it again.
    from app.services import media_ai_inputs

    user = make_user(db)
    clip = make_asset(db, user, store, name="clip.mp4", media_type="video", age_s=5)
    changed = make_asset(db, user, store, name="changed.mp4", media_type="video", source="ai")
    db.add(VideoGeneration(
        id=uuid.uuid4(), user_id=user.id, status="succeeded", model="black-forest-labs/flux-video-edit",
        prompt="Make the boat red", sent_prompt="Make the boat red", aspect="9:16", duration_s=3, resolution="480p",
        sound=True, target="library", price_credits=Decimal("14"), idempotency_key=uuid.uuid4(), asset_id=changed.id,
        reference_videos=[{"kind": "library", "id": str(clip.id), "seconds": 3.0, "width": 480, "height": 832}],
    ))
    db.commit()
    detail = media_ai_inputs.ai_detail(db, user.id, changed.id)
    assert detail["model_name"] == "FLUX Video Edit" and detail["prompt"] == "Make the boat red"
    assert detail["current_model_id"] is None
    assert [(i["role"], i["asset_id"]) for i in detail["inputs"]] == [("reference", clip.id)]
    assert media_ai_inputs.for_agents(detail) is None


def test_a_pages_details_are_the_single_ones_in_one_query_a_kind(db, store):  # noqa: F811
    from app.services import media_ai_inputs
    from app.services.videos.models import EDIT_MODEL
    from tests.support.assertions import count_queries

    user, made, _start, _gone, picture = _library(db, store)
    edited = make_asset(db, user, store, name="edited.mp4", media_type="video", source="ai")
    db.add(VideoGeneration(
        id=uuid.uuid4(), user_id=user.id, status="succeeded", model=EDIT_MODEL, prompt="Trim it", aspect="9:16", duration_s=3,
        resolution="720p", sound=True, target="library", price_credits=Decimal("1"), idempotency_key=uuid.uuid4(),
        asset_id=edited.id,
    ))
    # A twin linked to the same file later: the first generation made it.
    db.add(ImageGeneration(
        id=uuid.uuid4(), user_id=user.id, prompt="A later twin", model="google/gemini-nano-banana-3", aspect="1:1",
        resolution="1K", status="succeeded", price_credits=Decimal("6"), idempotency_key=uuid.uuid4(),
        asset_id=picture.id, references=[], created_at=datetime.now(timezone.utc) + timedelta(minutes=5),
    ))
    more = [make_asset(db, user, store, name=f"more-{i}.png", source="ai") for i in range(3)]
    for asset in more:
        db.add(ImageGeneration(
            id=uuid.uuid4(), user_id=user.id, prompt=asset.file_name, model="google/gemini-nano-banana-3", aspect="1:1",
            resolution="1K", status="succeeded", price_credits=Decimal("6"), idempotency_key=uuid.uuid4(),
            asset_id=asset.id, references=[],
        ))
    db.commit()
    ids = [made.id, picture.id, edited.id, *(asset.id for asset in more)]
    single = {i: media_ai_inputs.ai_detail(db, user.id, i) for i in ids}
    assert single[edited.id] is None and single[picture.id]["prompt"] == "A red bike"

    with count_queries(db) as queries:
        page = media_ai_inputs.ai_details(db, user.id, ids)

    assert page == {i: detail for i, detail in single.items() if detail is not None}
    assert len(queries.matching("_generations")) == 2, queries.report()
