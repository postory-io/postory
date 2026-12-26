"""``generate_post`` / ``get_generation`` and their ``/api/v1`` routes: what a call is refused
for uncharged, what its turn is given, replay, ``reply_to``, polling, and the answer read from the record.

The turn is the chat's own path (``create_chat_session``, ``dispatch_turn``) with ``studio_stub_turn``'s canned
writer, whose posts go through the real placement, receipts and bill. Only the ADK session store is an in-memory
fake (``sessions``) and Redis is ``fakeredis``. No model is called.
"""

from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastmcp.exceptions import ToolError

from app.agents.generation_turn import TURN_KEY
from app.mcp import generation_ops, generation_options
from app.mcp.oauth_provider import MCP_SCOPES
from app.models.agent_request import AgentRequest
from app.models.post import Post
from app.models.post_generation import PostGeneration
from app.models.scheduled_post import ScheduledPost
from app.services import api_keys, reference
from tests.factories import make_bluesky_connection, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.support.generations import ends
from tests.unit.mcp._caller import as_caller
from tests.factories.credits import grant_channels

pytestmark = pytest.mark.db

_AT = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _error(raised) -> dict:
    return json.loads(str(raised.value))


@pytest.fixture()
def sessions(monkeypatch):
    """An in-memory ADK session store behind every function the run touches."""
    # Route modules bind adk_session names at import; loaded first under this patch
    # (generation_ops imports them lazily) they would keep the fake for the whole process.
    import app.api.routes.sessions  # noqa: F401
    from app.services import adk_session
    from app.services.sessions import chat, create

    store: dict[str, SimpleNamespace] = {}

    async def create_session(user_id, state=None, session_id=None):
        store[session_id] = SimpleNamespace(user_id=str(user_id), state=dict(state or {}), user_events=[],
                                            last_update_time=time.time())
        return store[session_id]

    async def get_session(user_id, session_id, with_events=False):
        found = store.get(session_id)
        return found if found is not None and found.user_id == str(user_id) else None

    async def update_session_state(user_id, session_id, delta, with_events=False, **_kw):
        store[session_id].state.update(delta)
        store[session_id].last_update_time = time.time()

    async def append_user_message(user_id, session_id, text, state_delta=None, **_kw):
        store[session_id].user_events.append({"text": text, "state_delta": dict(state_delta or {})})
        store[session_id].state.update(state_delta or {})
        store[session_id].last_update_time = time.time()
        return True

    async def append_assistant_message(user_id, session_id, text, state_delta=None, **kw):
        store[session_id].state.update(state_delta or {})
        return True

    monkeypatch.setattr(create, "create_session", create_session)
    monkeypatch.setattr(chat, "update_session_state", update_session_state)
    for name, fn in (("get_session", get_session), ("update_session_state", update_session_state),
                     ("append_user_message", append_user_message),
                     ("append_assistant_message", append_assistant_message)):
        monkeypatch.setattr(adk_session, name, fn)
    async def delete_session(user_id, session_id):
        return store.pop(session_id, None) is not None

    monkeypatch.setattr(adk_session, "delete_session", delete_session)
    return store


@pytest.fixture()
def stack(db, monkeypatch, fake_redis, sessions):
    """X (Premium) and Bluesky, no default; credits plenty; stub turn on; one bought account slot, so neither
    is plan-suspended."""
    from app.config import settings
    from app.services.sessions import chat

    monkeypatch.setattr(settings, "studio_stub_turn", True)
    monkeypatch.setattr(generation_ops, "WAIT_S", 0)
    monkeypatch.setattr(chat, "check_chat_credits", lambda db_, user_, model=None: None)
    monkeypatch.setattr("app.services.plan_limits.credit_gates.credits_remaining", lambda db_, user_: 500.0)
    reference._cache.clear()
    user = make_user(db)
    grant_channels(db, user)
    x = make_x_connection(db, user, platform_user_id="1", platform_username="me_x",
                          verified_type="blue", created_at=_AT)
    bluesky = make_bluesky_connection(db, user, platform_username="me.bsky.social",
                                      created_at=_AT + timedelta(seconds=1))
    db.commit()
    grant_id = as_caller(monkeypatch, db, user)
    yield SimpleNamespace(user=user, x=x, bluesky=bluesky, grant_id=grant_id, sessions=sessions)
    reference._cache.clear()


