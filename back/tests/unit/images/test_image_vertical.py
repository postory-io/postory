"""A 9:16 (full-screen vertical) image is drawn when asked, on every surface; a carousel keeps its
network's slide shape (a feed crops a 9:16 slide)."""

from app.agents.graph.pipeline import carousel
from app.agents.graph.pipeline.carousel_draw import deck_aspect
from app.agents.graph.pipeline.image_offer_card import ASPECTS as CARD_ASPECTS, card_shape
from app.agents.graph.pipeline.image_planner import PlannedImage
from app.agents.graph.pipeline.plan_actions import clean_aspect
import pytest

from app import edition
from app.services.images.generate import request_body
from app.services.images.models import API_IMAGE_MODELS, ASPECTS


def test_every_surface_offers_9x16():
    assert "9:16" in ASPECTS and set(CARD_ASPECTS) == set(ASPECTS)
    assert clean_aspect("9:16") == "9:16"
    assert PlannedImage(prompt="a phone wallpaper", aspect="9:16", skill_aspect="9:16").aspect == "9:16"
    assert card_shape("9:16", None, has_refs=False) == "9:16"


def test_each_model_gets_9x16():
    for model in API_IMAGE_MODELS.values():
        assert "9:16" in model.match_aspects, model.id
        body = request_body("a city at night", model, "9:16")
        if model.aspect_via == "image_config":
            assert body["image_config"]["aspect_ratio"] == "9:16"
        else:
            assert "Aspect ratio: 9:16." in body["messages"][0]["content"]


@pytest.mark.skipif(not edition.CLOUD, reason="the OpenAI stand-in is the cloud's")
def test_the_openai_stand_in_draws_9x16():
    from app.services.llm.openrouter_standin import openai_size

    w, h = (int(x) for x in openai_size("9:16", 1024).split("x"))
    assert h > w and abs(w / h - 9 / 16) < 0.03


def test_carousel_keeps_its_network_shape():
    assert deck_aspect({"image_aspect": "9:16"}, "x") == carousel.slide_aspect("x")
    assert deck_aspect({"image_aspect": "1:1"}, "x") == "1:1"
