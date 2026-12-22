""""take the last frame" of a clip with a made-up person made the still the next
Seedance clip's start frame, and Seedance refused it as a real person at Generate. A still of a chat video beside a
character Element, on a model that takes no person, is refused at the plan with the way that works — the still made
the place with no one in it (an image ``from_images`` / ``from_photos``), then the clip with the Element and that
picture as reference photos — so the agent plans it again in the same turn."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.agents.graph.agent_v2.actions import ImageAction, VideoAction
from app.agents.graph.agent_v2.video_adapters import person_still_errors
from app.agents.graph.agent_v2.video_frame_adapters import FRAME_OF_KEY

pytestmark = pytest.mark.unit

SEEDANCE = "bytedance/seedance-2.6"
GROK = "x-ai/grok-imagine-video-1.5-lite"


@pytest.fixture
def elements(monkeypatch):
    """The user's elements by slug, as ``element_refs.named`` reads them; no database."""
    found: dict[str, str] = {}

    def named(_db, _user_id, words, _skills=()):
        return [SimpleNamespace(slug=s, category=c) for s, c in found.items() if f"@{s}" in words]

    monkeypatch.setattr("app.services.videos.element_refs.named", named)
    monkeypatch.setattr("app.database.SessionLocal", lambda: SimpleNamespace(close=lambda: None))
    return found


def _state():
    return {"_user_id": "00000000-0000-0000-0000-000000000001",
            "chat_photos": [{"n": 1, "id": "sheet"}, {"n": 3, "id": "still", FRAME_OF_KEY: 2}]}


def _video(**kw):
    return VideoAction(kind="video", quote="the second part", prompt="@anna says: Click Add.", **kw)


def _errors(state, actions):
    return asyncio.run(person_still_errors(state, actions))


def test_a_still_of_a_clip_as_the_start_of_a_seedance_clip_with_a_character_is_refused_with_the_way(elements):
    elements["anna"] = "character"
    [err] = _errors(_state(), [_video(model=SEEDANCE, start_photo=3)])
    assert err["code"] == "person_still" and err["field"] == "start_photo" and err["action"] == 1
    assert "from_photos [3]" in err["hint"] and "reference_images" in err["hint"] and "@anna" in err["hint"]
    # A part is never carried on from the clip itself when its hero has an Element: the empty room is.
    assert "Video 2" in err["hint"] and "continue_video" not in err["hint"]


def test_a_still_the_same_call_takes_is_refused_and_named_by_its_action(elements):
    elements["anna"] = "character"
    frame = VideoAction(kind="video", quote="take the last frame", from_video=2, frame_at=14)
    [err] = _errors(_state(), [frame, _video(model=SEEDANCE, start_image=1)])
    assert err["field"] == "start_image" and "from_images [1]" in err["hint"]


def test_a_still_as_a_reference_photo_is_refused_too(elements):
    elements["anna"] = "character"
    assert [e["field"] for e in _errors(_state(), [_video(model=SEEDANCE, reference_photos=[3])])] == ["reference_photos"]


def test_the_way_that_works_passes(elements):
    """The place made from the still, then the clip with the Element and that picture: no still in the clip."""
    elements["anna"] = "character"
    frame = VideoAction(kind="video", quote="take the last frame", from_video=2, frame_at=14)
    place = ImageAction(kind="image", quote="the same room", prompt="The same place with no one in it.",
                        from_images=[1])
    assert _errors(_state(), [frame, place, _video(model=SEEDANCE, reference_images=[2])]) == []


def test_a_model_that_takes_people_a_prop_or_a_photo_that_is_no_still_passes(elements):
    elements["anna"] = "character"
    assert _errors(_state(), [_video(model=GROK, start_photo=3)]) == []
    assert _errors(_state(), [_video(model=SEEDANCE, reference_photos=[1])]) == []
    elements.clear()
    elements["anna"] = "prop"
    assert _errors(_state(), [_video(model=SEEDANCE, start_photo=3)]) == []


def test_the_place_made_the_start_beside_a_character_is_refused_as_a_reference(elements):
    """Local: the place drawn from the still was made the start frame, so the Element was left out."""
    elements["anna"] = "character"
    frame = VideoAction(kind="video", quote="take the last frame", from_video=2, frame_at=9.8)
    place = ImageAction(kind="image", quote="the same room", prompt="The same place with no one in it.",
                        from_images=[1])
    [err] = _errors(_state(), [frame, place, _video(model=SEEDANCE, start_image=2)])
    assert err["code"] == "frame_drops_element" and err["field"] == "start_image" and err["action"] == 3
    assert "reference_images [2]" in err["hint"] and "@anna" in err["hint"]
    assert _errors(_state(), [_video(model=SEEDANCE, start_photo=1)])[0]["code"] == "frame_drops_element"
    assert _errors(_state(), [_video(model=GROK, start_image=2)]) == []  # Grok takes no reference photo: its way