async def _generate(**kw):
    from app.mcp.tools_generation import generate_post

    if kw.get("image") is not None:
        kw["image"] = generation_options.GenerationImage(**kw["image"])
    return await generate_post(**{"request": "A post about tea", **kw})


async def _get(**kw):
    from app.mcp.tools_generation import get_generation

    return await get_generation(**{"wait_s": 0, **kw})


async def _refused(**kw) -> dict:
    with pytest.raises(ToolError) as raised:
        await _generate(**kw)
    return _error(raised)


def _drafts(db, user) -> list[Post]:
    db.expire_all()
    return db.query(Post).filter(Post.user_id == user.id, Post.status == "draft").all()


def _rows(db, user) -> list[PostGeneration]:
    db.expire_all()
    return db.query(PostGeneration).filter(PostGeneration.user_id == user.id).order_by(PostGeneration.created_at).all()


def _nothing_ran(db, stack) -> bool:
    return (not stack.sessions and not _drafts(db, stack.user)
            and db.query(AgentRequest).filter(AgentRequest.user_id == stack.user.id).count() == 0)


async def _queued(monkeypatch, **kw) -> dict:
    """A generation whose turn waits in the queue (no stub run)."""
    from app.config import settings
    from app.services import turn_queue

    monkeypatch.setattr(settings, "studio_stub_turn", False)
    monkeypatch.setattr(turn_queue, "enqueue", lambda payload: None)
    return await _generate(**kw)


# --------------------------------------------------------------------------- #
# The run and its answer
# --------------------------------------------------------------------------- #
async def test_a_scheduled_post_is_shown_as_scheduled(db, stack):
    body = await _generate(connection_ids=[str(stack.x.id)])
    [post] = _drafts(db, stack.user)
    post.status, post.event_date = "scheduled", datetime(2026, 12, 1, 8, tzinfo=timezone.utc)
    # Its time is its earliest waiting delivery's, never the save's; a cancelled one is none.
    for day, status, conn in ((4, "cancelled", stack.x), (6, "pending", stack.bluesky), (5, "pending", stack.x)):
        db.add(ScheduledPost(post_id=post.id, user_id=stack.user.id, social_connection_id=conn.id, status=status,
                             scheduled_at=datetime(2026, 12, day, 9, tzinfo=timezone.utc)))
    db.commit()

    [draft] = (await _get(generation_id=body["generation_id"]))["drafts"]
    assert draft["status"] == "scheduled" and draft["at"].startswith("2026-12-05T09:00")


async def test_nothing_saved_is_a_question_and_free(db, stack, monkeypatch):
    monkeypatch.setattr("app.services.sessions.stub_turn._place_stub_posts", lambda *a: None)
    body = await _generate(connection_ids=[str(stack.x.id)])
    assert (body["status"], body["drafts"], body["credits"]["total"]) == ("needs_input", [], 0.0)
    assert body["hint_id"] == "generation_question"


async def test_the_fields_reach_the_turn_as_the_catalogue_names_them(db, stack, monkeypatch):
    from app.services.images.models import DEFAULT_MODEL

    catalogue = generation_options.catalogue(db)
    model = catalogue["models"][0] if catalogue["models"] else None
    body = await _queued(
        monkeypatch, connection_ids=[str(stack.bluesky.id), str(stack.x.id)], post_type="Thread", max_chars=200, count=3,
        web_search=False, image={"model": DEFAULT_MODEL}, sources=["  facts  ", " "],
        **({"model": model["name"].upper()} if model else {}),
    )

    turn = stack.sessions[body["generation_id"]].state[TURN_KEY]
    assert turn["sources"] == ["facts"] and turn["may_schedule"] is True
    assert turn["fields"] == {
        "post_type": "thread", "max_chars": 200, "count": 3, "web_search": False, "image": {"model": DEFAULT_MODEL},
        "connection_ids": [str(stack.bluesky.id), str(stack.x.id)], **({"model": model["slug"]} if model else {}),
    }
    assert str(stack.sessions[body["generation_id"]].state["social_connection_id"]) == str(stack.bluesky.id)


