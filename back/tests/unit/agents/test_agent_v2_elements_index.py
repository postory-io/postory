"""The user's Elements in every chat turn (a saved character became "@anna")."""

from __future__ import annotations

import pytest

from app.agents.graph.agent_v2 import elements_index as ei
from app.services import video_director


def test_block_names_each_item_its_category_and_chat_photo():
    state = {ei.ELEMENTS_KEY: [
        {"slug": "mila", "name": "Mila", "category": "character", "text": "", "photos": [1]},
        {"slug": "english-upbeat-woman", "name": "English Upbeat Woman", "category": "voice",
         "text": "MiniMax voice English_Upbeat_Woman.", "photos": []},
    ]}
    block = ei.elements_block(state)
    assert '@mila = character "Mila" (photo 1 of this chat)' in block
    assert '@english-upbeat-woman = voice "English Upbeat Woman": MiniMax voice English_Upbeat_Woman.' in block
    assert "never a name you make up" in block


def test_block_empty_list_and_unread():
    assert "no saved Elements yet" in ei.elements_block({ei.ELEMENTS_KEY: []})
    assert ei.elements_block({}) == ""
    assert ei.elements_block({ei.ELEMENTS_KEY: None}) == ""


def test_block_caps_the_list():
    items = [{"slug": f"e{i}", "name": f"E{i}", "category": "other", "text": "", "photos": []}
             for i in range(ei.LIST_MAX + 3)]
    block = ei.elements_block({ei.ELEMENTS_KEY: items})
    assert f"@e{ei.LIST_MAX - 1} " in block and f"@e{ei.LIST_MAX} " not in block
    assert "3 more: get_my_settings part elements." in block


@pytest.mark.asyncio
async def test_ai_app_turn_reads_none(monkeypatch):
    from app.agents.graph.pipeline import carousel

    monkeypatch.setattr(carousel, "mcp_run", lambda state: True)
    assert await ei.read_elements_index({"_user_id": "00000101-0000-4000-8000-000000000101"}) is None


@pytest.mark.parametrize("surface", ["chat", "plugin"])
def test_video_director_says_use_what_they_saved(surface):
    text = next(p["text"] for p in video_director.parts(surface) if p["key"] == "characters")
    assert "never a name you make up" in text
    assert "never a name you make up" in video_director.INSTRUCTIONS


def test_block_names_a_characters_own_voice_and_places_and_how_to_use_them():
    """The character's own voice goes by itself; its places are offered, never used by default."""
    state = {ei.ELEMENTS_KEY: [
        {"slug": "anna", "name": "Anna", "category": "character", "text": "a woman of 30", "photos": [],
         "voice": "anna-voice", "places": ["kitchen", "park"], "props": ["red-coat"]},
        {"slug": "kitchen", "name": "Kitchen", "category": "location", "text": "", "photos": []},
    ]}
    block = ei.elements_block(state)
    assert '@anna = character "Anna" [own voice @anna-voice] [places: @kitchen, @park] [props: @red-coat]: a woman of 30' in block
    assert '@kitchen = location "Kitchen"' in block
    assert "never ask which voice" in block and "none is used by default" in block
    assert "ask which to use" in block
    assert "only when their words mean it" in block and "element_props" in block


@pytest.mark.db
def test_load_reads_the_links_of_live_elements_of_their_kind(db):
    from app.models.element import Element
    from tests.factories import make_user

    user = make_user(db)
    voice = Element(user_id=user.id, name="V", slug="v", category="voice", text="low")
    place = Element(user_id=user.id, name="P", slug="p", category="location", text="a room")
    prop = Element(user_id=user.id, name="Mug", slug="mug", category="prop", text="a mug")
    db.add_all([voice, place, prop])
    db.flush()
    db.add(Element(user_id=user.id, name="A", slug="a", category="character", text="x", voice_id=voice.id,
                   location_ids=[str(place.id), str(prop.id)], prop_ids=[str(prop.id), str(place.id)]))
    db.commit()
    rows = {r["slug"]: r for r in ei.load(user.id, [])}
    assert (rows["a"]["voice"], rows["a"]["places"]) == ("v", ["p"])  # a prop is no place
    assert (rows["a"]["props"], rows["mug"]["props"]) == (["mug"], [])
    assert (rows["v"]["voice"], rows["v"]["places"]) == ("", [])


@pytest.mark.parametrize("surface", ["chat", "plugin"])
def test_video_director_takes_the_own_voice_and_asks_for_the_place(surface):
    text = next(p["text"] for p in video_director.parts(surface) if p["key"] == "characters")
    assert "own voice" in text and "linked to it" in text
    assert "never ask which voice" in video_director.INSTRUCTIONS
    assert "never one by default" in video_director.INSTRUCTIONS
