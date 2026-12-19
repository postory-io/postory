"""Which skills a reply applied, the Codex review's fixes:

* an image's skills are logged (the chip, ``last_used_at``) as the image model is
  called with them — a create or edit's image too, whose writers log only text skills —
  and never for a draw its photos stopped before the model;
* a create or edit's pictures take the plan's ``image_aspect`` unless the user
  picked a shape of their own;
* each turn's entry binds to its own reply by the turn's id and invocation, so a
  stopped turn never lends its chip to a later one, a deleted photo-only message included.

The provider is patched; no model is called."""

from __future__ import annotations

import asyncio
import uuid

import pytest
from google.adk.events import Event, EventActions
from google.genai import types

from app.agents.graph.pipeline.create_place import image_cards, planned_aspect
from app.agents.graph.pipeline.image_draw import draw_node, queue
from app.agents.graph.pipeline.image_offer_card import build_card
from app.agents.shared import turn_skills
from app.agents.shared.constants import TURN_IMAGE_DEFAULTS_KEY, TURN_RECORD_KEY
from app.models.skill import Skill
from app.schemas.session import MessageType
from app.services.chat_attachments import registry
from app.services.images import jobs
from app.services.images.generate import ImageFailure
from app.services.sessions.detail import _attach_kb_sources
from app.services.sessions.messages import _parse_events_to_messages, user_event_delta
from tests.factories import make_credit_purchase, make_user
from tests.factories.adk_sessions import make_session_post
from tests.support.fakes.graph import FakeCtx
from tests.unit.agents.test_image_run import provider  # noqa: F401  (fixture import)
from tests.unit.mcp._media_support import store  # noqa: F401  (fixture import)


# ───: bound by the turn's id ──────────────────────────────────────────────
def _user_event(invocation: str, text: str, state: dict, ts: float) -> Event:
    return Event(invocation_id=invocation, author="user", timestamp=ts,
                 content=types.Content(role="user", parts=[types.Part(text=text)] if text else []),
                 actions=EventActions(state_delta=user_event_delta(state)))


def _reply(invocation: str, text: str, ts: float) -> Event:
    return Event(invocation_id=invocation, author="posts_wf", timestamp=ts,
                 content=types.Content(role="model", parts=[types.Part(text=text)]))


def _turn(task_id: str, **meta) -> dict:
    return {TURN_RECORD_KEY: {"task_id": task_id}, registry.PENDING_TURN_META_KEY: meta or None}


USED = [{"id": "s1", "slug": "hook-first", "name": "Hook first", "auto": True}]


def test_a_turns_skills_bind_to_its_own_reply_and_a_stopped_turn_lends_none():
    events = [
        _user_event("inv-1", "write a post", _turn("t1"), 100.0),
        _reply("inv-1", "Here is your post.", 105.0),
        # Stopped before its reply; its only content a photo the user then deleted.
        _user_event("inv-2", "", _turn("t2", photos=[str(uuid.uuid4())]), 110.0),
        _user_event("inv-3", "thanks", _turn("t3"), 120.0),
        _reply("inv-3", "You're welcome.", 125.0),
    ]
    messages, _ = _parse_events_to_messages(events)
    state = {turn_skills.SKILLS_USED_LOG_KEY: [
        {"turn_id": "t1", "skills": USED},
        {"turn_id": "t2", "skills": [{"id": "s2", "slug": "plain", "name": "Plain", "auto": False}]},
        {"turn_id": "t4", "skills": USED},  # a turn whose events are not here
    ]}

    out = _attach_kb_sources(messages, state)

    assert [m.type for m in out] == [MessageType.user, MessageType.agent, MessageType.user, MessageType.agent]
    assert [s.slug for s in out[1].skills_used] == ["hook-first"]
    assert out[3].skills_used is None  # the stopped turn's chip stays with it
    assert messages[1].skills_used is None  # copies only


def test_a_create_turns_post_takes_the_chip_when_it_has_no_text_reply():
    events = [_user_event("inv-1", "write", _turn("t1"), 1.0), _reply("inv-1", '{"post": "Hello"}', 2.0)]
    messages, _ = _parse_events_to_messages(events)

    out = _attach_kb_sources(messages, {turn_skills.SKILLS_USED_LOG_KEY: [{"turn_id": "t1", "skills": USED}]})

    assert out[1].type == MessageType.post and out[1].skills_used[0].slug == "hook-first"


