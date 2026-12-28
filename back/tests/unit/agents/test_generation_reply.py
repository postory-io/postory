"""(findings 2 and 3): a generation's answer never names the choice a field beat nor keeps a
progress line, and a typed ``/slug`` of a skill that is on, the default Fix & Format too, is the agent's to take."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agents import generation_turn as gt
from app.agents import model_config
from app.agents.generation_facts import ended, note_reply, note_said
from app.agents.graph.agent_v2 import prompt
from app.agents.graph.agent_v2.apply_tool import BATCH_KEY, apply_actions
from app.agents.graph.agent_v2.generation_rules import generation_block
from app.agents.graph.agent_v2.tools import use_skill
from app.agents.shared import turn_skills
from app.agents.shared.constants import TURN_RECORD_KEY
from app.agents.shared.turn_skills import named_skills
from app.models.skill import Skill
from app.schemas.session import SendMessageRequest
from app.services import elements
from app.services import skills as svc
from app.services.sessions.turn_skills import turn_skills_delta
from tests.factories import make_user
from tests.factories.skills import make_skills
from tests.support.fakes.graph import FakeCtx
from tests.unit.agents.test_generation_turn import GEN, _create, _turn as _generation, rows  # noqa: F401  (fixture)

ROWS = {
    "sonnet": {"provider": "anthropic", "api_name": "claude-sonnet-5-6", "name": "Claude Sonnet 5.6"},
    "grok": {"provider": "openrouter", "api_name": "x-ai/grok-4.7", "name": "Grok 4.7"},
    "opus": {"provider": "anthropic", "api_name": "claude-opus-5-6", "name": "Claude Opus 5.6"},
}


@pytest.fixture(autouse=True)
def _rows(monkeypatch):
    monkeypatch.setattr(turn_skills, "_stamp_used", lambda ids: None)
    monkeypatch.setattr(elements, "stamp_used", lambda ids: None)
    monkeypatch.setattr(model_config, "_model_configs", {k: dict(v) for k, v in ROWS.items()})
    monkeypatch.setattr(model_config, "_configs_loaded", True)


@pytest.fixture
def user(db):
    user = make_user(db)
    svc.list_user_skills(db, user.id)
    make_skills(db, user.id)
    return user


def _turn(db, user, message, chips=None, state=None, **sent) -> dict:
    """A Home turn's state as the send writes it; ``chips`` None: a request with no ``skill_ids`` key."""
    if chips is not None:
        sent["skill_ids"] = [svc.get_user_skill(db, user.id, slug).id for slug in chips]
    state = dict(state or {})
    delta = turn_skills_delta(db, user, SimpleNamespace(state=state), SendMessageRequest(message=message, **sent))
    return {**state, "_user_id": str(user.id), "_turn_message": message, "_turn_sent_message": message, "posts": [],
            TURN_RECORD_KEY: {"task_id": "t1"}, "_connected_accounts": [], **delta}


def _set(db, user, slug, **fields) -> Skill:
    row = svc.get_user_skill(db, user.id, slug)
    for key, value in fields.items():
        setattr(row, key, value)
    db.commit()
    return row


async def _skill(state, slug):
    return await use_skill(SimpleNamespace(state=state), slug)


def _active(state) -> list[tuple]:
    return [(s["slug"], s["auto"]) for s in state[turn_skills.ACTIVE_SKILLS_KEY] or []]


# ─── the reply ───────────────────────────────────────────────────────────────────────────────────────
def test_the_answer_is_what_was_done_and_not_the_progress_line():
    events = [{"content": "Writing one post with Grok."}, {"content": "Wrote post 1."}]
    state = _generation()
    assert note_reply(state, "Wrote post 1.") == "Wrote post 1."
    delta = ended(state, [], {}, events)
    assert gt.answer_facts(delta, GEN)["message"] == "Wrote post 1."
    assert set(delta[gt.FACTS_KEY][GEN]) == {"posts", "skills", "message"}
    # A question or a chat answer is the run's own text.
    assert gt.answer_facts(ended(_generation(), [], {}, events[:1]), GEN)["message"] == "Writing one post with Grok."
    web = _generation(generation=None, mcp=False)
    assert note_reply(web, "Wrote post 1.") == "Wrote post 1." and gt.FACTS_KEY not in web
    # The agent's own message of the batch leads it: what it offers next (a carousel, a Pin, a video).
    offered = _generation()
    note_said(offered, "Writing 3 posts. I can also make an Instagram carousel (73 credits).")
    note_reply(offered, "Wrote post 1.")
    assert gt.answer_facts(ended(offered, [], {}, events), GEN)["message"] == (
        "Writing 3 posts. I can also make an Instagram carousel (73 credits).\n\nWrote post 1.")


