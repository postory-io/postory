"""A generate_post request's drafts in reach and its scheduling by words, on the real database:
the publish scope queues its own new posts as ``schedule_draft`` does, else they are dated drafts and said.
No model."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.agents import generation_turn as gt
from app.agents.graph.agent_v2 import generation_placing, generation_rules
from app.agents.graph.pipeline.schedule_ops import run_plan
from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
from app.models.mcp_oauth import McpOAuthGrant
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.services import generation_schedule, generation_scope
from app.services.studio_placement import TO_SCHEDULE, place
from tests.factories import make_credit_purchase, make_post, make_scheduled_post, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.support.generations import board_post, make_generation, receipts_of, running

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _env(fake_redis, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.tasks.publisher.publish_post_task.delay", lambda **kw: None)
    return fake_redis


@pytest.fixture()
def user(db):
    funded = make_user(db)
    make_credit_purchase(db, funded, credits=200)
    db.commit()
    return funded


@pytest.fixture()
def conn(db, user):
    made = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    db.commit()
    return made


def _grant(db, user, publish=True):
    scopes = ["postory:read", "postory:drafts", *(["postory:publish"] if publish else [])]
    row = McpOAuthGrant(user_id=user.id, client_id="app", scopes=scopes, token_version=user.token_version or 0)
    db.add(row)
    db.commit()
    return row.id


def _at(days=3):
    return (datetime.now(timezone.utc) + timedelta(days=days)).replace(hour=10, minute=0, second=0, microsecond=0)


def _state(user, conn, row, *, may, posts=(), message="write it and schedule it") -> dict:
    return {"_user_id": str(user.id), "_session_id": "s1", "_turn_message": message, "_timezone": "UTC",
            "social_connection_id": str(conn.id), "posts": list(posts), "studio_origin": "mcp",
            "_mcp_provenance": {"created_via": "mcp", "grant_id": str(row.grant_id)},
            "_turn": {"task_id": row.task_id, "mcp_run": True, "generation_id": str(row.id)},
            **gt.turn_delta(gt.GenerationInput(may_schedule=may))}


def _created(db, user, conn, grant, *, may, at):
    row = make_generation(db, user, grant_id=grant)
    post = board_post(1, conn)
    state = _state(user, conn, row, may=may)
    state[f"_pending_post:{post['id']}"] = post
    with running(user, row):
        results, saved = place(db, user, state, [post], {"kind": "schedule_at", "at": at})
        generation_placing.hold(state, results)
        summary = asyncio.run(generation_placing.schedule_placed(state, {"notes": []}))
        generation_placing.note_results(state, results)
    db.expire_all()
    return row, state, results, saved, summary


def test_the_publish_scope_queues_the_new_post_once_its_create_is_done(db, user, conn):
    at = _at()
    row, state, results, saved, summary = _created(db, user, conn, _grant(db, user), may=True, at=at)
    assert [r["code"] for r in results] == [TO_SCHEDULE]
    delivery = db.query(ScheduledPost).one()
    assert (delivery.scheduled_at, delivery.created_via, str(delivery.post_id)) == (at, "mcp", list(saved.values())[0])
    assert delivery.mcp_grant_id == row.grant_id and delivery.idempotency_key is not None
    assert delivery.confirmed_settings is not None or delivery.parts_confirmed_at is not None  # bound, as an app's own
    facts = gt.answer_facts(state, row.id)
    assert facts["scheduled"] is True and facts["warnings"] == []
    assert summary["notes"] and state[generation_placing.WAITING_KEY] is None


@pytest.mark.parametrize("scope, may", [(False, True), (True, False)])
def test_without_the_right_it_is_a_dated_draft_and_said(db, user, conn, scope, may):
    """``(False, True)``: the scope was dropped from the grant since the request was taken."""
    at = _at()
    row, state, results, saved, _s = _created(db, user, conn, _grant(db, user, publish=scope), may=may, at=at)
    assert db.query(ScheduledPost).count() == 0
    draft = db.get(Post, list(saved.values())[0])
    assert (draft.status, draft.event_date) == ("draft", at)
    facts = gt.answer_facts(state, row.id)
    assert facts["scheduled"] is False
    if may:  # ``may`` False: warned by ``create_place.run_placement``, where the placement is converted
        assert [w["code"] for w in facts["warnings"]] == ["schedule_not_allowed"]


def test_a_paused_app_queues_nothing(db, user, conn):
    user.mcp_access_paused_at = datetime.now(timezone.utc)
    db.commit()
    _row, _st, _r, saved, _s = _created(db, user, conn, _grant(db, user), may=True, at=_at())
    assert db.query(ScheduledPost).count() == 0 and db.get(Post, list(saved.values())[0]).status == "draft"


def test_a_time_not_named_saves_the_draft_beside_the_question(db, user, conn):
    row = make_generation(db, user, grant_id=_grant(db, user))
    post = board_post(1, conn)
    with running(user, row):
        results, saved = place(db, user, _state(user, conn, row, may=True), [post], {"kind": "schedule_at", "at": None})
    assert {r["code"] for r in results} == {"needs_time", "draft_saved"} and list(saved) == [post["id"]]
    assert [r.kind for r in receipts_of(db, row)] == ["created"] and db.query(ScheduledPost).count() == 0


@pytest.mark.parametrize("may", [True, False])
def test_a_schedule_op_on_its_own_post(db, user, conn, may):
    at = _at()
    row = make_generation(db, user, grant_id=_grant(db, user))
    post = board_post(1, conn)
    plan = SchedulePlan.model_validate({"operations": [{
        "action": "schedule", "list": "board", "position": 1, "at_local": at.strftime("%Y-%m-%dT%H:%M"),
        "at_quote": "on that day at 10"}]})
    state = _state(user, conn, row, may=may, posts=[post], message="schedule it on that day at 10")
    with running(user, row):
        results, _saved = run_plan(str(user.id), state, plan)
        generation_placing.note_results(state, results)
    db.expire_all()
    assert db.query(ScheduledPost).count() == int(may)
    facts = gt.answer_facts(state, row.id)
    assert facts["scheduled"] is may
    draft = db.query(Post).filter(Post.user_id == user.id, Post.status != "session_shadow").one()
    if not may:
        assert (draft.status, draft.event_date) == ("draft", at)
        assert [w["code"] for w in facts["warnings"]] == ["schedule_not_allowed"]


@pytest.mark.parametrize("action", ["publish_now", "move", "cancel", "delete"])
def test_every_other_op_stays_refused(db, user, conn, action):
    row = make_generation(db, user, grant_id=_grant(db, user))
    op = {"action": action, "list": "board", "position": 1}
    state = _state(user, conn, row, may=True, posts=[board_post(1, conn)])
    with running(user, row):
        results, _saved = run_plan(str(user.id), state, SchedulePlan.model_validate({"operations": [op]}))
    assert [r["code"] for r in results] == ["drafts_only"]


def test_the_date_and_its_receipt_commit_together(db, user, conn, monkeypatch):
    from app.services import post_generation_receipts

    row = make_generation(db, user, grant_id=_grant(db, user))
    post = db.get(Post, _saved(db, user, conn, row, 1))
    was = post.event_date
    with running(user, row):
        assert generation_schedule.queue_or_date(db, user, post, [conn.id], _at(), allowed=False)[0]["ok"]
    assert [r.kind for r in receipts_of(db, row)] == ["created", "updated"] and post.event_date == _at() != was
    monkeypatch.setattr(post_generation_receipts, "_write", lambda *a: (_ for _ in ()).throw(RuntimeError("no row")))
    with running(user, row), pytest.raises(RuntimeError):
        generation_schedule.queue_or_date(db, user, post, [conn.id], _at(5), allowed=False)
    db.rollback()
    db.expire_all()
    assert db.get(Post, post.id).event_date != _at(5)


@pytest.mark.parametrize("status, code", [("scheduled", "already_scheduled"), ("archived", "post_status_changed")])
def test_a_post_taken_elsewhere_keeps_its_own_date_and_is_said(db, user, conn, status, code):
    row = make_generation(db, user, grant_id=_grant(db, user))
    post = db.get(Post, _saved(db, user, conn, row, 1))
    theirs = _at(9)
    post.status, post.event_date = status, theirs
    if status == "scheduled":
        make_scheduled_post(db, user, post, conn, scheduled_at=theirs)
    db.commit()
    state = _state(user, conn, row, may=False)
    with running(user, row):
        results = generation_schedule.queue_or_date(db, user, post, [conn.id], _at(), allowed=False)
        generation_placing.note_results(state, results)
    db.expire_all()
    assert [(r["ok"], r["code"]) for r in results] == [(False, code)]
    assert (db.get(Post, post.id).status, db.get(Post, post.id).event_date) == (status, theirs)
    assert gt.answer_facts(state, row.id)["warnings"][0]["used"] == code
    from app.agents.graph.schedule_finalize import result_line

    assert result_line(state, results[0], False)
    assert [r.kind for r in receipts_of(db, row)] == ["created"]


# ─── the drafts in reach ─────────────────────────────────────────────────────
def _saved(db, user, conn, row, n):
    post = board_post(n, conn)
    with running(user, row):
        _r, saved = place(db, user, _state(user, conn, row, may=False), [post], {"kind": "drafts"})
    return saved[post["id"]]


def test_the_scope_is_the_reply_to_chains_drafts_alone(db, user, conn):
    grant = _grant(db, user)
    first = make_generation(db, user, grant_id=grant)
    a = _saved(db, user, conn, first, 1)
    db.query(type(first)).filter_by(id=first.id).update({"status": "succeeded"})
    stranger = make_generation(db, user, grant_id=grant, payload={"request": "other"}, session_id="s2")
    b = _saved(db, user, conn, stranger, 2)
    db.query(type(first)).filter_by(id=stranger.id).update({"status": "succeeded"})
    db.commit()
    reply = make_generation(db, user, grant_id=grant, payload={"request": "shorter"}, parent_id=first.id)
    c = _saved(db, user, conn, reply, 3)
    state = _state(user, conn, reply, may=False)
    assert asyncio.run(generation_rules.load_scope(state)) == {a, c} and b not in {a, c}
    db.get(Post, a).status = "scheduled"
    db.commit()
    assert asyncio.run(generation_rules.load_scope(state)) == {c}
    foreign = make_post(db, user, content="theirs")
    db.commit()
    assert str(foreign.id) not in asyncio.run(generation_rules.load_scope(state))


# ─── a card read is no refusal ──────────────────────────
@pytest.fixture()
def short(db):
    """A balance that covers the text of one post and not one publish after it."""
    from app.plans import turn_total

    poor = make_user(db)
    make_credit_purchase(db, poor, credits=turn_total({"posts": 1}))
    db.commit()
    return poor


@pytest.fixture()
def notes(monkeypatch):
    """Each refusal the run notes, written once its sessions are closed: ``note_refusal`` commits its own session,
    which in production outlives the caller's rollback; here every session is a savepoint of one connection, and the
    reading session's rollback (``load_card_facts``, the schedule's ``_schedule``) would take the note with it. Outside
    a generation's run nothing is noted, as ``note_refusal`` does."""
    from app.services import post_generations

    real, seen = post_generations.note_refusal, []
    monkeypatch.setattr(post_generations, "note_refusal",
                        lambda *a, **k: generation_scope.current() and seen.append((generation_scope.current(), a, k)))

    def write() -> list[str]:
        for generation, args, kwargs in seen:
            with generation_scope.bound(generation):
                real(*args, **kwargs)
        return [args[0] for _g, args, _k in seen]

    return write


