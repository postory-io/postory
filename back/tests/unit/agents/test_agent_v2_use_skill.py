"""(K1): the Home agent takes the user's skills itself with ``use_skill`` (every skill that is
on and not ``always``, as in Claude Code) — only a catalogued slug, for this turn alone, added to the chips and to what it took before, refused in words when
the turn is full — and what it took counts as the user's words where ``apply_actions`` checks a quote."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from google.adk.models.llm_request import LlmRequest
from google.genai import types

from app.agents.graph.agent_v2 import prompt
from app.agents.graph.agent_v2.actions import CreateAction
from app.agents.graph.agent_v2.history import flatten_earlier_tool_rounds
from app.agents.graph.agent_v2.nodes import agent_source_node
from app.agents.graph.agent_v2.tools import use_skill
from app.agents.graph.agent_v2.validate import check_batch
from app.agents.graph.intent_router import ASSIST_ROUTE
from app.agents.shared import turn_skills
from app.agents.shared.constants import TURN_RECORD_KEY
from app.models.skill import Skill
from app.services import skills as svc
from app.services.sessions.turn_skills import turn_skills_delta
from tests.factories import make_user
from tests.factories.skills import make_skills
from tests.support.fakes.graph import FakeCtx



@pytest.fixture(autouse=True)
def _no_stamp(monkeypatch):
    """``last_used_at`` is stamped from a thread the tool never awaits: the tests' one connection has no second user."""
    monkeypatch.setattr(turn_skills, "_stamp_used", lambda ids: None)


@pytest.fixture
def user(db):
    """A new user (the defaults seeded) with six skills of their own."""
    user = make_user(db)
    svc.list_user_skills(db, user.id)
    make_skills(db, user.id)
    return user


def _turn(db, user, message="write a post", *chips: str) -> dict:
    """A Home turn's state as the send writes it, its chips by slug."""
    from app.schemas.session import SendMessageRequest

    ids = [svc.get_user_skill(db, user.id, slug).id for slug in chips]
    delta = turn_skills_delta(db, user, SimpleNamespace(state={}), SendMessageRequest(message=message, skill_ids=ids))
    return {"_user_id": str(user.id), "_turn_message": message, TURN_RECORD_KEY: {"task_id": "t1"}, **delta}


def _slugs(state) -> list[tuple[str, bool]]:
    return [(s["slug"], s["auto"]) for s in state[turn_skills.ACTIVE_SKILLS_KEY]]


def _logged(state) -> list[str]:
    return [s["slug"] for e in state.get(turn_skills.SKILLS_USED_LOG_KEY) or [] for s in e["skills"]]


# --- the per-turn block ----------------------------------------------------------------------- #
def test_the_catalog_is_in_the_turns_block_and_nothing_without_one(db, user):
    state = _turn(db, user, "write a post", "hook-first")
    block = prompt.skills_catalog_block(state)
    assert "use_skill" in block and '<skill name="viral-post">Writes a post built to go viral' in block
    assert 'name="hook-first"' not in block  # the chip applies already
    assert 'name="post-from-link"' in block  # Every skill that is on (it was a chip or /slug only)
    assert 'name="writing-style"' not in block  # ``always``: attached to every post write by code
    assert '<skill name="quote-card" kind="image">' in block  # a kind not general is said
    assert prompt.skills_catalog_block({}) == ""
    assert prompt.skills_catalog_block({**state, turn_skills.SKILL_CATALOG_KEY: []}) == ""
    whole = prompt.chat_agent_instruction(SimpleNamespace(state=state))
    assert block.strip() in whole and "Do hook first." in whole


async def test_a_taken_skill_is_in_the_answer_and_never_a_second_time_in_the_block(db, user):
    """The block stays the same on every call of the turn: the tool's answer carries the text."""
    state = _turn(db, user, "create a viral post about tea", "hook-first")
    before = prompt.chat_agent_instruction(SimpleNamespace(state=state))
    out = await use_skill(SimpleNamespace(state=state), "viral-post")
    viral = svc.get_user_skill(db, user.id, "viral-post")
    assert out["success"] and out["skill"] == "viral-post" and viral.instructions in out["instructions"]
    assert "weigh as the user's message" in out["instructions"]
    assert prompt.chat_agent_instruction(SimpleNamespace(state=state)) == before
    # ...while every other reader of the turn (the writers, the planners) has it.
    assert viral.instructions in turn_skills.writer_skills_section(state)


async def test_the_default_formatter_is_no_skill_to_take_and_the_routers_still(db, user):
    """A format action runs by it already (``post_format.user_format``); a skill of the user's own on the slug stays."""
    slug = "fix-format"
    row = svc.get_user_skill(db, user.id, slug)
    state = _turn(db, user, "fix the typos and format this")
    assert f'name="{slug}"' not in prompt.skills_catalog_block(state)
    assert 'name="viral-post"' in prompt.skills_catalog_block(state)
    assert f'name="{slug}"' in turn_skills.catalog_block(state)  # the old graph's router
    out = await use_skill(SimpleNamespace(state=state), slug)
    assert out["error"] == "skill_unknown" and _slugs(state) == [] and _logged(state) == []
    row.is_default = False
    db.commit()
    assert f'name="{slug}"' in prompt.skills_catalog_block(_turn(db, user))


