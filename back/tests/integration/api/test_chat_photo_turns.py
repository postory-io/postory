"""A turn with photos: bind, the user bubble (empty words too), reload, the graph's view."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from google.adk.events import Event, EventActions
from google.genai import types

from app.models.chat_attachment import ChatAttachment
from app.services.chat_attachments import registry
from app.services.sessions.messages import invalidate_messages_cache, user_event_delta
from tests.factories import auth_headers
from tests.factories.adk_sessions import fake_adk, make_session_state  # noqa: F401
from tests.factories.credits import make_credit_purchase
from tests.support.fakes.graph import FakeCtx, text_event
from tests.support.fakes.redis import fake_redis  # noqa: F401

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _graph_dispatch(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "studio_stub_turn", False)


@pytest.fixture()
def dispatched(monkeypatch):
    from tests.support.turns import record_turns

    return record_turns(monkeypatch)


def photo(db, user, *, status="uploaded", session_id=None) -> str:
    photo_id = uuid4()
    db.add(ChatAttachment(
        id=photo_id, user_id=user.id, r2_key=f"{user.id}/chat/{photo_id}.jpg",
        incoming_key=f"chat-incoming/{user.id}/{photo_id}", public_url=f"http://media/{user.id}/chat/{photo_id}.jpg",
        mime_type="image/jpeg", file_size=10, width=40, height=30, status=status, session_id=session_id,
    ))
    db.commit()
    return str(photo_id)


def runner_writes_user_event(fake_adk, user_id, sid, text: str) -> None:
    """What ``agent_runner.run_agent`` appends first: the message with ``user_event_delta``."""
    row = fake_adk.raw(user_id, sid)
    delta = user_event_delta(row.state)
    event = Event(
        invocation_id=f"inv-{uuid4().hex[:6]}", author="user", timestamp=time.time(),
        content=types.Content(role="user", parts=[types.Part(text=text)]),
        actions=EventActions(state_delta=delta),
    )
    for key, value in delta.items():
        row.state[key] = value
    row.events.append(event)


def send(client, sid, headers, **body):
    return client.post(f"/api/sessions/{sid}/messages", json={"message": "", **body}, headers=headers)


def test_photos_bind_number_and_show_on_a_wordless_bubble_after_reload(
    client, db, fake_adk, user, as_user, fake_redis, dispatched,
):
    make_credit_purchase(db, user)
    sid = fake_adk.seed(user.id, state=make_session_state())
    first, second = photo(db, user), photo(db, user)

    sent = send(client, sid, as_user, attachment_ids=[first, second], client_turn_id="ct-1")
    assert sent.status_code == 200, sent.text
    db.expire_all()
    row = db.get(ChatAttachment, first)
    assert row.session_id == sid and row.sent_at is not None
    assert row.expires_at - row.sent_at == timedelta(days=30)
    state = fake_adk.raw_state(user.id, sid)
    assert [(e["n"], e["id"]) for e in state[registry.REGISTRY_KEY]] == [(1, first), (2, second)]
    assert state[registry.PENDING_TURN_META_KEY] == {"photos": [first, second], "client_turn_id": "ct-1"}

    runner_writes_user_event(fake_adk, user.id, sid, "")
    state = fake_adk.raw_state(user.id, sid)
    assert state[registry.PENDING_TURN_META_KEY] is None  # spent onto the event

    invalidate_messages_cache(sid)
    [bubble] = [m for m in client.get(f"/api/sessions/{sid}", headers=as_user).json()["messages"] if m["type"] == "user"]
    assert bubble["content"] == "" and bubble["client_turn_id"] == "ct-1"
    assert [(a["n"], a["id"], a["width"], a["expired"]) for a in bubble["attachments"]] == [
        (1, first, 40, False), (2, second, 40, False),
    ]

    # A later turn: a new photo continues the numbers; a sent one may be sent again here.
    clear_slot(user, sid)
    third = photo(db, user)
    assert send(client, sid, as_user, message="this one", attachment_ids=[third, first]).status_code == 200
    state = fake_adk.raw_state(user.id, sid)
    assert [e["n"] for e in state[registry.REGISTRY_KEY]] == [1, 2, 3]

    # The user deleted photo 2; another one expired: the bubble follows the state.
    state[registry.REMOVED_KEY] = [second]
    state[registry.REGISTRY_KEY][0]["expires_at"] = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    [bubble] = [m for m in client.get(f"/api/sessions/{sid}", headers=as_user).json()["messages"] if m["type"] == "user"]
    assert [(a["n"], a["url"], a["expired"]) for a in bubble["attachments"]] == [(1, None, True)]


def clear_slot(user, sid):
    from app.services.task_redis import clear_task_keys, get_session_task

    clear_task_keys(str(user.id), sid, get_session_task(sid))


def test_refused_photos_send_nothing_and_release_the_slot(
    client, db, fake_adk, user, second_user, as_user, fake_redis, dispatched,
):
    make_credit_purchase(db, user)
    sid = fake_adk.seed(user.id, state=make_session_state())
    other_sid = fake_adk.seed(user.id, state=make_session_state())
    cases = [
        photo(db, user, status="pending"),        # not confirmed
        photo(db, second_user),                   # not theirs
        photo(db, user, session_id=other_sid),    # another chat's
        str(uuid4()),                             # never existed
    ]
    for photo_id in cases:
        refused = send(client, sid, as_user, attachment_ids=[photo_id])
        assert refused.status_code == 422 and refused.json()["code"] == "chat_photo_unavailable", refused.text
    assert dispatched == []
    assert registry.REGISTRY_KEY not in fake_adk.raw_state(user.id, sid)
    # The slot came back: a plain send goes through.
    assert send(client, sid, as_user, message="hi").status_code == 200
    assert fake_adk.raw_state(user.id, sid)[registry.PENDING_TURN_META_KEY] == {}


def test_photos_with_a_button_intent_or_more_than_ten_are_422(client, db, fake_adk, user, as_user, fake_redis):
    sid = fake_adk.seed(user.id, state=make_session_state())
    one = photo(db, user)
    assert send(client, sid, as_user, attachment_ids=[one], intent="recreate").status_code == 422
    assert send(client, sid, as_user, attachment_ids=[str(uuid4()) for _ in range(11)]).status_code == 422


def test_user_event_delta_always_carries_the_turn_meta():
    assert user_event_delta({}) == {registry.TURN_META_KEY: {}, registry.PENDING_TURN_META_KEY: None}
    delta = user_event_delta({"_pending_shown_message": "Hooks", registry.PENDING_TURN_META_KEY: {"photos": ["a"]}})
    assert delta == {
        "_shown_message": "Hooks", "_pending_shown_message": None,
        registry.TURN_META_KEY: {"photos": ["a"]}, registry.PENDING_TURN_META_KEY: None,
    }


def _photo_state():
    return {registry.REGISTRY_KEY: [{"n": 3, "id": "a"}, {"n": 4, "id": "b"}], "posts": []}


def _photo_event(text: str, ids: list[str], invocation_id: str):
    event = text_event("user", text, invocation_id=invocation_id)
    event.actions = SimpleNamespace(state_delta={registry.TURN_META_KEY: {"photos": ids}})
    return event


def test_tail_marks_a_turn_of_photos_and_keeps_it_without_words():
    from app.agents.graph.summaries import build_conversation_tail, earlier_user_messages

    ctx = FakeCtx(events=[
        _photo_event("", ["a", "b"], "inv-1"),
        text_event("consultant", "Nice photos.", invocation_id="inv-1"),
        _photo_event("caption this", ["b"], "inv-2"),
    ], invocation_id="inv-3")
    ctx.session.state = _photo_state()
    assert build_conversation_tail(ctx.session).splitlines() == [
        "User: [sent photos 3–4]", "Assistant: Nice photos.", "User: [sent photo 4] caption this",
    ]
    assert earlier_user_messages(ctx.session) == ["caption this"]  # untouched


def test_entry_takes_no_earlier_words_for_a_wordless_turn_and_router_gets_the_fact():
    from app.agents.graph.routing import domain_entry_node

    state = {**_photo_state(), registry.TURN_META_KEY: {"photos": ["a", "b"]}}
    ctx = FakeCtx(state, [text_event("user", "an earlier message", invocation_id="inv-0")], invocation_id="inv-1")
    ctx.session.state = state
    domain_entry_node(ctx, types.Content(role="user", parts=[types.Part(text="")]))
    assert ctx.state["_turn_message"] == ""
    assert registry.this_turn_photos_line(state, "") == "THIS TURN: photos 3, 4 (no words)\n"
    assert registry.this_turn_photos_line(state, "caption") == "THIS TURN: photos 3, 4\n"
    assert registry.this_turn_photos_line({}, "") == ""


def test_rescue_restores_a_turn_of_photos_alone(monkeypatch):
    from app.services import agent_run_rescue

    appended: list = []

    async def fake_append(user_id, session_id, text, state_delta=None, timestamp=None, **_kw):
        appended.append((text, state_delta))
        return True

    class Service:
        async def get_session(self, **kw):
            return SimpleNamespace(events=[])

    monkeypatch.setattr(agent_run_rescue, "append_user_message", fake_append)
    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: Service())
    state = {
        agent_run_rescue.TURN_RECORD_KEY: {"message": "", "started_at": time.time(), "photos": ["a"]},
        registry.PENDING_TURN_META_KEY: {"photos": ["a"], "client_turn_id": "ct"},
    }
    assert asyncio.run(agent_run_rescue._restore_turn_message(uuid4(), "sid", state)) is True
    [(text, delta)] = appended
    assert text == "" and delta[registry.TURN_META_KEY] == {"photos": ["a"], "client_turn_id": "ct"}
    # No words and no photos: nothing to restore, as before.
    state[agent_run_rescue.TURN_RECORD_KEY] = {"message": "", "started_at": time.time()}
    assert asyncio.run(agent_run_rescue._restore_turn_message(uuid4(), "sid", state)) is False


def test_other_users_cannot_read_photos_through_sessions(client, db, fake_adk, user, second_user):
    """Photos live in the owner's session; a foreign session read is a 404 as before."""
    sid = fake_adk.seed(user.id, state=make_session_state())
    assert client.get(f"/api/sessions/{sid}", headers=auth_headers(second_user)).status_code == 404


