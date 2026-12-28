"""A video model is one card: a card added to the registry reaches the dialog's
catalogue, the chat's model names, the director's models part, the chosen-model block of a turn and the choice check
with no other edit — and every card says what the rest of the code reads from it. No network, no model."""

from __future__ import annotations

import dataclasses
import datetime

import pytest

from app.services.videos import model_facts, models
from app.services.videos.catalog import registry, seedance_2_6

pytestmark = pytest.mark.unit

NEW = "acme/test-video-1"


@pytest.fixture()
def new_card(monkeypatch):
    card = dataclasses.replace(seedance_2_6.CARD, id=NEW, label="Acme Test Video", chat_key="acme-test",
                               short_label="Acme", family="Acme", maker="bytedance", roles=(),
                               notes=(("2026-12-27", "Acme moves slowly: ask for one motion."),))
    monkeypatch.setitem(registry.GENERATORS, NEW, card)
    return card


def test_a_new_card_reaches_every_surface(new_card):
    from app.agents.graph.agent_v2.video_adapters import model_id, model_names

    assert NEW in [m["id"] for m in models.catalogue()["models"]]
    assert model_names()["acme-test"] == NEW and model_id("acme-test") == NEW
    from app.services import video_director
    director = {p["key"]: p["text"] for p in video_director.parts()}
    assert "Acme Test Video" in director["models"] and "Acme moves slowly" in director["acme"]
    chosen = model_facts.chosen_block(NEW)
    assert "Acme Test Video" in chosen and "Acme moves slowly" in chosen
    assert models.validate_choice(NEW, aspect="9:16", seconds=5, resolution="720p", sound=True) is new_card
    assert new_card in registry.models_taking("reference_video")


def test_every_card_is_complete_and_the_lineup_whole():
    for m in (*registry.GENERATORS.values(), *registry.SUBSCRIPTION_MODELS.values()):
        assert m.chat_key and m.short_label and m.family and m.maker and m.notes, m.id
        for day, _fact in m.notes:  # a fact with no day cannot be told stale
            datetime.date.fromisoformat(day)
        assert m.prompt_format in ("blocks", "paragraph") and m.prompt_max > 0, m.id
        if m.continues_by == "reference":
            assert m.takes_reference_video, m.id
        for res in m.resolutions:  # a price for every choice the dialog offers
            assert models.price_credits(m, resolution=res, aspect=m.aspects[0], seconds=m.durations[0],
                                        sound=True) >= 0, (m.id, res)
    assert [m.id for m in registry.GENERATORS.values() if "people" in m.roles] == [registry.model_for("people").id]
    assert registry.DEFAULT_MODEL in registry.GENERATORS
    assert registry.DEFAULT_UPSCALER in registry.UPSCALERS and registry.DEFAULT_CHANGER in registry.CHANGERS
    for old, (label, stand_in) in registry.RETIRED.items():
        assert label and old not in registry.GENERATORS and (
            stand_in in registry.GENERATORS or stand_in in registry.UPSCALERS
            or stand_in in {u.id for u in registry.UPSCALERS.values()}), old