def test_an_old_chats_skill_source_is_dropped_from_the_reply():
    """A chat from before logged a retired preset's skill with ``source``; the
    reply still lists the skill and carries no such field."""
    events = [_user_event("inv-1", "write", _turn("t1"), 1.0), _reply("inv-1", "Done.", 2.0)]
    messages, _ = _parse_events_to_messages(events)
    used = [{**USED[0], "source": "preset"}, {"id": "s2", "slug": "plain", "name": "Plain", "auto": False}]

    out = _attach_kb_sources(messages, {turn_skills.SKILLS_USED_LOG_KEY: [{"turn_id": "t1", "skills": used}]})

    assert [s.slug for s in out[1].skills_used] == ["hook-first", "plain"]
    assert "source" not in out[1].model_dump(mode="json")["skills_used"][0]


def test_the_user_events_meta_carries_the_turns_id():
    assert user_event_delta(_turn("task-9"))[registry.TURN_META_KEY]["turn_id"] == "task-9"
    assert "turn_id" not in user_event_delta({})[registry.TURN_META_KEY]


# ───: logged as the image model gets them ─────────────────────────────────
SID = "chat-skills-t132"


def _image_skill(db, user) -> Skill:
    skill = Skill(id=uuid.uuid4(), user_id=user.id, name="Quote card", slug="quote-card", description="d",
                  instructions="A 4:5 quote card, big type.", kind="image")
    db.add(skill)
    db.commit()
    return skill


def _state(user, skill, posts=()) -> dict:
    entry = turn_skills.skill_entry(skill)
    return {"_user_id": str(user.id), "_session_id": SID, "posts": list(posts), "_turn_message": "x",
            "_turn_tail": "", TURN_IMAGE_DEFAULTS_KEY: None, TURN_RECORD_KEY: {"task_id": "turn-1"},
            turn_skills.ACTIVE_SKILLS_KEY: [entry], turn_skills.TURN_SKILLS_KEY: [entry]}


def _draw(state, post) -> None:
    queue(state, [build_card("A quote on a calm background", post, state=state)])

    async def go():
        return [event async for event in draw_node(FakeCtx(state=state), {"notes": []})]

    asyncio.run(go())


@pytest.mark.db
def test_a_create_turns_image_logs_its_image_skill_and_stamps_it(db, provider, store):
    user = make_user(db)
    make_credit_purchase(db, user, credits=500)
    skill = _image_skill(db, user)
    post = make_session_post(id="p1")
    state = _state(user, skill, [post])

    _draw(state, post)

    assert provider["calls"] == 1
    assert state[turn_skills.SKILLS_USED_LOG_KEY] == [
        {"turn_id": "turn-1", "skills": [{"id": str(skill.id), "slug": "quote-card", "name": "Quote card",
                                          "auto": False}]}]
    db.expire_all()
    assert db.get(Skill, skill.id).last_used_at is not None


@pytest.mark.db
def test_a_draw_its_photos_stopped_before_the_model_names_no_skill(db, provider, store, monkeypatch):
    user = make_user(db)
    make_credit_purchase(db, user, credits=500)
    skill = _image_skill(db, user)
    state = _state(user, skill)

    def gone(*args, **kwargs):
        raise ImageFailure("reference_unavailable")

    monkeypatch.setattr(jobs._references, "load", gone)
    _draw(state, None)

    assert provider["calls"] == 0
    assert turn_skills.SKILLS_USED_LOG_KEY not in state
    db.expire_all()
    assert db.get(Skill, skill.id).last_used_at is None


# ───: the plan's shape ────────────────────────────────────────────────────
@pytest.mark.parametrize("kept, planned, shape", [
    (None, "4:5", "4:5"),          # no settings sent: the plan's
    ("1:1", "4:5", "4:5"),         # the composer's default square: the plan's
    ("16:9", "4:5", "16:9"),       # the user's own pick stays
    ("1:1", None, "4:5"),          # no shape planned: the default (an older client's unpicked square)
])
def test_a_create_turns_picture_takes_the_plans_aspect_unless_the_user_picked_one(kept, planned, shape):
    state = {TURN_IMAGE_DEFAULTS_KEY: {"aspect": kept} if kept else None, "posts": []}
    post = make_session_post(id="p1")

    cards, _lines = image_cards([post], {"image_prompt": "A calm quote card", "image_aspect": planned}, state=state)

    assert [c["aspect"] for c in cards] == [shape]
    assert planned_aspect(state, planned) == (None if kept == "16:9" else planned)