async def test_skills_by_slug_or_name_reach_the_turn(db, stack, monkeypatch):
    from app.agents.shared.turn_skills import TURN_SKILLS_KEY
    from app.services import skills as skills_service

    skills_service.ensure_seeded(db, stack.user.id)
    first, second = [s for s in skills_service.list_user_skills(db, stack.user.id) if s.enabled and s.kind == "general"][:2]
    body = await _queued(monkeypatch, connection_ids=[str(stack.x.id)], skills=[first.slug, second.name.upper()])
    state = stack.sessions[body["generation_id"]].state
    assert state[TURN_KEY]["fields"]["skills"] == [str(first.id), str(second.id)]
    assert {s["id"] for s in state[TURN_SKILLS_KEY]} == {str(first.id), str(second.id)}


@pytest.mark.parametrize("scopes,may", [(None, True), (["postory:read", "postory:drafts"], False)])
async def test_the_publish_scope_alone_lets_words_schedule(db, stack, monkeypatch, scopes, may):
    as_caller(monkeypatch, db, stack.user, scopes=scopes or MCP_SCOPES)
    body = await _queued(monkeypatch, connection_ids=[str(stack.x.id)])
    assert stack.sessions[body["generation_id"]].state[TURN_KEY]["may_schedule"] is may


async def test_publishing_switched_off_schedules_nothing(db, stack, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "mcp_publish_enabled", False)
    body = await _queued(monkeypatch, connection_ids=[str(stack.x.id)])
    assert stack.sessions[body["generation_id"]].state[TURN_KEY]["may_schedule"] is False


async def test_read_scope_alone_runs_nothing(db, stack, monkeypatch):
    as_caller(monkeypatch, db, stack.user, scopes=["postory:read"])
    assert (await _refused())["code"] in ("insufficient_scope", "scope_required")
    assert _nothing_ran(db, stack) and not _rows(db, stack.user)


# --------------------------------------------------------------------------- #
# Refused, uncharged
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("field", ["model", "post_type", "language", "image"])
async def test_a_choice_postory_does_not_offer_is_refused_with_the_allowed(db, stack, field):
    body = await _refused(connection_ids=[str(stack.x.id)], idempotency_key="k1",
                          **{field: {"model": "nope"} if field == "image" else "nope"})
    assert (body["code"], body["field"]) == ("invalid_argument", field) and "allowed" in body
    # A client that shows only the message (n8n: the body is under Error details) still sees what to send.
    slugs = ([m["id"] for m in body["allowed"]["models"]] if field == "image"
             else [c["slug"] for c in body["allowed"]])
    assert all(slug in body["message"] for slug in slugs[:generation_options.NAMED_MAX])
    assert body["message"].endswith("(all in `allowed`).")
    assert _nothing_ran(db, stack)
    [row] = _rows(db, stack.user)
    assert (row.status, row.refusal_code, row.client_key) == ("failed", "invalid_argument", None)
    # The key is free for the corrected call.
    assert (await _generate(connection_ids=[str(stack.x.id)], idempotency_key="k1"))["status"] == "succeeded"


