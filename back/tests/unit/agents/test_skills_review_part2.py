"""The Codex round-2 edge cases of skills: a requirement the main account and
a shared skill both impose survives the neutral base; a requested draft on a
conversational path reads the creator's rules; a picked square holds
against a skill's shape; a rescued turn keeps its Applied chip; a killed run gets its own
request row. No model is called."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest
from google.adk.events import Event, EventActions
from google.genai import types

from app.agents.graph.pipeline.versions import (
    account_instructions,
    base_account_instructions,
    build_versions,
    shared_writer_instructions,
)
from app.agents.shared import turn_skills
from app.agents.shared.constants import TURN_IMAGE_DEFAULTS_KEY, TURN_RECORD_KEY


def _entry(slug, kind="general", *, instructions=None):
    return {"id": f"id-{slug}", "slug": slug, "name": slug.title(), "kind": kind,
            "instructions": instructions or f"do {slug}", "auto": False}


# ─── R2-04: a shared requirement the main account imposes too ─────────────────
SIGN_OFF = "End every post with the exact line: — sent with Postory"


def test_a_requirement_both_the_main_account_and_a_skill_impose_reaches_the_neutral_base():
    state = {"social_connection_id": "x-1", "social_connection_platform": "x",
             "_social_connection_data": {"writer_instructions": f"End with BANANA. {SIGN_OFF}"},
             turn_skills.ACTIVE_SKILLS_KEY: [_entry("sign-off", instructions=SIGN_OFF)]}
    seen: list[tuple[str, str]] = []

    async def write(brief, run_id, target):
        seen.append((run_id, brief))
        return None

    asyncio.run(build_versions(
        {"post": "Small teams ship faster. BANANA — sent with Postory", "parts": None},
        [("x-1", "x", {}), ("th-1", "threads", {"username": "th", "writer_instructions": "Use lowercase only."})],
        write=write, instructions=account_instructions(state),
        base_instructions=base_account_instructions(state, shared=False),
        account_only=account_instructions(state, shared=False),
        shared_instructions=shared_writer_instructions(state)))
    (base,) = [brief for run_id, brief in seen if run_id.endswith("-base")]
    keep = base.split("## Instructions that hold for every account", 1)
    assert len(keep) == 2 and SIGN_OFF in keep[1]


def test_shared_writer_instructions_are_the_general_ones_and_the_skills_only():
    state = {"_social_connection_data": {"writer_instructions": "End with BANANA."},
             "_agent_preferences": {"writer_preferences": {"enabled": True, "content": "Mention Postory once."}},
             turn_skills.ACTIVE_SKILLS_KEY: [_entry("sign-off", instructions=SIGN_OFF)]}
    shared = shared_writer_instructions(state)
    assert "Mention Postory once." in shared and SIGN_OFF in shared and "BANANA" not in shared
    assert SIGN_OFF not in shared_writer_instructions(state, skills=False)


# ─── R2-07: a draft on a conversational path reads the creator's rules ────────
def test_the_conversational_block_carries_the_creators_rules():
    from app.agents.shared.consultant_blocks import preferences_block

    state = {"_social_connection_data": {"writer_instructions": "Never use emoji."},
             "_agent_preferences": {"writer_preferences": {"enabled": True, "content": "Write in lowercase."}}}
    block = preferences_block(state)
    assert "Never use emoji." in block and "Write in lowercase." in block
    assert preferences_block({}) == ""


# ─── R2-12: a picked square holds against a skill's shape ─────────────────────
@pytest.mark.parametrize(("defaults", "kept"), [
    ({"aspect": "1:1", "aspect_picked": True}, None),     # picked square: the user's
    ({"aspect": "1:1", "aspect_picked": False}, "4:5"),   # unpicked default: the plan's
    ({"aspect": "1:1"}, "4:5"),                           # an older client: square is unpicked
    ({"aspect": "16:9"}, None),                           # an older client: another shape is picked
])
def test_only_an_unpicked_default_takes_the_plans_shape(defaults, kept):
    from app.agents.graph.pipeline.create_place import planned_aspect

    assert planned_aspect({TURN_IMAGE_DEFAULTS_KEY: defaults}, "4:5") == kept


def test_a_picked_square_is_the_cards_shape_with_photos_too():
    from app.agents.graph.pipeline.image_offer_card import card_shape

    assert card_shape(None, "1:1", True, True) == "1:1"
    assert card_shape(None, "1:1", True, False) == "match"
    assert card_shape(None, "1:1", True) == "match"


# ─── R2-16: a rescued turn keeps its Applied chip ─────────────────────────────
def _event(author: str, text: str, invocation: str, delta: dict) -> Event:
    return Event(invocation_id=invocation, author=author, timestamp=time.time(),
                 content=types.Content(role="user" if author == "user" else "model", parts=[types.Part(text=text)]),
                 actions=EventActions(state_delta=delta))


def test_a_turn_closed_by_the_rescue_keeps_its_chip_on_the_rescue_reply():
    from app.services.sessions.messages import _parse_events_to_messages, reply_meta_delta, user_event_delta
    from app.services.sessions.skills_used import attach_skills_used

    state = {TURN_RECORD_KEY: {"task_id": "t-1"}}
    events = [
        _event("user", "write a post /hook-first", "inv-1", user_event_delta(state)),
        _event("posts_router", "[progress:write]", "inv-1", {}),
        _event("root_agent", "Stopped. 1 post was kept.", f"run-rescue-{uuid4().hex[:6]}", reply_meta_delta(state)),
    ]
    messages, _ = _parse_events_to_messages(events)
    log = {turn_skills.SKILLS_USED_LOG_KEY: [
        {"turn_id": "t-1", "skills": [{"id": str(uuid4()), "slug": "hook-first", "name": "Hook first", "auto": False}]},
    ]}
    shown = attach_skills_used(messages, log)
    assert [m.skills_used[0].slug for m in shown if m.skills_used] == ["hook-first"]
    assert shown[-1].content.startswith("Stopped.") and shown[-1].skills_used


def test_a_rescue_reply_never_takes_another_turns_chip():
    from app.services.sessions.messages import _parse_events_to_messages, reply_meta_delta, user_event_delta
    from app.services.sessions.skills_used import attach_skills_used

    first, second = {TURN_RECORD_KEY: {"task_id": "t-1"}}, {TURN_RECORD_KEY: {"task_id": "t-2"}}
    events = [
        _event("user", "one", "inv-1", user_event_delta(first)),
        _event("root_agent", "Done.", "inv-1", {}),
        _event("user", "two", "inv-2", user_event_delta(second)),
        _event("root_agent", "Stopped.", "run-rescue-x", reply_meta_delta(second)),
    ]
    messages, _ = _parse_events_to_messages(events)
    log = {turn_skills.SKILLS_USED_LOG_KEY: [
        {"turn_id": "t-1", "skills": [{"id": str(uuid4()), "slug": "a", "name": "A", "auto": False}]},
    ]}
    shown = attach_skills_used(messages, log)
    assert shown[1].skills_used and not shown[3].skills_used


# ─── R2-17: a killed run gets its own request row ─────────────────────────────
@pytest.mark.db
def test_a_killed_run_writes_its_own_failed_row(db, monkeypatch):
    from datetime import datetime, timedelta, timezone

    # The photo-read marker lives in ADK's sessions table, which the test DB lacks.
    monkeypatch.setattr("app.services.turn_recovery.read_state_value", lambda *a: None)

    from app.models.agent_request import AgentRequest
    from app.services.agent_orphan_rescue import _record_lost_run
    from tests.factories import make_user

    user = make_user(db)
    _record_lost_run("run-k", str(user.id), "task-k")
    db.add(AgentRequest(user_id=user.id, session_id="run-k", status="success",
                        created_at=datetime.now(timezone.utc) + timedelta(minutes=5)))
    db.commit()
    rows = db.query(AgentRequest).filter(AgentRequest.session_id == "run-k").order_by(AgentRequest.created_at).all()
    assert [r.status for r in rows] == ["failed", "success"]


def test_a_rescued_turns_skills_stay_on_a_stop_after_delivery(monkeypatch):
    """R2-11: a Stop after the image model got the skills logs them before re-raising."""
    from app.agents.graph.pipeline import image_run
    from app.services.images import chat_turn

    recorded: list = []
    monkeypatch.setattr(image_run, "record_used", lambda state, kinds: recorded.append(kinds))
    monkeypatch.setattr(chat_turn, "stop_asked", lambda state: None)

    def run(generation_id, source, gone, guidance, delivered, stopped, tracking):
        delivered.set()
        return "succeeded"

    async def stopped_while_drawing():
        real_to_thread = asyncio.to_thread

        async def to_thread(fn, *args, **kwargs):
            await real_to_thread(fn, *args, **kwargs)
            raise asyncio.CancelledError

        monkeypatch.setattr(image_run.asyncio, "to_thread", to_thread)
        with pytest.raises(asyncio.CancelledError):
            await image_run.draw(SimpleNamespace(get=lambda k, d=None: None), {"generation_id": "g-1"})

    monkeypatch.setattr(chat_turn, "run", run)
    monkeypatch.setattr(image_run, "image_guidance", lambda state: "Square.")
    asyncio.run(stopped_while_drawing())
    assert recorded == [turn_skills.IMAGE_KINDS]