def _short_of_a_publish(db, user) -> None:
    from app.services.publish_credits import publish_credits_available

    assert publish_credits_available(db, user) < 1, "the balance must cover the text only"


def _schedule_noted(user, row, state, post, accounts, at) -> list[dict]:
    from app.database import SessionLocal

    s = SessionLocal()
    try:
        with running(user, row):
            results = generation_schedule.queue_or_date(s, s.get(type(user), user.id), s.get(Post, post.id),
                                                        accounts, at, allowed=True)
            generation_placing.note_results(state, results)
        return results
    finally:
        s.close()


def test_a_post_refused_on_one_account_and_queued_on_another_warns_its_refusal(db, user, conn):
    from tests.factories import make_bluesky_connection

    gone = make_bluesky_connection(db, user, platform_username="gone.bsky.social", token_status="revoked")
    db.commit()
    row = make_generation(db, user, grant_id=_grant(db, user))
    post = db.get(Post, _saved(db, user, conn, row, 1))
    state = _state(user, conn, row, may=True)
    results = _schedule_noted(user, row, state, post, [conn.id, gone.id], _at())
    refused = [r for r in results if not r["ok"]]
    assert [r["connection_ids"] for r in refused] == [[str(gone.id)]] and any(r["ok"] for r in results)
    facts = gt.answer_facts(state, row.id)
    assert facts["scheduled"] is True
    assert facts["warnings"] == [{"code": "not_scheduled", "field": "schedule", "used": refused[0]["code"]}]


def test_a_refusal_with_no_dated_draft_warns_once_with_its_reason(db, short):
    conn = make_x_connection(db, short, platform_user_id="9", platform_username="poor")
    db.commit()
    row = make_generation(db, short, grant_id=_grant(db, short))
    post = db.get(Post, _saved(db, short, conn, row, 1))
    state = _state(short, conn, row, may=True)
    past = datetime.now(timezone.utc) - timedelta(days=1)
    results = _schedule_noted(short, row, state, post, [conn.id], past)
    assert [r["ok"] for r in results] == [False] and results[0]["params"]["not_scheduled"] == results[0]["code"]
    assert db.query(Post).filter(Post.id == post.id).one().event_date != past
    warnings = gt.answer_facts(state, row.id)["warnings"]
    assert [(w["code"], w["used"]) for w in warnings] == [("not_scheduled", results[0]["code"])]