async def test_the_models_named_write_the_next_post_too_until_changed(db, stack):
    """A model the user names is theirs until they change it; ``model_once`` is for this post only."""
    from app.models.reference import AIModel
    from app.models.user import User
    from app.services import model_choice
    from app.services.images.models import IMAGE_MODELS

    for order, slug in enumerate(("probe-a", "probe-b")):
        db.add(AIModel(slug=slug, name=slug.title(), provider="openrouter", api_name=f"x/{slug}", order=900 + order))
    db.commit()
    reference._cache.clear()
    x, image = [str(stack.x.id)], next(m for m in IMAGE_MODELS.values() if m.label.startswith("GPT"))

    def kept():
        db.expire_all()
        return model_choice.stored(db.get(User, stack.user.id).agent_preferences)

    def wrote(body):
        return stack.sessions[body["generation_id"]].state["models"]["slug"]

    named = await _generate(connection_ids=x, model="Probe-A", image={"model": image.id})
    assert named["new_default_models"] == {"text": "Probe-A", "image": image.label}
    assert kept() == {"text": "probe-a", "image": image.id}
    unnamed = await _generate(connection_ids=x, request="A post about coffee")
    assert wrote(unnamed) == "probe-a" and "new_default_models" not in unnamed
    once = await _generate(connection_ids=x, request="A post about juice", model="probe-b", model_once=True)
    assert "new_default_models" not in once and kept()["text"] == "probe-a"


async def test_a_disabled_model_is_refused(db, stack):
    from app.models.reference import AIModel

    row = db.query(AIModel).first()
    if row is None:
        row = AIModel(slug="probe", name="Probe", is_disabled=True)
        db.add(row)
    row.is_disabled = True
    db.commit()
    reference._cache.clear()
    assert (await _refused(connection_ids=[str(stack.x.id)], model=row.slug))["code"] == "invalid_argument"
    assert _nothing_ran(db, stack)


async def test_a_skill_off_or_unknown_is_refused(db, stack):
    from app.services import skills as skills_service

    skills_service.ensure_seeded(db, stack.user.id)
    skill = skills_service.list_user_skills(db, stack.user.id)[0]
    skill.enabled = False
    db.commit()
    off = await _refused(connection_ids=[str(stack.x.id)], skills=[skill.slug])
    assert (off["code"], off["skill"]["slug"]) == ("invalid_argument", skill.slug)
    assert (await _refused(connection_ids=[str(stack.x.id)], skills=["nope"]))["code"] == "not_found"
    assert _nothing_ran(db, stack)


async def test_two_accounts_and_no_default_asks_which(db, stack):
    assert (await _refused())["code"] == "account_choice_required"
    assert _nothing_ran(db, stack)


async def test_a_suspended_account_is_refused(db, stack, monkeypatch):
    from app.services.plan_limits import LimitExceeded

    def refuse(*_a):
        raise LimitExceeded(metric="connections", current=2, limit=1, plan="free", code="connection_suspended")

    monkeypatch.setattr("app.services.plan_limits.require_connection_active", refuse)
    assert (await _refused(connection_ids=[str(stack.x.id)]))["code"] == "connection_suspended"
    assert _nothing_ran(db, stack)


async def test_no_credits_is_refused_and_leaves_no_chat(db, stack, monkeypatch):
    from app.services.plan_limits.shortfall import CreditShortfall
    from app.services.sessions import chat

    def short(*_a):
        raise CreditShortfall(balance=0, cost=5, current=0, limit=0, plan="free")

    monkeypatch.setattr(chat, "check_chat_credits", short)
    body = await _refused(connection_ids=[str(stack.x.id)], idempotency_key="k")
    assert body["code"] == "credit_limit" and _nothing_ran(db, stack)
    assert [(r.status, r.client_key) for r in _rows(db, stack.user)] == [("failed", None)]


async def test_the_balance_is_checked_at_the_requests_own_models_price(db, stack, monkeypatch):
    from app.services.sessions import chat

    seen = []
    monkeypatch.setattr(chat, "check_chat_credits", lambda db_, user_, model=None: seen.append(model))
    await _generate(connection_ids=[str(stack.x.id)], model="opus", model_once=True)
    await _generate(connection_ids=[str(stack.x.id)])
    assert seen[0] == "opus" and seen[1] != "opus"


@pytest.mark.parametrize("kw", [{"count": 0}, {"count": 11}, {"max_chars": 0}, {"max_credits": 0},
                                {"request": "  "}, {"connection_ids": []}, {"model": " "}])
