""""a 10-second video from photo 1 and a YouTube Shorts post with it" — the batch's lone create named no
photo and took photo 1 onto its post, so the clip, placed on that post, was refused by its media rules (no photo
beside a video). A photo the batch's video or picture is made from never goes on a create that names none; one the
create names still does."""

from __future__ import annotations

import pytest

from app.agents.graph.agent_v2 import adapters
from app.agents.graph.agent_v2.actions import CreateAction
from app.agents.graph.agent_v2.apply_tool import BATCH_KEY
from app.agents.graph.pipeline import photo_notes
from app.services.chat_attachments import registry

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def sent(monkeypatch):
    """This message sent photos 1 and 2."""
    monkeypatch.setattr(photo_notes, "this_turn_ids", lambda state: ["a", "b"])
    monkeypatch.setattr(registry, "photo_numbers", lambda state, ids: [{"a": 1, "b": 2}[i] for i in ids])


def _batch(*others: dict) -> dict:
    return {BATCH_KEY: {"actions": [{"kind": "create"}, *others]}}


def _create(**over) -> CreateAction:
    return CreateAction.model_validate({"kind": "create", "brief": "x", **over})


def test_a_video_from_the_message_photos_leaves_them_off_the_post():
    # The 07:39 batch: start_photo 1 named; a video naming none takes the message's photos (start, then the scene).
    assert adapters.turn_photos_for(_batch({"kind": "video", "start_photo": 1, "target": "$1"}), _create()) == ([], [2])
    assert adapters.turn_photos_for(_batch({"kind": "video", "target": "$1"}), _create()) == ([], [])
    assert adapters.turn_photos_for(_batch({"kind": "video", "reference_photos": [2], "start_photo": 1}),
                                    _create()) == ([], [])


def test_a_picture_made_from_a_photo_leaves_it_off_the_post():
    assert adapters.turn_photos_for(_batch({"kind": "image", "from_photos": [1]}), _create()) == ([], [2])
    assert adapters.turn_photos_for(_batch({"kind": "image", "example_photos": [2]}), _create()) == ([], [1])


def test_a_video_from_no_chat_photo_and_named_photos_change_nothing():
    assert adapters.turn_photos_for(_batch({"kind": "video", "from_video": 3}), _create()) == ([], [1, 2])
    assert adapters.turn_photos_for(_batch({"kind": "video", "edit_parts": [{"video": 3}]}), _create()) == ([], [1, 2])
    assert adapters.turn_photos_for(_batch({"kind": "video", "start_image": 2}), _create()) == ([], [1, 2])
    assert adapters.turn_photos_for(_batch({"kind": "image", "prompt": "fresh"}), _create()) == ([], [1, 2])
    # "a video from photo 1, and put photo 1 on the post too": named, so it goes on.
    assert adapters.turn_photos_for(_batch({"kind": "video", "start_photo": 1}), _create(photos=[1])) == ([1], [])
