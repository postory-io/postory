"""The AI video models: prices per model (the Seedance token formula,
per-second rates, Grok's image fee), the shown price and the charge's cap, the choice's
refusal codes and the catalogue the dialog reads. No network, no model."""

from __future__ import annotations

import math
from decimal import Decimal

import pytest

from app.services.videos import models
from app.services.videos.models import (
    VIDEO_MODELS,
    VideoChoiceError,
    catalogue,
    credits_for,
    estimate_usd,
    get_model,
    price_credits,
    validate_choice,
)

SEEDANCE = VIDEO_MODELS["bytedance/seedance-2.6"]
FLASH = VIDEO_MODELS["bytedance/seedance-2.6-flash"]
HAPPYWAN = VIDEO_MODELS["alibaba/happywan"]
GROK = VIDEO_MODELS["x-ai/grok-imagine-video-1.5-lite"]


def shown(usd: Decimal) -> int:
    return math.ceil(Decimal("1.5") * usd * 100)


def test_the_models_and_the_default():
    """Seedance 2.6 (in 2.5's place), 2.6 Flash (in 2.5 Draft's), HappyWan (the
    default, a UGC video's model) and Grok Imagine Lite; Seedance 2.5 Flash taken off."""
    assert list(VIDEO_MODELS) == [
        "bytedance/seedance-2.6", "bytedance/seedance-2.6-flash",
        "alibaba/happywan", "x-ai/grok-imagine-video-1.5-lite",
    ]
    assert models.DEFAULT_MODEL == HAPPYWAN.id == models.model_for("ugc").id and models.DEFAULT_ASPECT == "9:16"
    assert (GROK.default_resolution, GROK.default_duration, GROK.default_aspect) == ("720p", 4, "9:16")
    # Seedance is offered to check in a chat before it starts (expensive); Grok starts at once.
    assert [m.id for m in VIDEO_MODELS.values() if m.confirm_first] == [SEEDANCE.id, FLASH.id, HAPPYWAN.id]
    assert models.ASPECTS == ("9:16", "1:1", "16:9")
    assert models.UI_DURATIONS == (3, 4, 5, 6, 8, 10, 15, 20, 30, 45)
    assert models.PROMPT_MAX == 2000
    assert get_model("nope") is None and get_model(None) is None and get_model(GROK.id) is GROK


def test_rows_match_the_plan_table():
    assert (SEEDANCE.resolutions, SEEDANCE.durations[0], SEEDANCE.durations[-1]) == (("720p", "1080p"), 4, 30)
    assert GROK.durations == tuple(range(1, 16)) and GROK.frames == ("first_frame",)
    assert GROK.default_resolution == "720p" and GROK.sound == "optional" and GROK.people_ok
    assert not SEEDANCE.people_ok
    assert SEEDANCE.frames == ("first_frame", "last_frame") and SEEDANCE.sound == "optional"
    assert "long" in SEEDANCE.badges and "people" not in SEEDANCE.badges and "end_frame" not in GROK.badges
    assert HAPPYWAN.default_duration == 4 and HAPPYWAN.default_resolution == "480p"  # 480p:; 4 s: the trial
    assert all(m.published for m in VIDEO_MODELS.values())


def test_the_catalogue_sends_each_models_real_frame_size_and_never_a_guess():
    """The window's size under a resolution is the catalogue's: Seedance's from its token table (the price's),
    the per-second rows' as measured; a choice nobody measured has none."""
    entries = {m["id"]: m for m in catalogue()["models"]}
    assert entries[FLASH.id]["sizes"]["720p"]["9:16"] == [720, 1280]
    assert entries["bytedance/seedance-2.6"]["sizes"]["1080p"]["16:9"] == [1920, 1080]
    grok = entries["x-ai/grok-imagine-video-1.5-lite"]["sizes"]
    assert grok == {"480p": {"9:16": [480, 848], "1:1": [480, 480]}, "720p": {"9:16": [720, 1280]}}
    for model in VIDEO_MODELS.values():  # only choices the model takes
        assert set(model.sizes) <= {(r, a) for r in model.resolutions for a in model.aspects}


def test_a_frame_never_goes_with_references():
    """Seedance drops references beside a frame, so the pair is refused before anything is paid."""
    models.validate_frames_and_references((), videos=2, photos=3)
    models.validate_frames_and_references(("first_frame",))
    for kwargs in ({"videos": 1}, {"photos": 1}, {"videos": 1, "photos": 1}):
        with pytest.raises(VideoChoiceError) as refused:
            models.validate_frames_and_references(("first_frame",), **kwargs)
        assert refused.value.code == "frame_with_references"
    with pytest.raises(VideoChoiceError):
        models.validate_frames_and_references(("last_frame",), photos=1)