async def test_a_bad_value_is_refused_before_any_row(db, stack, kw):
    from fastmcp.exceptions import ValidationError

    from app.mcp.server import mcp

    with pytest.raises((ToolError, ValidationError)):
        await mcp.call_tool("generate_post", {"request": "A post about tea", **kw})
    assert _nothing_ran(db, stack) and not _rows(db, stack.user)


async def test_a_full_queue_is_busy_and_leaves_nothing(db, stack, monkeypatch):
    from app.services import turn_queue

    def full(_payload):
        raise turn_queue.TurnQueueFull()

    from app.config import settings

    monkeypatch.setattr(settings, "studio_stub_turn", False)
    monkeypatch.setattr(turn_queue, "enqueue", full)
    assert (await _refused(connection_ids=[str(stack.x.id)]))["code"] == "already_running"
    assert _nothing_ran(db, stack)


# --------------------------------------------------------------------------- #
# The key
# --------------------------------------------------------------------------- #
async def test_the_same_key_is_the_same_run_and_one_charge(db, stack):
    first = await _generate(connection_ids=[str(stack.x.id)], idempotency_key="k")
    again = await _generate(connection_ids=[str(stack.x.id)], idempotency_key="k")
    assert again["replayed"] is True and "replayed" not in first
    assert (again["generation_id"], again["drafts"]) == (first["generation_id"], first["drafts"])
    assert len(_drafts(db, stack.user)) == 1 and len(_rows(db, stack.user)) == 1
    changed = await _refused(connection_ids=[str(stack.x.id)], idempotency_key="k", count=2)
    assert changed["code"] == "idempotency_conflict"


async def test_a_call_that_died_is_taken_over_in_its_own_chat(db, stack, monkeypatch):
    from app.services import post_generations
    from app.services.sessions import chat

    real = chat.dispatch_turn

    async def dies(*_a, **_k):
        raise BaseExceptionGroup("the process died", [KeyboardInterrupt()])

    monkeypatch.setattr(chat, "dispatch_turn", dies)
    with pytest.raises(BaseExceptionGroup):
        await generation_ops.generate(*_direct(stack, idempotency_key=uuid.uuid5(uuid.NAMESPACE_URL, "k")))
    [row] = _rows(db, stack.user)
    assert row.status == "claimed" and list(stack.sessions) == [str(row.id)]
    row.claimed_at = datetime.now(timezone.utc) - timedelta(seconds=post_generations.CLAIM_GRACE_S + 5)
    db.commit()
    told = await _get(generation_id=str(row.id))
    assert (told["status"], told["refusal_code"], told["credits"]["total"]) == ("failed", "not_started", 0.0)

    monkeypatch.setattr(chat, "dispatch_turn", real)
    body = await generation_ops.generate(*_direct(stack, idempotency_key=uuid.uuid5(uuid.NAMESPACE_URL, "k")))
    assert (body["generation_id"], body["status"]) == (str(row.id), "succeeded")
    assert len(stack.sessions) == 1 and len(_drafts(db, stack.user)) == 1


def _direct(stack, **params):
    from app.mcp.auth import resolve_caller

    return resolve_caller(), {"request": "A post about tea", "connection_ids": [stack.x.id], **params}


# --------------------------------------------------------------------------- #
# reply_to and polling
# --------------------------------------------------------------------------- #
async def test_a_reply_runs_in_its_parents_chat_and_only_the_last_one_is_replied_to(db, stack):
    first = await _generate(connection_ids=[str(stack.x.id)])
    second = await _generate(request="Shorter", reply_to=first["generation_id"])

    assert second["status"] == "succeeded" and list(stack.sessions) == [first["generation_id"]]
    parent, child = _rows(db, stack.user)
    assert child.parent_id == parent.id and child.session_id == parent.session_id
    late = await _refused(reply_to=first["generation_id"])
    assert (late["code"], late["latest_generation_id"]) == ("conflict", second["generation_id"])
    assert (await _generate(reply_to=second["generation_id"]))["status"] == "succeeded"