def document(db, user) -> str:
    doc_id = uuid4()
    db.add(ChatAttachment(
        id=doc_id, user_id=user.id, r2_key=f"{user.id}/chat/{doc_id}.pdf",
        incoming_key=f"chat-incoming/{user.id}/{doc_id}", public_url=f"http://media/{user.id}/chat/{doc_id}.pdf",
        mime_type="application/pdf", file_size=10, status="uploaded", file_name="brief.pdf", page_count=2,
        text_content="--- Page 1 ---\nBread at five.\n\n--- Page 2 ---\nRolls at six.",
    ))
    db.commit()
    return str(doc_id)


def test_a_document_binds_apart_from_photos_and_shows_on_its_bubble(
    client, db, fake_adk, user, as_user, fake_redis, dispatched,
):
    """Documents get their own numbers and list; never a photo's."""
    from app.services.chat_attachments import doc_registry

    make_credit_purchase(db, user)
    sid = fake_adk.seed(user.id, state=make_session_state())
    pic, doc = photo(db, user), document(db, user)
    # Each id in its own list: a document sent as a photo (or the reverse) is refused.
    assert send(client, sid, as_user, attachment_ids=[doc], client_turn_id="ct-x").status_code == 422
    assert send(client, sid, as_user, document_ids=[pic], client_turn_id="ct-y").status_code == 422
    clear_slot(user, sid)

    sent = send(client, sid, as_user, message="posts from this", attachment_ids=[pic], document_ids=[doc],
                client_turn_id="ct-1")
    assert sent.status_code == 200, sent.text
    state = fake_adk.raw_state(user.id, sid)
    assert [e["id"] for e in state[registry.REGISTRY_KEY]] == [pic]
    assert [(e["n"], e["id"], e["name"], e["pages"]) for e in state[doc_registry.DOCUMENTS_KEY]] == [
        (1, doc, "brief.pdf", 2)]
    assert state[registry.PENDING_TURN_META_KEY]["documents"] == [doc]

    runner_writes_user_event(fake_adk, user.id, sid, "posts from this")
    invalidate_messages_cache(sid)
    [bubble] = [m for m in client.get(f"/api/sessions/{sid}", headers=as_user).json()["messages"] if m["type"] == "user"]
    assert [a["id"] for a in bubble["attachments"]] == [pic]
    assert [(d["n"], d["id"], d["name"], d["pages"], d["expired"]) for d in bubble["documents"]] == [
        (1, doc, "brief.pdf", 2, False)]


def test_a_wordless_message_with_only_a_document_keeps_its_bubble(
    client, db, fake_adk, user, as_user, fake_redis, dispatched,
):
    """A document alone, no words, is a bubble (it was dropped: photos alone only)."""
    make_credit_purchase(db, user)
    sid = fake_adk.seed(user.id, state=make_session_state())
    doc = document(db, user)
    assert send(client, sid, as_user, document_ids=[doc], client_turn_id="ct-d").status_code == 200
    runner_writes_user_event(fake_adk, user.id, sid, "")
    invalidate_messages_cache(sid)
    [bubble] = [m for m in client.get(f"/api/sessions/{sid}", headers=as_user).json()["messages"] if m["type"] == "user"]
    assert bubble["content"] == "" and [d["id"] for d in bubble["documents"]] == [doc]
