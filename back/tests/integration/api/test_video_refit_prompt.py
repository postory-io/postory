"""An offer card's Edit changes a clip's references: ``POST /api/videos/refit-prompt`` checks the new
set as Generate would, tells the model what went, came and moved, and puts its edits into the prompt to the letter. The
model is stubbed.
"""

from __future__ import annotations

import pytest

from app.models.element import Element
from app.services.videos import prompt_refit
from tests.integration.api.test_video_chat import r2  # noqa: F401  (fixture)
from tests.integration.services.videos.test_video_skills_references import _video

pytestmark = pytest.mark.integration

FAST = "bytedance/seedance-2.6"
PROMPT = "[SCENE]\nMia (reference photo 2) walks in the Shop (reference photo 1).\n\n[END]\nShe smiles."


def _element(db, r2, user, slug, category, text="", media="image"):
    file = _video(db, r2, user, media_type=media)
    db.add(Element(user_id=user.id, name=slug.title(), slug=slug, category=category, text=text,
                   asset_ids=[str(file.id)], order=0))
    db.commit()
    return {"kind": "library", "id": str(file.id)}


def test_a_swapped_place_is_named_to_the_model_and_the_prompt_keeps_its_layout(client, db, user, as_user, r2, monkeypatch):
    shop = _element(db, r2, user, "shop", "location", "old wooden shelves")
    mia = _element(db, r2, user, "mia", "character")
    cafe = _element(db, r2, user, "cafe", "location", "a bright corner cafe")
    asked = []

    async def ask(text, prompt_max):
        from types import SimpleNamespace

        asked.append(text)
        return SimpleNamespace(content={"edits": [
            {"find": "(reference photo 2)", "replace": "(reference photo 1)"},
            {"find": "Shop (reference photo 1)", "replace": "Cafe (reference photo 2)"},
        ]})

    monkeypatch.setattr(prompt_refit, "_ask", ask)
    answer = client.post("/api/videos/refit-prompt", headers=as_user, json={
        "model": FAST, "prompt": PROMPT, "reference_photos": [mia, cafe], "elements": ["mia", "cafe"],
        "before": {"reference_photos": [shop, mia], "elements": ["shop", "mia"]},
    })
    assert answer.status_code == 200, answer.text
    assert answer.json()["prompt"] == (
        "[SCENE]\nMia (reference photo 1) walks in the Cafe (reference photo 2).\n\n[END]\nShe smiles.")
    [text] = asked
    assert "Taken out:\n- photo 1: Shop" in text and "Put in:\n- photo 2: Cafe" in text
    assert "a bright corner cafe" in text and "old wooden shelves" not in text
    assert "was photo 2, now photo 1" in text


def test_a_failed_model_answers_null_and_another_users_file_is_refused(client, db, user, as_user, r2, monkeypatch):
    mia = _element(db, r2, user, "mia", "character")

    async def down(text, prompt_max):
        raise TimeoutError

    monkeypatch.setattr(prompt_refit, "_ask", down)
    body = {"model": FAST, "prompt": PROMPT, "reference_photos": [mia], "elements": ["mia"], "before": {}}
    answer = client.post("/api/videos/refit-prompt", headers=as_user, json=body)
    assert answer.status_code == 200 and answer.json() == {"prompt": None}
    stranger = {"kind": "library", "id": "00000000-0000-4000-8000-000000000000"}
    refused = client.post("/api/videos/refit-prompt", headers=as_user, json={**body, "reference_photos": [stranger]})
    assert refused.status_code == 422 and "reference_unavailable" in refused.text


@pytest.mark.parametrize("edits, result", [
    ([{"find": "b", "replace": "c"}, {"find": "c", "replace": "b"}], "a c b"),  # a swap never reads its own words
    ([{"find": " b", "replace": ""}], "a c"),
    ([], "a b c"),
    ([{"find": "x", "replace": "y"}], None),
    ([{"find": "a b", "replace": ""}, {"find": "b c", "replace": ""}], None),
])
def test_edits_land_on_the_words_as_they_were(edits, result):
    assert prompt_refit.apply_edits("a b c", edits) == result