async def test_a_refused_reply_keeps_the_chat_and_the_parent_open_for_the_next(db, stack, monkeypatch):
    from app.services.sessions import chat

    first = await _generate(connection_ids=[str(stack.x.id)])
    real = chat.dispatch_turn

    async def busy(*_a, **_k):
        from app.services.sessions.errors import ChatAlreadyGenerating

        raise ChatAlreadyGenerating()

    monkeypatch.setattr(chat, "dispatch_turn", busy)
    assert (await _refused(reply_to=first["generation_id"]))["code"] == "already_running"
    assert first["generation_id"] in stack.sessions
    monkeypatch.setattr(chat, "dispatch_turn", real)
    assert (await _generate(reply_to=first["generation_id"]))["status"] == "succeeded"


async def test_a_running_parent_another_users_and_a_deleted_chat_are_refused(db, stack, monkeypatch):
    open_ = await _queued(monkeypatch, connection_ids=[str(stack.x.id)])
    assert (await _refused(reply_to=open_["generation_id"]))["code"] == "already_running"
    ends(db, stack.user, _rows(db, stack.user)[0])
    stack.sessions.clear()
    assert (await _refused(reply_to=open_["generation_id"]))["code"] == "not_found"

    as_caller(monkeypatch, db, make_user(db))
    assert (await _refused(reply_to=open_["generation_id"]))["code"] == "not_found"
    with pytest.raises(ToolError) as raised:
        await _get(generation_id=open_["generation_id"])
    assert _error(raised)["code"] == "not_found"


async def test_a_running_parent_cannot_be_replied_to(db, stack, monkeypatch):
    from app.services import post_generations

    open_ = await _queued(monkeypatch, connection_ids=[str(stack.x.id)])
    post_generations.mark_running(open_["generation_id"])
    assert (await _get(generation_id=open_["generation_id"]))["status"] == "running"
    body = await _refused(reply_to=open_["generation_id"], idempotency_key="r")
    assert body["code"] == "already_running"
    assert [(r.status, r.client_key) for r in _rows(db, stack.user)][1:] == [("failed", None)]


async def test_get_generation_waits_its_wait_s_for_the_end_and_no_longer(db, stack, monkeypatch):
    open_ = await _queued(monkeypatch, connection_ids=[str(stack.x.id)])
    monkeypatch.setattr(generation_ops, "RECHECK_S", 0.05)
    began = time.monotonic()
    told = await _get(generation_id=open_["generation_id"], wait_s=1)
    assert told["status"] == "queued" and 1 <= time.monotonic() - began < 5

    real, polls = generation_ops._status, []

    def ended_on_the_third(caller, generation_id):
        polls.append(1)
        if len(polls) == 3:
            ends(db, stack.user, _rows(db, stack.user)[0], merged=False, status="failed")
        return real(caller, generation_id)

    monkeypatch.setattr(generation_ops, "_status", ended_on_the_third)
    began = time.monotonic()
    assert (await _get(generation_id=open_["generation_id"], wait_s=20))["status"] == "failed"
    assert len(polls) == 3 and time.monotonic() - began < 5


# --------------------------------------------------------------------------- #
# A credit refusal before the run did anything
# --------------------------------------------------------------------------- #
async def _refuse_first(db, user):
    """The last run's turn as its worker ends it: its first reservation refused, the chat it made removed."""
    from app.services import turn_credits
    from app.services.turn_finish import drop_refused_chat, finalize_turn
    from tests.factories import make_credit_purchase
    from tests.support.generations import POST, act, running

    make_credit_purchase(db, user, credits=200)
    db.commit()
    row = _rows(db, user)[-1]
    payload = {"generation_id": str(row.id), "task_id": row.task_id, "session_id": row.session_id, "user_id": user.id}
    with running(user, row):
        assert isinstance(await act({}, POST), turn_credits.Shortfall)
    ends(db, user, row, {}, status="noop")
    finalize_turn(payload, "", None, "done")
    await drop_refused_chat(payload)