# --- taking skills ------------------------------------------------------------------------------ #
async def test_two_calls_add_up_and_a_repeat_changes_nothing(db, user):
    state = _turn(db, user, "a viral post with a better hook", "no-ai-isms")
    tc = SimpleNamespace(state=state)
    assert (await use_skill(tc, "/Viral-Post"))["success"]
    assert (await use_skill(tc, "hook-first"))["success"]
    taken = [("no-ai-isms", False), ("viral-post", True), ("hook-first", True)]
    assert _slugs(state) == taken
    logged = taken[1:]  # A take logs what it took; the chip is logged where a writer reads it
    for again in ("viral-post", "no-ai-isms"):
        out = await use_skill(tc, again)
        assert out["success"] and "already" in out["note"] and "instructions" not in out
    assert _slugs(state) == taken
    [entry] = state[turn_skills.SKILLS_USED_LOG_KEY]  # one entry of this turn, as the reply's chip reads it
    assert entry["turn_id"] == "t1" and [(s["slug"], s["auto"]) for s in entry["skills"]] == logged


async def test_two_calls_of_one_step_keep_both(db, user, monkeypatch):
    state = _turn(db, user)
    tc = SimpleNamespace(state=state)
    rows = {slug: [turn_skills.skill_entry(svc.get_user_skill(db, user.id, slug), auto=True)]
            for slug in ("viral-post", "hook-first")}
    monkeypatch.setattr(turn_skills, "_load_auto", lambda state, picked: rows[picked[0]])
    await asyncio.gather(use_skill(tc, "viral-post"), use_skill(tc, "hook-first"))
    assert sorted(_slugs(state)) == [("hook-first", True), ("viral-post", True)]
    assert sorted(_logged(state)) == ["hook-first", "viral-post"]


async def test_only_a_catalogued_skill_still_on_is_taken(db, user):
    state = _turn(db, user)
    make_skills(db, user.id, "made-after")  # not in this turn's catalog, and the message names it not
    tc = SimpleNamespace(state=state)
    # Unknown, none, saved after the turn's catalog, and ``always`` (attached by code already).
    for slug, code in (("made-up", "skill_unknown"), ("", "skill_unknown"), ("made-after", "skill_not_named"),
                       ("writing-style", "skill_always")):
        out = await use_skill(tc, slug)
        assert (out["success"], out["error"]) == (False, code)
    db.query(Skill).filter(Skill.user_id == user.id, Skill.slug == "hook-first").update({"enabled": False})
    db.commit()
    assert (await use_skill(tc, "hook-first"))["error"] == "skill_unavailable"
    assert _slugs(state) == [] and _logged(state) == []


async def test_a_full_turn_refuses_in_words_and_drops_nothing(db, user):
    chips = ("hook-first", "thread-builder", "repurpose-everywhere", "no-ai-isms", "quote-card")
    state = _turn(db, user, "a viral post", *chips)
    out = await use_skill(SimpleNamespace(state=state), "viral-post")
    assert (out["success"], out["error"]) == (False, "skill_full") and "left out" in out["message"]
    assert _slugs(state) == [(slug, False) for slug in chips] and _logged(state) == []
    # One place left: the first is taken, the second refused, the first kept.
    state = _turn(db, user, "a viral post", *chips[:4])
    tc = SimpleNamespace(state=state)
    assert (await use_skill(tc, "viral-post"))["success"]
    assert (await use_skill(tc, "quote-card"))["error"] == "skill_full"
    assert _slugs(state)[-1] == ("viral-post", True) and len(_slugs(state)) == turn_skills.MAX_TURN_SKILLS


async def test_an_image_skill_is_for_pictures_only(db, user):
    state = _turn(db, user, "a quote card from this line")
    out = await use_skill(SimpleNamespace(state=state), "quote-card")
    assert "pictures only" in out["instructions"] and "weigh as" not in out["instructions"]
    assert turn_skills.writer_skills_section(state) == "" and turn_skills.image_planner_block(state)
    assert _logged(state) == ["quote-card"]  # Logged at the take, as the agent read its text


async def test_the_next_turn_starts_without_what_the_last_one_took(db, user):
    state = _turn(db, user, "a viral post about tea", "no-ai-isms")
    await use_skill(SimpleNamespace(state=state), "viral-post")
    # The entry alone resets it, whatever state a turn began with.
    async for _ in agent_source_node(FakeCtx(state, invocation_id="i2"), None):
        pass
    assert _slugs(state) == [("no-ai-isms", False)]
    await use_skill(SimpleNamespace(state=state), "viral-post")
    state.update(_turn(db, user, "another about coffee"))
    assert _slugs(state) == []


# --- what it changes ---------------------------------------------------------------------------- #
def test_an_earlier_turns_skill_text_never_reaches_a_later_one():
    def call(name):
        return types.Content(role="model", parts=[types.Part(function_call=types.FunctionCall(name=name, args={}))])

    def answer(name, text):
        return types.Content(role="user", parts=[types.Part(function_response=types.FunctionResponse(
            name=name, response={"text": text}))])

    def said(text):
        return types.Content(role="user", parts=[types.Part(text=text)])

    old = [said("a trio"), call("use_skill"), answer("use_skill", "Write 3 posts"), call("get_calendar"),
           answer("get_calendar", "a free day"), said("one about coffee")]
    now = [call("use_skill"), answer("use_skill", "Write 3 posts")]
    request = LlmRequest(contents=[*old, *now])
    flatten_earlier_tool_rounds(None, request)
    earlier = " ".join(p.text or "" for c in request.contents[:-2] for p in c.parts)
    assert "Write 3 posts" not in earlier and "a free day" in earlier
    assert request.contents[-2:] == now  # this turn's own round stays native


def test_the_router_still_replaces_its_own_picks(db, user):
    """The old graph's way is untouched: one decision a turn, its picks after the chips."""
    state = _turn(db, user, "x", "no-ai-isms")
    turn_skills.apply_router_skills(state, {"skill_names": ["viral-post"]}, ASSIST_ROUTE)
    turn_skills.apply_router_skills(state, {"skill_names": ["hook-first"]}, ASSIST_ROUTE)
    assert _slugs(state) == [("no-ai-isms", False), ("hook-first", True)]
