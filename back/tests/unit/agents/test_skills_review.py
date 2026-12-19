"""The Codex review fixes of skills (A): shared requirements survive into
versions, a router pick is the row it was shown for, every
writer of an edit reads the same instructions, a translation's versions take no skill,
the planners see shape skills, every image skill reaches the image model, a new chat's
skills resolve at its first turn, and the log is keyed by the turn. No model is called."""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

import pytest

from app.agents.graph.pipeline.schemas import EditOperation, EditPlan, PostPlan, WriterOutput
from app.agents.graph.pipeline.versions import account_instructions, base_account_instructions, build_versions
from app.agents.shared import turn_skills
from app.models.skill import Skill
from app.schemas.session import CreateSessionRequest, SendMessageRequest
from app.services import skills as svc
from app.services.sessions.chat import build_turn_state_delta
from app.services.sessions.create import build_initial_state
from tests.factories import make_user as _make_user
from tests.support.fakes.graph import FakeCtx
from tests.factories.skills import make_skills


def make_user(db):
    """A user whose default is seeded, as the app's first read seeds it, with skills of
    their own under the old defaults' slugs."""
    user = _make_user(db)
    svc.list_user_skills(db, user.id)
    make_skills(db, user.id)
    return user


def _entry(slug, kind="general", *, instructions=None, source=None):
    return {"id": f"id-{slug}", "slug": slug, "name": slug.title(), "kind": kind,
            "instructions": instructions or f"do {slug}", "auto": False, **({"source": source} if source else {})}


# ───: shared requirements are never taken out of a version ──────────────
SIGN_OFF = "End every post with the exact line: — sent with Postory"
POST = {"post": "Small teams ship faster. — sent with Postory", "parts": None}
ACCOUNTS = [("x-1", "x", {}), ("th-1", "threads", {"username": "th", "writer_instructions": "Use lowercase only."})]


def _versions(state):
    seen: list[tuple[str, str]] = []

    async def write(brief, run_id, target):
        seen.append((run_id, brief))
        return None  # the adapter fails: the fallback is what is saved

    outcome = asyncio.run(build_versions(
        POST, ACCOUNTS, write=write, instructions=account_instructions(state),
        base_instructions=base_account_instructions(state, shared=False),
        account_only=account_instructions(state, shared=False)))
    return seen, outcome


def test_a_shared_skill_sign_off_makes_no_neutral_call_and_stays_in_the_fallback():
    # The main account has no instructions of its own, the Threads one has: before, the
    # skill made the base non-empty and a neutral call stripped its sign-off.
    state = {"social_connection_id": "x-1", "social_connection_platform": "x", "_social_connection_data": {},
             turn_skills.ACTIVE_SKILLS_KEY: [_entry("sign-off", instructions=SIGN_OFF)]}
    seen, outcome = _versions(state)
    assert not any(run_id.endswith("-base") for run_id, _ in seen)
    assert all("not this account's" not in brief for _, brief in seen)
    assert all(SIGN_OFF in brief and "Use lowercase only." in brief for _, brief in seen)
    # No version written: Threads takes the shared text, its sign-off whole.
    assert not (outcome.settings.get("th-1") or {}).get("parts_override")


def test_only_the_main_accounts_own_instructions_are_taken_out():
    state = {"social_connection_id": "x-1", "social_connection_platform": "x",
             "_social_connection_data": {"writer_instructions": "End with BANANA."},
             "_agent_preferences": {"writer_preferences": {"enabled": True, "content": "Mention Postory once."}},
             turn_skills.ACTIVE_SKILLS_KEY: [_entry("sign-off", instructions=SIGN_OFF)]}
    seen, _ = _versions(state)
    base = [brief for run_id, brief in seen if run_id.endswith("-base")]
    assert len(base) == 1 and "End with BANANA." in base[0]
    assert SIGN_OFF not in base[0] and "Mention Postory once." not in base[0]
    adapt = [brief for run_id, brief in seen if not run_id.endswith("-base")]
    assert all(SIGN_OFF in brief and "Mention Postory once." in brief for brief in adapt)


