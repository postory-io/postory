"""A retired model or upscaler named on ``POST /api/v1/videos/quote`` / ``generate_video`` is refused with
``model_retired`` and its replacement, never a bare ``validation_failed``. No model call."""

from __future__ import annotations

import httpx
import pytest
from fastmcp.exceptions import ToolError

from app.mcp import tools_videos
from app.models.video_generation import VideoGeneration
from app.services import api_keys
from app.services.videos.catalog.registry import GENERATORS, RETIRED
from tests.factories import make_credit_purchase, make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._media_support import error

pytestmark = pytest.mark.db

GONE = {k: stand for k, (_n, stand) in RETIRED.items() if stand in GENERATORS}
ASK = dict(prompt="a cat dances", aspect_ratio="9:16", duration=4, resolution="480p")


async def test_rest_quote_refuses_a_retired_model_with_its_replacement(fastapi_app, db, fake_redis):
    user = make_user(db)
    make_credit_purchase(db, user, credits=200)
    _, key = api_keys.create_key(db, user, name="retired", scopes=[])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(fastapi_app), base_url="http://test") as client:
        for old, stand in GONE.items():
            answer = await client.post("/api/v1/videos/quote", headers={"Authorization": f"Bearer {key}"},
                                       json={**ASK, "model": old})
            assert answer.status_code == 422, answer.text
            body = answer.json()
            assert body["code"] == "model_retired", body
            assert stand in answer.text
    assert db.query(VideoGeneration).count() == 0


async def test_mcp_generate_video_refuses_a_retired_model(db, monkeypatch, fake_redis):
    user = make_user(db)
    make_credit_purchase(db, user, credits=200)
    as_caller(monkeypatch, db, user)
    old, stand = next(iter(GONE.items()))
    with pytest.raises(ToolError) as raised:
        await tools_videos.generate_video(**ASK, model=old)
    assert error(raised)["code"] == "model_retired"
    assert db.query(VideoGeneration).count() == 0
