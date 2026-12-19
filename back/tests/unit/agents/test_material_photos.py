"""A photo sent only to be read — a screenshot of facts with "make a post from it" — is the
post's material, never its media. The model says so (``CreateAction.material_photos``); code then leaves
it off the post. A photo the create names, or one the post is for ("a caption for this photo"), still goes on it."""

from __future__ import annotations

import pytest

from app.agents.graph.agent_v2 import adapters
from app.agents.graph.agent_v2.actions import CreateAction
from app.agents.graph.agent_v2.apply_tool import BATCH_KEY
from app.agents.graph.pipeline import photo_notes, post_photos
from app.services.chat_attachments import registry

pytestmark = pytest.mark.unit


@pytest.fixture()
def sent(monkeypatch):
    """This message sent photos 1 and 2."""
    monkeypatch.setattr(photo_notes, "this_turn_ids", lambda state: ["a", "b"])
    monkeypatch.setattr(registry, "photo_numbers", lambda state, ids: [{"a": 1, "b": 2}[i] for i in ids])
    return {BATCH_KEY: {"actions": [{"kind": "create"}]}}


def _create(**over) -> CreateAction:
    return CreateAction.model_validate({"kind": "create", "brief": "x", **over})


def test_a_photo_sent_to_be_read_is_left_off_the_post(sent):
    assert adapters.turn_photos_for(sent, _create(material_photos=[1])) == ([], [2])
    assert adapters.turn_photos_for(sent, _create(material_photos=[1, 2])) == ([], [])


def test_a_photo_the_post_is_for_still_goes_on_it(sent):
    assert adapters.turn_photos_for(sent, _create()) == ([], [1, 2])  # "a caption for this photo": as before
    assert adapters.turn_photos_for(sent, _create(photos=[1])) == ([1], [])  # "attach it to the post"
    assert adapters.turn_photos_for(sent, _create(photos=[1, 2], material_photos=[2])) == ([1], [])


async def test_the_create_attaches_nothing_the_model_read_as_material(sent, monkeypatch):
    """The create node reads the action's list (``TURN_PHOTOS_KEY``): with none left, no attach runs."""
    state = {**sent, post_photos.TURN_PHOTOS_KEY: adapters.turn_photos_for(sent, _create(material_photos=[1, 2]))[1],
             "_user_id": "u"}
    monkeypatch.setattr(post_photos, "_attach", lambda *a, **k: pytest.fail("nothing to attach"))
    posts = [{"id": "p1", "post": "x"}]
    assert await post_photos.attach_create_photos(state, posts, {"photos": []}) == (posts, [])


def test_the_model_is_told_of_the_field():
    from app.agents.graph.agent_v2.actions import CreateAction as Schema

    assert "material_photos" in Schema.model_json_schema()["properties"]