async def test_a_cap_under_the_models_own_message_starts_nothing(db, stack):
    """Its model would answer first, at our cost, and be refused after (2026-12-26: Claude Opus under a cap of 5)."""
    body = await _refused(connection_ids=[str(stack.x.id)], idempotency_key="k", max_credits=6)
    assert (body["code"], body["credits_needed"], body["credits_allowed"]) == ("budget_exceeded", 7.0, 6.0)
    assert "7 credits" in body["message"] and _nothing_ran(db, stack)
    dear = await _refused(connection_ids=[str(stack.x.id)], idempotency_key="k", max_credits=9, model="opus")
    assert (dear["credits_needed"], dear["credits_allowed"]) == (21.0, 9.0) and _nothing_ran(db, stack)
    assert (await _generate(connection_ids=[str(stack.x.id)], idempotency_key="k", max_credits=9))["status"] == "succeeded"


async def test_a_queued_run_is_polled_to_its_end(db, stack, monkeypatch):
    body = await _queued(monkeypatch, connection_ids=[str(stack.x.id)])
    assert (body["status"], body["next"]) == ("queued", "get_generation") and "drafts" not in body
    assert (await _get(generation_id=body["generation_id"]))["status"] == "queued"
    [row] = _rows(db, stack.user)
    ends(db, stack.user, row, merged=False, status="failed")
    told = await _get(generation_id=body["generation_id"])
    assert (told["status"], told["drafts"], told["credits"]["total"]) == ("failed", [], 0.0)


async def test_the_turns_own_facts_are_the_answers(db, stack):
    from app.agents.generation_turn import FACTS_KEY

    body = await _generate(connection_ids=[str(stack.x.id)])
    [draft] = body["drafts"]
    stack.sessions[body["generation_id"]].state[FACTS_KEY] = {body["generation_id"]: {
        # "preset": an old run's facts (Chat presets removed) — read by no one, never a crash.
        "message": "Here it is.", "posts": {draft["id"]: {"model": "grok"}}, "preset": {"id": "p", "name": "Launch"},
        "skills": [{"id": "s", "slug": "hook", "name": "Hook", "auto": False}],
        "warnings": [{"code": "field_over_words", "field": "model", "used": "grok", "words": "opus"}]}}
    told = await _get(generation_id=body["generation_id"])
    assert (told["message"], told["drafts"][0]["used"]) == ("Here it is.", {"model": "grok"})
    assert "preset_used" not in told and told["skills_used"][0]["slug"] == "hook"
    assert told["warnings"][0]["code"] == "field_over_words"


# --------------------------------------------------------------------------- #
# /api/v1: the same operation
# --------------------------------------------------------------------------- #
async def test_rest_runs_replays_reads_and_refuses_as_the_tool_does(fastapi_app, db, stack):
    from tests.unit.mcp.test_skills_mcp import _call

    _, key = api_keys.create_key(db, stack.user, name="script", scopes=["postory:read", "postory:drafts"])
    sent = {"request": "A post about tea", "connection_ids": [str(stack.x.id)], "idempotency_key": "k"}
    made = await _call(fastapi_app, "POST", "/api/v1/generations", key, sent)
    assert made.status_code == 200, made.text
    body = made.json()
    assert body["status"] == "succeeded" and "PATCH /api/v1/drafts" in body["note"]
    assert _drafts(db, stack.user)[0].created_via == "api"
    again = await _call(fastapi_app, "POST", "/api/v1/generations", key, sent)
    assert again.json()["replayed"] is True and again.json()["generation_id"] == body["generation_id"]
    changed = await _call(fastapi_app, "POST", "/api/v1/generations", key, {**sent, "count": 3})
    assert (changed.status_code, changed.json()["code"]) == (409, "idempotency_conflict")
    read = await _call(fastapi_app, "GET", f"/api/v1/generations/{body['generation_id']}?wait_s=0", key)
    assert read.json()["drafts"] == body["drafts"]
    wrong = await _call(fastapi_app, "POST", "/api/v1/generations", key, {**sent, "idempotency_key": "k2", "image": {"model": "x"}})
    assert (wrong.status_code, wrong.json()["code"]) == (422, "invalid_argument") and wrong.json()["allowed"]
    assert wrong.json()["allowed"]["models"][0]["id"] in wrong.json()["message"]
    assert (await _call(fastapi_app, "GET", f"/api/v1/generations/{uuid.uuid4()}", key)).status_code == 404