def test_the_agent_is_told_what_holds():
    block = generation_block(_generation(model="sonnet", post_type="listicle", count=2, image={"aspect": "4:5"},
                                         language={"slug": "german", "name": "German"}))
    for part in ("model Claude Sonnet 5.6 (sonnet)", "post_type listicle", "language German", "count 2", "aspect 4:5",
                 "never name another choice"):
        assert part in block, part
    assert "never name another choice" not in generation_block(_generation())


@pytest.mark.parametrize("message, kept", [("using grok, coffee", ""), ("write about coffee", "Writing a post.")])
async def test_a_batch_a_field_beat_keeps_no_line_of_its_own(db, message, kept):
    action = _create(model="grok", model_quote="using grok") if not kept else _create()
    ctx = FakeCtx(state=_generation(message, model="sonnet"))
    ctx.session = type("S", (), {"events": [], "id": "s"})()
    ctx.invocation_id = "i"
    out = await apply_actions(ctx, actions=[action], message="Writing a post.", reply_language="English")
    assert out["status"] == "ok", out
    assert ctx.state[BATCH_KEY]["message"] == kept


# ─── a typed /slug ───────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("message", ["Write about tea, /fix-format.", "/fix-format write about tea", "Tea (/fix-format)"])
async def test_the_typed_formatter_is_taken(db, user, message):
    state = _turn(db, user, message)
    assert "fix-format" in prompt.skills_catalog_block(state).split("stands in this message", 1)[1]
    assert (await _skill(state, "fix-format"))["success"] and _active(state) == [("fix-format", False)]
    run = _turn(db, user, message)
    run["_turn"] = {"task_id": "t1", "mcp_run": True, "generation_id": GEN}
    assert (await _skill(run, "/fix-format"))["success"]


async def test_the_formatters_name_in_words_or_off_or_a_removed_chip_is_none(db, user):
    for message, sent in (("fix & format post 1", {}), ("fix format post 1", {}), ("/fix-format tea", {"chips": []})):
        assert named_skills(_turn(db, user, message, **sent)) == [], message
    assert not turn_skills.active_skills(_turn(db, user, "delete the skill /fix-format"))
    _set(db, user, "fix-format", enabled=False)
    assert named_skills(_turn(db, user, "/fix-format tea")) == []


async def test_a_mark_after_the_slug_is_no_removed_chip(db, user):
    """The composer makes no chip of "/post-from-thoughts," so none was removed (holds for a bare one)."""
    marked = _turn(db, user, "Tea, /post-from-thoughts, short", [])
    assert [n["slug"] for n in named_skills(marked)] == ["post-from-thoughts"]
    assert (await _skill(marked, "post-from-thoughts"))["success"]
    # A removed chip names nothing; the skill stays in the catalog, chosen only by its "when to use".
    assert named_skills(_turn(db, user, "Tea /post-from-thoughts", [])) == []


async def test_a_typed_catalog_skill_is_named_and_the_users_own_pick(db, user):
    state = _turn(db, user, "Tea, /hook-first.")
    assert [n["slug"] for n in named_skills(state)] == ["hook-first"]
    assert (await _skill(state, "hook-first"))["success"] and _active(state) == [("hook-first", False)]
    assert named_skills(_turn(db, user, "hook first, then tea")) == []  # by its words the catalog's alone


async def test_a_generations_left_out_skill_is_in_its_warnings(db, user):
    _set(db, user, "post-from-thoughts", enabled=False)
    state = _turn(db, user, "Use Post from my thoughts: tea")
    state["_turn"] = {"task_id": "t1", "mcp_run": True, "generation_id": GEN}
    assert "`use_skill` with it all the same" in generation_block(state)
    assert (await _skill(state, "post-from-thoughts"))["error"] == "skill_off"
    assert gt.answer_facts(state, GEN)["warnings"] == [
        {"code": "skill_left_out", "field": "skills", "used": "off", "words": "post-from-thoughts"}]
