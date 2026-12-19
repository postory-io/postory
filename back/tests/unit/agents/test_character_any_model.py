"""A character is drawn on any image model and from a person's photo ("…");
one Seedance would refuse as a real person is named as such."""

import pytest

from app.agents.graph.agent_v2.elements_index import ELEMENTS_KEY, elements_block
from app.agents.graph.pipeline.image_offer_card import build_card, chat_photo_refs
from app.agents.graph.pipeline.image_run import reply_line
from app.agents.shared.constants import TURN_IMAGE_DEFAULTS_KEY
from app.services.chat_attachments.registry import REGISTRY_KEY
from app.services.videos.model_facts import seedance_takes

NANO = "google/gemini-nano-banana-3"
SEEDREAM = "bytedance-seed/seedream-5-5"


def _state(**extra) -> dict:
    return {"_active_skills": [{"id": "s1", "slug": "create-character", "kind": "image", "name": "c", "instructions": "x"}],
            "posts": [], **extra}


def test_a_character_takes_the_settings_model():
    assert build_card("a young woman", None, state=_state(**{TURN_IMAGE_DEFAULTS_KEY: {"model": NANO}}))["model"] == NANO


def test_a_character_is_drawn_from_a_sent_photo():
    photos = [{"n": 1, "id": "a", "url": "u1", "mime": "image/jpeg"},
              {"n": 2, "id": "b", "url": "u2", "mime": "image/png", "generated": True}]
    refs, lines = chat_photo_refs(_state(**{REGISTRY_KEY: photos}), [1, 2])
    assert [r["n"] for r in refs] == [1, 2] and not lines


@pytest.mark.parametrize("model, references, taken", [
    (SEEDREAM, [], True), (SEEDREAM, None, True), (SEEDREAM, [{"kind": "chat_photo", "id": "a"}], False), (NANO, [], False),
])
def test_seedance_takes_only_seedreams_from_words(model, references, taken):
    assert seedance_takes(model, references) is taken


def test_the_reply_names_the_video_model_before_the_save_offer():
    card = {"kind": "image", "photo_n": 1, "save_as": "character", "not_for_seedance": True,
            "generation": {"status": "succeeded"}}
    line = reply_line(card)
    assert "make their videos with HappyWan" in line and line.endswith("in later images and videos?")
    assert "HappyWan" not in reply_line({**card, "not_for_seedance": False})
    assert "HappyWan" not in reply_line({**card, "generation": {"status": "failed", "error_code": "x"}})


def test_their_elements_mark_one_not_for_seedance():
    item = {"slug": "me", "name": "Me", "category": "character", "not_for_seedance": True}
    assert '@me = character "Me" [not for Seedance]' in elements_block({ELEMENTS_KEY: [item]})