# ───: a router pick is the row the catalog showed ───────────────────────
def test_the_catalog_carries_ids_and_a_pick_rechecks_always_and_the_slug(db):
    user = make_user(db)
    delta = build_turn_state_delta(db, user, "sid", SimpleNamespace(state={}), SendMessageRequest(message="x"))
    catalog = delta[turn_skills.SKILL_CATALOG_KEY]
    hook = svc.get_user_skill(db, user.id, "hook-first")
    shown = next(c for c in catalog if c["slug"] == "hook-first")
    assert (shown["id"], shown["description"]) == (str(hook.id), hook.description)

    # Made ``always`` while the router ran (attached by code from then on): not applied as a pick.
    hook.always = True
    db.commit()
    assert turn_skills.load_picked(str(user.id), ["hook-first"], catalog) == []
    # Deleted and its slug reused by a skill the router never saw: not applied.
    db.delete(hook)  # a default is never deleted through the service: gone as a row
    db.commit()
    db.add(Skill(id=uuid.uuid4(), user_id=user.id, name="Hook", slug="hook-first", description="d",
                 instructions="OTHER"))
    db.commit()
    assert turn_skills.load_picked(str(user.id), ["hook-first"], catalog) == []
    # A pick the catalog holds with its id applies.
    ai = next(c for c in catalog if c["slug"] == "no-ai-isms")
    assert [s["id"] for s in turn_skills.load_picked(str(user.id), ["no-ai-isms"], catalog)] == [ai["id"]]


# ───: at most five skills a turn ────────────────────────────────────────
def test_the_api_refuses_only_a_request_of_more_than_five():
    SendMessageRequest(message="x", skill_ids=[uuid.uuid4() for _ in range(5)])
    with pytest.raises(ValueError):
        SendMessageRequest(message="x", skill_ids=[uuid.uuid4() for _ in range(6)])


# ───: every writer of an edit reads the same instructions ───────────────
EDIT_STATE = {"social_connection_id": "x-1", "_social_connection_data": {"writer_instructions": "Write in lowercase."},
              "_agent_preferences": {"writer_preferences": {"enabled": True, "content": "End with — Postory"}},
              turn_skills.ACTIVE_SKILLS_KEY: [_entry("sign-off", instructions=SIGN_OFF)]}


def test_a_rewrite_reads_the_creators_instructions_and_the_skills():
    from app.agents.graph.pipeline.edit_briefs import edit_skills

    rewrite = edit_skills(EDIT_STATE, EditOperation(post_id="p1", op="rewrite", instruction="punchier"), {"id": "p1"})
    assert "Write in lowercase." in rewrite and "— Postory" in rewrite and SIGN_OFF in rewrite
    polish = edit_skills(EDIT_STATE, EditOperation(post_id="p1", op="polish", instruction="typos"), {"id": "p1"})
    assert SIGN_OFF in polish and "Write in lowercase." not in polish and "— Postory" not in polish


def test_the_last_shrink_attempt_keeps_the_edits_requirements():
    from app.agents.graph.pipeline.edit_briefs import _build_shrink_brief

    brief = _build_shrink_brief("long text", None, 100, "100 characters", "x", keep=SIGN_OFF)
    assert SIGN_OFF in brief and brief.index(SIGN_OFF) < brief.index("## Text to shorten")
    assert "Requirements" not in _build_shrink_brief("long text", None, 100, "100 characters", "x")


def test_the_thread_planner_reads_the_creators_instructions(monkeypatch):
    from app.agents.graph.pipeline import thread_edits

    monkeypatch.setattr(thread_edits.turn_skills, "record_used", lambda state, kinds: None)
    state = {**EDIT_STATE, "posts": [{"id": "p1", "post": "a", "parts": ["a", "b"], "is_thread": True}],
             "_turn_message": "add a part"}
    payload = thread_edits.thread_context_node(FakeCtx(state), None).output
    assert "Write in lowercase." in payload and "— Postory" in payload and SIGN_OFF in payload


# ───: a translation's versions take no skill ────────────────────────────
async def test_a_translations_versions_take_no_skill():
    from app.agents.graph.pipeline.edit_versions import refresh_edited_versions
    from app.services.sessions.accounts import CONTEXTS_KEY

    briefs: list[str] = []

    async def write(brief, run_id, target):
        briefs.append(brief)
        return WriterOutput(text="Нова версія.")

    async def no_style(*_):
        return ""

    state = {"social_connection_id": "x-1", "social_connection_platform": "x", "_social_connection_data": {},
             "social_connection_ids": ["x-1", "th-1"],
             CONTEXTS_KEY: {"th-1": {"platform": "threads", "username": "th", "text_limit": 500}},
             "posts": [{"id": "p1", "post": "Hello.", "parts": None}],
             "_pending_post:p2": {"id": "p2", "post": "Привіт.", "parts": None, "translated_from": "p1"},
             turn_skills.ACTIVE_SKILLS_KEY: [_entry("rewrite-it", instructions="REWRITE IT ALL")]}
    await refresh_edited_versions(FakeCtx(state), write=write, style=no_style)
    # Threads takes the translation itself by code: no writer, so no skill either.
    assert all("REWRITE IT ALL" not in b for b in briefs)


