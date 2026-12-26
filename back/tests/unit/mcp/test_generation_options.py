"""``list_generation_options`` / ``GET /api/v1/generation-options``: what
``generate_post`` takes and costs, read from the catalogues the app itself uses; served on
both transports."""

from __future__ import annotations

import pytest

from app.mcp.tools_generation import list_generation_options
from app.plans import credit_costs
from app.services.chat_prices import message_credits, post_credits
from app.services.images.models import ASPECTS, DEFAULT_ASPECT, DEFAULT_MODEL, IMAGE_MODELS
from app.services import api_keys, reference
from tests.factories import make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp.test_skills_mcp import _call

pytestmark = pytest.mark.db


@pytest.fixture()
def owner(db, monkeypatch, fake_redis):
    user = make_user(db)
    reference._cache.clear()
    as_caller(monkeypatch, db, user)
    yield user
    reference._cache.clear()


async def test_it_answers_the_apps_own_catalogues_and_prices(db, owner):
    from app.mcp.generation_options import catalogue_options

    body = await list_generation_options()
    shared = catalogue_options(db)

    assert [{"slug": m["slug"], "name": m["name"]} for m in body["models"]] == shared["models"]
    assert all(m["credits"] == {"request": message_credits(m["slug"]), "post": post_credits(m["slug"])}
               for m in body["models"])
    for key in ("post_types", "languages", "max_chars"):
        assert body[key] == shared[key]
    assert body["default_model"] == reference.references_with_default(db)["default_model_slug"]
    costs = credit_costs()
    assert body["text_credits"] == {key: costs[key] for key in (
        "chat", "first_post", "more_post", "link", "web_search", "photo_read", "youtube_bands", "video_bands",
        "network_version")}
    image = body["image"]
    assert (image["default_model"], image["default_aspect"], image["aspects"]) == (
        DEFAULT_MODEL, DEFAULT_ASPECT, list(ASPECTS))
    assert [m["id"] for m in image["models"]] == list(IMAGE_MODELS)
    for row in image["models"]:
        model = IMAGE_MODELS[row["id"]]
        assert list(row["credits"]) == row["resolutions"] and row["default_resolution"] in row["resolutions"]
        for tier in row["resolutions"]:
            assert row["credits"][tier] == {
                "no_photos": model.price_credits_for(0, tier), "with_photos": model.price_credits_for(1, tier)}


async def test_rest_answers_the_same(fastapi_app, db, owner):
    _, key = api_keys.create_key(db, owner, name="script", scopes=[])

    answer = await _call(fastapi_app, "GET", "/api/v1/generation-options", key)

    assert answer.status_code == 200, answer.text
    body = await list_generation_options()
    assert {k: answer.json()[k] for k in ("models", "text_credits", "image")} == {
        k: body[k] for k in ("models", "text_credits", "image")}


def test_both_transports_serve_it():
    from app.api.routes.v1 import generations
    from app.mcp.registry import TOOL_MANIFEST

    assert {"list_generation_options", "generate_post", "get_generation"} <= set(TOOL_MANIFEST)
    assert [r.path for r in generations.build_router().routes] == [
        "/generation-options", "/generation-options/defaults", "/generations", "/generations/{generation_id}"]
