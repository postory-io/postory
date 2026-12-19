"""An image turn's user message is an image request, not typed words:
the user event carries the turn's generation id (``user_event_delta`` reads
``TURN_IMAGE_KEY``, reset by ``dispatch_turn`` on every other turn), the message
names it (``image_request``), and the session detail gives it its card's input photos."""

from datetime import datetime, timezone
from types import SimpleNamespace

from app.agents.shared.constants import TURN_IMAGE_KEY
from app.schemas.session import ActionCard, ChatMessage, MessageType
from app.services.sessions.detail import attach_image_requests
from app.services.sessions.messages import _parse_events_to_messages, user_event_delta


def _user_event(text: str, delta: dict) -> SimpleNamespace:
    part = SimpleNamespace(text=text, thought=False, function_call=None, function_response=None)
    return SimpleNamespace(
        author="user", timestamp=1.0, actions=SimpleNamespace(state_delta=delta), content=SimpleNamespace(parts=[part]),
    )


def test_an_image_turn_marks_its_user_event_and_message():
    delta = user_event_delta({TURN_IMAGE_KEY: {"generation_id": "g1", "target": {"kind": "chat"}}})
    assert delta["_turn_meta"]["image_generation_id"] == "g1"
    messages, _ = _parse_events_to_messages([_user_event("Turn this into an evening version", delta)])
    assert messages[0].image_request.generation_id == "g1"
    assert messages[0].content == "Turn this into an evening version"


def test_a_typed_turn_is_no_image_request():
    delta = user_event_delta({TURN_IMAGE_KEY: None})
    assert "image_generation_id" not in delta["_turn_meta"]
    messages, _ = _parse_events_to_messages([_user_event("Write a post", delta)])
    assert messages[0].image_request is None


def test_the_request_takes_its_cards_input_photos():
    now = datetime.now(timezone.utc)
    delta = user_event_delta({TURN_IMAGE_KEY: {"generation_id": "00000108-0000-4000-8000-000000000108"}})
    user, _ = _parse_events_to_messages([_user_event("A night scene", delta)])
    card = ActionCard.model_validate({
        "kind": "image",
        "generation": {"id": "00000108-0000-4000-8000-000000000108", "status": "succeeded"},
        "references": [{"kind": "chat_photo", "id": "cp1", "n": 1, "url": "https://cdn.test/cp1.jpg"}],
    })
    reply = ChatMessage(type=MessageType.agent, content="Here's your image", timestamp=now, cards=[card])
    out = attach_image_requests([user[0], reply])
    assert [r.id for r in out[0].image_request.references] == ["cp1"]
    assert user[0].image_request.references == []  # the cached message is copied, never changed