# ───: the planners see the turn's skills ────────────────────────
def test_the_create_planner_block_plans_structure_by_general_skills_only():
    state = {turn_skills.ACTIVE_SKILLS_KEY: [_entry("thread-builder", instructions="TURN IT INTO A THREAD"),
                                             _entry("quote-card", "image", instructions="4:5 PORTRAIT")]}
    block = turn_skills.planner_skills_block(state)
    general, image = block.split("<image-skills>")
    # R2-08: the structure block holds the general skill; the image one only its own, aspect-only part.
    assert "TURN IT INTO A THREAD" in general and "4:5 PORTRAIT" not in general
    assert "4:5 PORTRAIT" in image and "only for the shape (image_aspect)" in general
    # R2-02: no skill decides whether a picture is made.
    assert "never whether a picture is made" in block and "media_request" in block
    only_image = {turn_skills.ACTIVE_SKILLS_KEY: [_entry("quote-card", "image", instructions="4:5 PORTRAIT")]}
    assert "<user-skills>" not in turn_skills.planner_skills_block(only_image)
    assert turn_skills.planner_skills_block({}) == ""


# ─── R2-02: a skill never makes a paid image ──────────────────────────────────
def test_a_create_draws_with_skills_only_on_the_users_own_image_ask():
    from app.agents.graph.pipeline.create_place import image_asked

    skills = {turn_skills.ACTIVE_SKILLS_KEY: [_entry("quote-card", "image")]}
    asked = {**skills, "_turn_message": "write a post about coffee with an AI image"}
    assert image_asked(asked, {"media_request": "generate", "image_quote": "with an AI image"})
    plain = {**skills, "_turn_message": "write a post about coffee"}
    assert not image_asked(plain, {"media_request": "generate", "image_quote": ""})
    assert not image_asked(plain, {"media_request": "generate", "image_quote": "a quote card image"})
    # A turn with no skills keeps the planner's read.
    assert image_asked({"_turn_message": "a post"}, {"media_request": "generate"})
    assert PostPlan(brief="b", image_quote="  with an image ").image_quote == "with an image"


def test_the_create_planner_prompt_stays_static_and_plans_a_shape_skill():
    """The skills go in the planner's input, never its instruction: the instruction holds no
    user's text, only its fixed sections (leaves out those with no input)."""
    from types import SimpleNamespace

    from app.agents.graph.pipeline.planner import create_post_planner
    from app.agents.graph.pipeline.planner_prompt import _PLANNER_INSTRUCTION, planner_instruction

    assert create_post_planner().instruction is planner_instruction
    text = planner_instruction(SimpleNamespace(state={"_turn_message": "SKILL-TEXT"}))
    assert "## user skills" in text and "SKILL-TEXT" not in text
    assert all(line in _PLANNER_INSTRUCTION for line in text.splitlines())


def test_the_edit_planner_payload_carries_image_skills_and_plans_carry_an_aspect():
    from app.agents.graph.pipeline.edit_planner_recovery import edit_planner_payload

    state = {"posts": [], "_turn_message": "a picture for it",
             turn_skills.ACTIVE_SKILLS_KEY: [_entry("quote-card", "image", instructions="4:5 PORTRAIT")]}
    assert "4:5 PORTRAIT" in edit_planner_payload(state)
    assert PostPlan(brief="b", image_aspect="4:5").image_aspect == "4:5"
    assert PostPlan(brief="b", image_aspect="3:2").image_aspect is None
    assert EditPlan(image_aspect="16:9").image_aspect == "16:9"
    assert EditPlan(image_aspect="none").image_aspect is None


# ───: every image skill reaches the image model ─────────────────────────
def test_a_long_skill_never_pushes_another_out_of_the_image_guidance():
    state = {turn_skills.ACTIVE_SKILLS_KEY: [_entry("long", instructions="word " * 1600),
                                             _entry("square", "image", instructions="SQUARE CROP")]}
    guidance = turn_skills.image_guidance(state)
    assert len(guidance) <= turn_skills.IMAGE_GUIDANCE_MAX
    assert "SQUARE CROP" in guidance and "Long: word" in guidance


