"""On the trial, what nobody picked must be something the trial makes.

2026-12-16: the default video (HappyWan 480p, 5 s) cost 38 credits against the trial's 30, and the default image model
drawn from a photo 11 against 8, so a trial's one video, and every image from a photo, was refused at the defaults.
"""

from __future__ import annotations

import pytest

from app.agents.shared.constants import TURN_TRIAL_LEFT_KEY
from app.plans import TRIAL_IMAGE_MAX_CREDITS, TRIAL_VIDEO_MAX_CREDITS
from app.services.images.models import DEFAULT_MODEL, IMAGE_MODELS, default_model_for
from app.services.plan_limits import trial_caps
from app.services.videos.models import DEFAULT_MODEL as DEFAULT_VIDEO, get_model, price_credits

TRIAL = {TURN_TRIAL_LEFT_KEY: {"images": 3, "videos": 1}}
PHOTO = {"kind": "chat_photo", "id": "11111111-1111-1111-1111-111111111111"}


@pytest.mark.parametrize("photos", [0, 1])
def test_the_default_video_fits_the_trial(photos):
    model = get_model(DEFAULT_VIDEO)
    for aspect in model.aspects:
        assert price_credits(model, resolution=model.default_resolution, aspect=aspect,
                             seconds=model.default_duration, sound=True, photos=photos) <= TRIAL_VIDEO_MAX_CREDITS


@pytest.mark.parametrize("photos", [0, 1, 3])
def test_an_image_nobody_picked_a_model_for_fits_the_trial(photos):
    model = default_model_for(None, photos, TRIAL_IMAGE_MAX_CREDITS)
    assert model.price_credits_for(photos, model.resolution_or_default(None).id) <= TRIAL_IMAGE_MAX_CREDITS
    assert default_model_for(None, photos).id == DEFAULT_MODEL  # off the trial nothing changes
    if photos == 0:
        assert model.id == DEFAULT_MODEL


def test_a_tier_no_model_draws_that_cheap_keeps_the_usual_one():
    assert default_model_for("4K", 0, TRIAL_IMAGE_MAX_CREDITS).id == default_model_for("4K").id


def test_the_chats_image_from_a_photo_fits_the_trial_and_a_picked_model_stays():
    from app.agents.graph.pipeline.image_offer_card import build_card
    from app.agents.shared.constants import TURN_IMAGE_DEFAULTS_KEY

    card = build_card("a lime", None, [PHOTO], state=dict(TRIAL))
    assert card["price_credits"] <= TRIAL_IMAGE_MAX_CREDITS
    assert build_card("a lime", None, [PHOTO], state={})["model"] == DEFAULT_MODEL
    picked = {**TRIAL, TURN_IMAGE_DEFAULTS_KEY: {"model": DEFAULT_MODEL}}
    assert build_card("a lime", None, [PHOTO], state=picked)["model"] == DEFAULT_MODEL


def test_a_carousels_slides_fit_the_trial():
    from app.agents.graph.pipeline.carousel_draw import _model

    model = IMAGE_MODELS[_model(dict(TRIAL))]
    assert model.tier_price(model.resolution_or_default(None), 1) <= TRIAL_IMAGE_MAX_CREDITS
    assert _model({}) == DEFAULT_MODEL