def test_the_references_are_named_as_the_model_names_them():
    """HappyWan reads "Image 1", our prompts say "reference photo 1": one line ties them, from the counts alone."""
    legend = models.reference_legend(HAPPYWAN, photos=2, videos=1, audios=1)
    assert legend.startswith("References: Image 1 is reference photo 1, Image 2 is reference photo 2, Video 1 is "
                             "reference video 1, Audio 1 is reference audio 1. ")
    assert legend.endswith(HAPPYWAN.prompt_lead)
    assert models.reference_legend(HAPPYWAN) == HAPPYWAN.prompt_lead
    assert models.reference_legend(SEEDANCE, photos=2, audios=1) == "" == models.reference_legend(GROK)


@pytest.mark.parametrize("kwargs, code", [
    ({"model": "nope"}, "model_unknown"),
    ({"model": None}, "model_unknown"),
    ({"aspect": "4:5"}, "aspect_not_supported"),
    ({"seconds": 3}, "duration_not_supported"),  # Seedance starts at 4
    ({"seconds": 31}, "duration_not_supported"),
    ({"model": GROK.id, "seconds": 16}, "duration_not_supported"),
    ({"seconds": True}, "duration_not_supported"),
    ({"model": FLASH.id, "resolution": "480p"}, "resolution_not_supported"),
    ({"model": "bytedance/seedance-2.5-draft"}, "model_retired"),
    ({"model": "google/veo-3.1-lite"}, "model_retired"),
    ({"model": "bytedance/seedance-2.0-fast"}, "model_retired"),
    ({"model": "bytedance/seedance-2.5-flash"}, "model_retired"),
    ({"model": GROK.id, "frames": ["first_frame", "last_frame"]}, "frame_not_supported"),
    ({"frames": ["first_frame", "first_frame"]}, "frame_not_supported"),
    ({"frames": ["middle"]}, "frame_not_supported"),
])
def test_validate_choice_codes(kwargs, code):
    choice = {"model": SEEDANCE.id, "aspect": "9:16", "seconds": 5, "resolution": "720p", "sound": True, "frames": ()}
    choice.update(kwargs)
    model = choice.pop("model")
    with pytest.raises(VideoChoiceError) as err:
        validate_choice(model, **choice)
    assert err.value.code == code


def test_validate_choice_accepts_what_each_model_takes():
    assert validate_choice(SEEDANCE.id, aspect="1:1", seconds=30, resolution="720p", sound=True,
                           frames=["first_frame", "last_frame"]) is SEEDANCE
    assert validate_choice(SEEDANCE, aspect="16:9", seconds=8, resolution="1080p", sound=False,
                           frames=["last_frame"]) is SEEDANCE
    assert validate_choice(GROK.id, aspect="9:16", seconds=1, resolution="1080p", sound=True,
                           frames=["first_frame"]) is GROK


def test_retired_models_keep_their_name_and_are_refused_with_the_replacement():
    """Seedance 2.0 Fast, Veo, Seedance 2.5 Flash and 2.5 dropped. An old clip keeps its name; a request naming one is
    refused ``model_retired`` with the replacement, never made silently on another model at another price."""
    from app.agents.graph.agent_v2.video_adapters import model_id

    for old, new in (("google/veo-3.1-fast", GROK.id), ("google/veo-3.1-lite", GROK.id),
                     ("bytedance/seedance-2.0-fast", HAPPYWAN.id), ("bytedance/seedance-2.5-flash", HAPPYWAN.id),
                     ("bytedance/seedance-2.5", SEEDANCE.id), ("bytedance/seedance-2.5-draft", FLASH.id)):
        assert old not in VIDEO_MODELS and old not in [m["id"] for m in catalogue()["models"]]
        assert get_model(old) is None
        with pytest.raises(VideoChoiceError) as refused:
            validate_choice(old, aspect="9:16", seconds=6, resolution="720p", sound=False)
        assert (refused.value.code, refused.value.replacement) == ("model_retired", new)
    assert models.model_label("google/veo-3.1-fast") == "Veo 3.1 Fast"
    assert models.model_label("bytedance/seedance-2.0-fast") == "Seedance 2.0 Fast"
    assert models.model_label("bytedance/seedance-2.5-flash") == "Seedance 2.5 Flash"
    assert models.model_label("bytedance/seedance-2.5") == "Seedance 2.5"
    assert models.model_label("nope") is None
    # The chat's old name reads as the old id, so its request is refused with the replacement.
    assert model_id("seedance 2.5 flash") == "bytedance/seedance-2.5-flash"
    assert model_id("seedance 2.5 draft") == "bytedance/seedance-2.5-draft"
    assert model_id("seedance 2.5") == "bytedance/seedance-2.5"
    assert model_id("veo fast") == "google/veo-3.1-fast" and model_id("nope") == ""