def test_short_skills_stay_whole_and_the_long_ones_share_the_rest_of_the_image_budget():
    short = "S" * 300
    state = {turn_skills.ACTIVE_SKILLS_KEY: [_entry("one", instructions="A" * 3000), _entry("short", "image",
             instructions=short), _entry("two", "image", instructions="B" * 3000)]}
    guidance = turn_skills.image_guidance(state)
    lines = guidance.split("\n")[3:]
    assert len(guidance) == turn_skills.IMAGE_GUIDANCE_MAX
    assert lines[1] == f"- Short: {short}"  # whole, never cut to an even third
    assert abs(len(lines[0]) - len(lines[2])) <= 1 and len(lines[0]) > turn_skills.IMAGE_GUIDANCE_MAX // 3
    assert turn_skills._fair_caps([10, 50, 50], 70) == [10, 30, 30]
    assert turn_skills._fair_caps([5, 5], 100) == [5, 5]


# ───: a new chat's skills resolve at its first turn ─────────────────────
def test_a_skill_deleted_or_turned_off_before_the_first_send_never_applies(db):
    user = make_user(db)
    hook = svc.get_user_skill(db, user.id, "hook-first")
    ai = svc.get_user_skill(db, user.id, "no-ai-isms")
    thread = svc.get_user_skill(db, user.id, "thread-builder")
    state = build_initial_state(db, CreateSessionRequest(message="x", skill_ids=[hook.id, ai.id, thread.id]),
                                user, "sid")
    assert state[turn_skills.CREATE_SKILLS_KEY] == [str(hook.id), str(ai.id), str(thread.id)]
    assert turn_skills.TURN_SKILLS_KEY not in state  # ids, never a snapshot

    db.delete(hook)  # a default is never deleted through the service: gone as a row
    db.commit()
    ai.enabled = False  # A video one applies in the chat now; off applies nowhere
    thread.instructions = "EDITED SINCE"
    db.commit()
    first = build_turn_state_delta(db, user, "sid", SimpleNamespace(state=state), SendMessageRequest(message="x"))
    chosen = first[turn_skills.TURN_SKILLS_KEY]
    assert [s["slug"] for s in chosen] == ["thread-builder"] and chosen[0]["instructions"] == "EDITED SINCE"
    assert first[turn_skills.CREATE_SKILLS_KEY] is None


async def test_a_first_turn_whose_dispatch_fails_keeps_its_skills_for_the_retry(monkeypatch):
    from app.services.sessions import chat

    writes: list[dict] = []

    async def update(user_id, session_id, delta, with_events=False):
        writes.append(delta)

    monkeypatch.setattr(chat, "update_session_state", update)
    session = SimpleNamespace(state={
        turn_skills.CREATE_SKILLS_KEY: ["a", "b"], "_pending_shown_message": "the app's request"})
    await chat._keep_first_turn_skills("u", "sid", session, True, "/hook-first tea")
    # The text as sent, slug whole, for "Put it in the message box".
    # What the chat shows goes back to what waited before this turn.
    assert writes == [{"_unsent_message": "/hook-first tea", "_pending_shown_message": "the app's request",
                       turn_skills.CREATE_SKILLS_KEY: ["a", "b"]}]
    await chat._keep_first_turn_skills("u", "sid", session, False, "tea")  # nothing consumed yet
    assert len(writes) == 1
    await chat._keep_first_turn_skills("u", "sid", SimpleNamespace(state={}), True, "tea")
    assert writes[1] == {"_unsent_message": "tea", "_pending_shown_message": None}


# ───/14: the log is keyed by the turn ───────────────────────────────────
def test_the_log_is_one_entry_per_turn_keyed_by_its_task_id(monkeypatch):
    monkeypatch.setattr(svc, "mark_used", lambda db, ids: None)
    state = {"_turn": {"task_id": "t1"}, turn_skills.ACTIVE_SKILLS_KEY: [_entry("a")]}
    turn_skills.record_used(state, turn_skills.TEXT_KINDS)
    state[turn_skills.SKILLS_RECORDED_KEY] = None  # a later reader of the same turn, the marker reset
    state[turn_skills.ACTIVE_SKILLS_KEY] = [_entry("a"), _entry("b", "image")]
    turn_skills.record_used(state, turn_skills.IMAGE_KINDS)
    state["_turn"] = {"task_id": "t2"}
    turn_skills.record_used(state, turn_skills.TEXT_KINDS)
    log = state[turn_skills.SKILLS_USED_LOG_KEY]
    assert [(e["turn_id"], [s["slug"] for s in e["skills"]]) for e in log] == [("t1", ["a", "b"]), ("t2", ["a"])]
    assert all("ts" not in e for e in log)