def test_a_refusals_message_names_ten_allowed_then_an_ellipsis():
    assert generation_options.named(list("abc")) == "a, b, c"
    assert generation_options.named([str(i) for i in range(12)]) == "0, 1, 2, 3, 4, 5, 6, 7, 8, 9, …"


@pytest.mark.parametrize("given", [False, True])
async def test_a_runs_auto_skills_are_the_chats_and_one_it_takes_is_reported(db, stack, monkeypatch, given):
    """A run is a Home chat message. Its turn carries the user's catalog (every skill that is on and not
    ``always``; with ``skills``: those beside the catalog's others, as the chat's chips); the agent takes one only
    when the request fits its "when to use" (``use_skill``), and one it takes is in ``skills_used`` with ``auto``."""
    from app.agents.generation_facts import ended
    from app.agents.generation_turn import answer_facts
    from app.agents.shared.constants import TURN_RECORD_KEY
    from app.agents.shared.turn_skills import SKILL_CATALOG_KEY, TURN_SKILLS_KEY, agent_catalog, take_skill
    from app.services import skills as skills_service
    from app.services.skill_defaults import POST_FORMAT_SLUG, internal_catalog

    skills_service.ensure_seeded(db, stack.user.id)
    chip = next(s for s in skills_service.list_user_skills(db, stack.user.id) if s.slug == "post-from-thoughts")
    body = await _queued(monkeypatch, connection_ids=[str(stack.x.id)], **({"skills": [chip.slug]} if given else {}))
    state = dict(stack.sessions[body["generation_id"]].state)
    assert {c["slug"] for c in state[SKILL_CATALOG_KEY]} >= {"viral-post", POST_FORMAT_SLUG}
    offered = [d["slug"] for d in skills_service.default_skills()
               if not d["always"] and d["slug"] != POST_FORMAT_SLUG and not (given and d["slug"] == chip.slug)]
    offered += [c["slug"] for c in internal_catalog()]  # the hidden Video Director
    assert sorted(c["slug"] for c in agent_catalog(state)) == sorted(offered)  # Fix & Format runs by every format action
    assert [s["slug"] for s in state[TURN_SKILLS_KEY]] == ([chip.slug] if given else [])
    state.update({"_user_id": str(stack.user.id), TURN_RECORD_KEY: {**state[TURN_RECORD_KEY], "task_id": "t1"}})
    monkeypatch.setattr("app.services.loop_safe_locks.run_soon_off_loop", lambda *a, **k: None)
    assert (await take_skill(state, "viral-post"))[0] == "taken"
    used = answer_facts(ended(state, [], {}, []), body["generation_id"])["skills"]
    # A take logs what it took; a chip is logged where a writer reads it (none runs here).
    assert [(s["slug"], s["auto"]) for s in used] == [("viral-post", True)]


async def test_a_drafts_files_are_in_its_answer_by_part(db, stack):
    """The client and the card show the files a run put on its drafts, as ``create_draft`` answers them."""
    from tests.factories.posts import make_post_media

    body = await _generate(connection_ids=[str(stack.x.id)])
    assert "media" not in body["drafts"][0]  # absent: no files
    post = db.get(Post, uuid.UUID(body["drafts"][0]["id"]))
    second = make_post_media(db, post, position=1, alt_text="A mug")
    first = make_post_media(db, post, position=0, media_type="video")
    make_post_media(db, post, position=2, status="removed")  # the retention sweep's: no file
    db.commit()
    told = await _get(generation_id=body["generation_id"])
    assert told["drafts"][0]["media"] == [
        {"part": 1, "id": str(first.id), "type": "video", "url": first.public_url},
        {"part": 1, "id": str(second.id), "type": "image", "url": second.public_url, "alt_text": "A mug"}]