def test_each_summary_says_when_to_pick_it():
    assert {m.id: m.summary for m in VIDEO_MODELS.values()} == {
        SEEDANCE.id: "Best quality: ads, cinematic shots, complex motion, up to 30 s. No real people in photos.",
        GROK.id: "Real people from their photo, and the cheapest quick clip: up to 15 s.",
        FLASH.id: "Seedance 2.6 for less than half the price and faster, up to 30 s; small print can blur. "
                  "No real people in photos.",
        HAPPYWAN.id: "Real people from their own photo, beside your product, place and voice. Up to 45 s in one take. "
                     "Slower: about 4 minutes for a short clip, up to 30 for a long 1080p one; small print can blur.",
    }
    assert max(SEEDANCE.durations) == 30
    assert max(GROK.durations) == 15 and not SEEDANCE.people_ok and GROK.people_ok


def test_expected_seconds_fits_our_measured_runs():
    """``expected_seconds`` against our own runs (created -> finished, succeeded)."""
    from app.services.videos.models import expected_seconds

    for d in (1, 2, 3, 4):  # Grok Imagine Lite 480p/720p 1-4 s: 37-42 s (min 34, max 42)
        assert 34 <= expected_seconds(GROK.id, d, "720p") <= 42
        assert expected_seconds(GROK.id, d, "480p") == expected_seconds(GROK.id, d, "720p")
    # Seedance 2.6, 720p 12 s 325 s; a heavier frame longer; Flash 720p 12 s 68 s; a new model a guess.
    assert expected_seconds(SEEDANCE.id, 12, "720p") == 326 and expected_seconds(SEEDANCE.id, 4, "720p") == 202
    assert 60 <= expected_seconds(FLASH.id, 12, "720p") <= 76 and 120 <= expected_seconds(FLASH.id, 4, "1080p") <= 140
    assert expected_seconds(SEEDANCE.id, 4, "1080p") >= 148
    assert expected_seconds("someone/new-model", 5, "720p") > 0


def test_every_paid_model_lets_the_user_turn_sound_off_at_the_same_price():
    from app.services.videos.models import GENERATORS

    for model in GENERATORS.values():
        assert model.sound_options == (True, False), model.id
        loud, quiet = (price_credits(model, resolution="720p", aspect="16:9", seconds=6, sound=on, photos=0)
                       for on in (True, False))
        assert quiet == loud, model.id


def test_a_15_s_seedance_part_is_taken_as_the_reference_it_continues():
    """A 15 s Seedance clip is stored 15.07 s; its continuation was refused
    reference_too_long. Seedance's 15 s cap holds past the slack."""
    import pytest as _pytest

    from app.services.videos.models import VideoChoiceError, get_model, validate_references

    seedance = get_model("bytedance/seedance-2.6")
    validate_references(seedance, [15.072])
    with _pytest.raises(VideoChoiceError):
        validate_references(seedance, [15.3])


def test_happywans_longest_clip_is_waited_for():
    """A clip given up on is billed all the same: 45 s at 1080p fits inside its own wait, and every later line."""
    from datetime import timedelta
    from types import SimpleNamespace

    from app.services.plan_limits.generation_holds import VIDEO_STALE_AFTER
    from app.services.videos import pipeline, recovery
    from app.services.videos.models import expected_seconds

    row = SimpleNamespace(stored_asset_id=None, model=HAPPYWAN.id, duration_s=45, resolution="1080p")
    wait = recovery.poll_deadline(row)
    assert expected_seconds(HAPPYWAN, 45, "1080p") * 1.5 < wait.total_seconds()
    assert wait < pipeline.POLL_DEADLINE < VIDEO_STALE_AFTER
    row.model, row.duration_s = SEEDANCE.id, 30
    assert expected_seconds(SEEDANCE, 30, "1080p") * 1.5 < recovery.poll_deadline(row).total_seconds()
    row.model, row.duration_s = GROK.id, 15
    assert recovery.poll_deadline(row) <= timedelta(minutes=20)
