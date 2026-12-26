"""The public ``/api/v1`` writes: drafts,
delivery, ``POST /posts`` in its modes, ``Idempotency-Key``, and the
provenance an API key stamps (``created_via`` ``api``).

Nothing here reaches a platform: ``publish_post_task.delay`` is recorded
(``dispatched``) and the publish outcome is stubbed.
"""

from __future__ import annotations

import inspect
import typing
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID

import httpx
import pytest

from app.api.routes.v1 import OPERATION_KEY, public_routes
from app.api.v1_invoke import operation_spec
from app.mcp import ratelimit
from app.mcp.auth import McpCaller
from app.mcp.scopes import SCOPE_PUBLISH
from app.models.mcp_oauth import McpAuditEvent
from app.models.post import Post
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.services import api_keys
from app.services.posts.provenance import is_agent_write
from app.tasks.publisher.reply_gate import is_gated
from tests.factories import make_credit_purchase, make_threads_connection, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._publish_support import dispatched  # noqa: F401  (fixture import)


# --------------------------------------------------------------------------- #
# Provenance — no DB
# --------------------------------------------------------------------------- #
def _caller(**kw) -> McpCaller:
    return McpCaller(user_id="00000000-0000-0000-0000-000000000001", is_admin=False, **kw)


def test_created_via_follows_the_key_kind_and_the_transport():
    assert _caller().created_via == "mcp"
    assert _caller(transport="rest", credential="api_key", key_kind="api_key").created_via == "api"
    # A key at /mcp (n8n, scripts) is an API key, not an AI app.
    assert _caller(credential="api_key", key_kind="api_key").created_via == "api"


def test_every_agent_source_is_an_agent_write_and_nothing_else():
    assert [is_agent_write(v) for v in ("mcp", "api")] == [True, True]
    assert [is_agent_write(v) for v in ("web", "chat", "duplicate", "session", None)] == [False] * 5


@pytest.mark.parametrize("via", ["mcp", "api"])
def test_an_api_reply_takes_the_reply_gate(via):
    """Plan E5: without the shared rule an API-key reply would skip the lane."""
    reply = SimpleNamespace(reply_to_platform_post_id="123")
    assert is_gated(reply, SimpleNamespace(created_via=via)) is True
    assert is_gated(reply, SimpleNamespace(created_via="web")) is False
    assert is_gated(SimpleNamespace(reply_to_platform_post_id=None), SimpleNamespace(created_via=via)) is False


def test_every_body_field_is_its_operations_parameter(fastapi_app):
    """A write's JSON field names are the operation's own (``/posts`` adds its
    ``mode``, ``scheduled_at`` and ``confirm``)."""
    extra = {"/api/v1/posts": {"mode", "scheduled_at", "confirm"}}
    for route in public_routes(fastapi_app):
        if not route.body_field:
            continue
        spec = operation_spec(route.openapi_extra[OPERATION_KEY])
        params = set(inspect.signature(spec.body).parameters)
        model = typing.get_args(route.body_field.field_info.annotation) or (route.body_field.field_info.annotation,)
        model = next(m for m in model if hasattr(m, "model_fields"))
        fields = set(model.model_fields) - extra.get(route.path, set())
        assert fields <= params, f"{route.path}: {fields - params} not {spec.name} parameters"


# --------------------------------------------------------------------------- #
# Over HTTP
# --------------------------------------------------------------------------- #
pytest_db = pytest.mark.db


async def _call(app, method: str, path: str, key: str, json=None, headers=None) -> httpx.Response:
    sent = {"Authorization": f"Bearer {key}", **(headers or {})}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        return await client.request(method, path, headers=sent, json=json)


def _soon(minutes: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


@pytest.fixture()
def owner(db):
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    connection = make_x_connection(db, user, platform_user_id="1", platform_username="keyowner")
    return user, connection


def _key(db, user):
    row, key = api_keys.create_key(db, user, name="script", scopes=[SCOPE_PUBLISH])
    return row, key


def _count_takes(monkeypatch) -> list:
    takes = []
    real = ratelimit.take
    monkeypatch.setattr(ratelimit, "take", lambda *a, **kw: (takes.append(a[1]), real(*a, **kw))[1])
    return takes


@pytest_db
async def test_a_key_creates_a_draft_stamped_api_once_through_the_guard(fastapi_app, db, fake_redis, owner, monkeypatch):
    user, _ = owner
    row, key = _key(db, user)
    takes = _count_takes(monkeypatch)

    response = await _call(fastapi_app, "POST", "/api/v1/drafts", key, {"parts": [{"text": "hello api"}]})

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["preview_url"] is None and body["acting_as"]["postory"] == user.email
    post = db.get(Post, body["draft"]["id"])
    assert post.created_via == "api" and post.mcp_grant_id is not None
    assert len(takes) == 1
    (audit,) = db.query(McpAuditEvent).filter(McpAuditEvent.user_id == user.id, McpAuditEvent.tool == "create_draft").all()
    assert (audit.status, audit.transport, audit.client_id) == ("ok", "rest", f"apikey:{row['id']}")


@pytest_db
async def test_an_idempotency_key_replays_the_first_answer(fastapi_app, db, fake_redis, owner, monkeypatch):
    user, _ = owner
    _, key = _key(db, user)
    takes = _count_takes(monkeypatch)
    send = {"parts": [{"text": "only once"}]}

    first = await _call(fastapi_app, "POST", "/api/v1/posts", key, send, {"Idempotency-Key": "abc-1"})
    again = await _call(fastapi_app, "POST", "/api/v1/posts", key, send, {"Idempotency-Key": "abc-1"})
    other = await _call(fastapi_app, "POST", "/api/v1/posts", key, {"parts": [{"text": "x"}]}, {"Idempotency-Key": "abc-1"})

    assert first.status_code == again.status_code == 201
    assert again.json() == first.json() and again.headers["Idempotent-Replayed"] == "true"
    assert other.status_code == 409 and other.json()["code"] == "idempotency_conflict"
    assert db.query(Post).filter(Post.user_id == user.id).count() == 1
    assert len(takes) == 1  # the replay ran nothing


@pytest_db
@pytest.mark.parametrize("pause", ["app", "account"])
async def test_an_idempotency_key_is_per_key_and_never_replays_to_a_paused_caller(fastapi_app, db, fake_redis, owner, pause):
    from app.models.mcp_oauth import McpOAuthGrant

    user, _ = owner
    first_row, key = _key(db, user)
    _, other_key = _key(db, user)
    send = {"parts": [{"text": "per key"}]}

    first = await _call(fastapi_app, "POST", "/api/v1/drafts", key, send, {"Idempotency-Key": "same"})
    other = await _call(fastapi_app, "POST", "/api/v1/drafts", other_key, send, {"Idempotency-Key": "same"})
    assert first.status_code == other.status_code == 201
    assert "Idempotent-Replayed" not in other.headers
    assert other.json()["draft"]["id"] != first.json()["draft"]["id"]

    now = datetime.now(timezone.utc)
    if pause == "app":
        grant = db.get(McpOAuthGrant, db.get(Post, first.json()["draft"]["id"]).mcp_grant_id)
        grant.paused_at = now
    else:
        user.mcp_access_paused_at = now
    db.commit()
    replay = await _call(fastapi_app, "POST", "/api/v1/drafts", key, send, {"Idempotency-Key": "same"})
    assert replay.status_code == 403, replay.text
    assert replay.json()["code"] == ("app_paused" if pause == "app" else "access_paused")
    assert "Idempotent-Replayed" not in replay.headers


@pytest_db
async def test_draft_schedule_reschedule_cancel(fastapi_app, db, fake_redis, owner):
    user, _ = owner
    _, key = _key(db, user)
    post_id = (await _call(fastapi_app, "POST", "/api/v1/drafts", key, {"parts": [{"text": "plan"}]})).json()["draft"]["id"]

    scheduled = await _call(fastapi_app, "POST", f"/api/v1/drafts/{post_id}/schedule", key, {"scheduled_at": _soon(60)})
    assert scheduled.status_code == 201, scheduled.text
    assert scheduled.json()["preview_url"] is None
    row_id = scheduled.json()["scheduled_post_id"]

    later = _soon(180)
    moved = await _call(fastapi_app, "POST", f"/api/v1/deliveries/{row_id}/reschedule", key, {"scheduled_at": later})
    assert moved.status_code == 200, moved.text
    db.expire_all()
    assert abs((db.get(ScheduledPost, row_id).scheduled_at - datetime.fromisoformat(later)).total_seconds()) < 1

    cancelled = await _call(fastapi_app, "POST", f"/api/v1/deliveries/{row_id}/cancel", key)
    assert cancelled.status_code == 200, cancelled.text
    db.expire_all()
    assert db.get(Post, post_id).status == "draft"

    gone = await _call(fastapi_app, "POST", f"/api/v1/deliveries/{row_id}/reschedule", key, {"scheduled_at": later})
    assert gone.status_code == 404 and gone.json()["code"] == "not_found"


@pytest_db
async def test_posts_mode_schedule_and_its_missing_time(fastapi_app, db, fake_redis, owner):
    user, _ = owner
    _, key = _key(db, user)

    missing = await _call(fastapi_app, "POST", "/api/v1/posts", key, {"parts": [{"text": "t"}], "mode": "schedule"})
    assert missing.status_code == 422 and missing.json()["code"] == "validation_failed"
    assert db.query(Post).filter(Post.user_id == user.id).count() == 0

    response = await _call(fastapi_app, "POST", "/api/v1/posts", key, {
        "parts": [{"text": "later"}], "mode": "schedule", "scheduled_at": _soon(45),
    })
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "scheduled" and body["schedule"]["scheduled_post_id"]
    assert body["web_url"] and body["preview_url"] is None


@pytest_db
async def test_posts_mode_now_publishes_at_once_and_confirm_false_previews(fastapi_app, db, fake_redis, owner, dispatched, monkeypatch):
    user, _ = owner
    _, key = _key(db, user)

    async def settled(caller, body, *, started):
        return {**body, "status": "success", "permalink": "https://x.com/keyowner/status/1"}

    monkeypatch.setattr("app.mcp.publish_outcome.await_outcome", settled)

    asked = await _call(fastapi_app, "POST", "/api/v1/posts", key, {"parts": [{"text": "now?"}], "mode": "now", "confirm": False})
    assert asked.status_code == 201, asked.text
    preview = asked.json()
    assert preview["status"] == "needs_confirmation" and preview["needs_confirmation"] is True
    assert preview["preflight"]["confirmation_token"] and dispatched == []

    done = await _call(fastapi_app, "POST", "/api/v1/posts", key, {"parts": [{"text": "now!"}], "mode": "now"})
    assert done.status_code == 201, done.text
    body = done.json()
    assert body["status"] == "success" and body["publish"]["permalink"]
    assert len(dispatched) == 1
    task = db.get(PublishTask, dispatched[0])
    assert task.created_via == "api" and task.mcp_grant_id is not None


@pytest_db
async def test_posts_mode_now_publishes_though_browser_approval_is_on(fastapi_app, db, fake_redis, owner, dispatched):
    """The setting is for signed-in AI apps: a key's publish permission is the consent."""
    user, _ = owner
    user.mcp_require_browser_approval = True
    db.flush()
    _, key = _key(db, user)

    response = await _call(fastapi_app, "POST", "/api/v1/posts", key, {
        "parts": [{"text": "approve me"}], "mode": "now", "confirm": True,
    })

    body = response.json()
    assert "approval_url" not in body and body["status"] != "approval_required", response.text
    assert len(dispatched) == 1


@pytest.fixture()
def three_accounts(db, owner, monkeypatch):
    """The owner's X, Threads and Bluesky accounts, and a key's ``mode: now`` post to
    all three; ``outcomes[account]`` is raised instead of publishing there."""
    from app.api.routes.v1 import posts as posts_route
    from app.config import settings
    from tests.factories import make_bluesky_connection

    monkeypatch.setattr(settings, "plan_enforcement_enabled", False)  # three accounts, none suspended
    user, x = owner
    ids = [str(x.id), str(make_threads_connection(db, user).id), str(make_bluesky_connection(db, user).id)]
    _, key = _key(db, user)
    outcomes: dict = {}
    real = posts_route.run_operation

    async def published(op, caller, /, **kwargs):
        if op == "publish_draft" and kwargs["connection_id"] in outcomes:
            raise outcomes[kwargs["connection_id"]]
        return await real(op, caller, **kwargs)

    async def settled(caller, body, *, started):
        return {**body, "status": "success", "permalink": "https://example.com/1"}

    monkeypatch.setattr(posts_route, "run_operation", published)
    monkeypatch.setattr("app.mcp.publish_outcome.await_outcome", settled)
    send = {"parts": [{"text": "to all three"}], "connection_ids": ids, "mode": "now"}
    return SimpleNamespace(ids=ids, key=key, send=send, outcomes=outcomes)


def _lines(response) -> dict:
    return {line["connection_id"]: line for line in response.json()["deliveries"]}


@pytest_db
async def test_posts_mode_now_one_refused_account_does_not_hide_or_stop_the_others(
    fastapi_app, db, fake_redis, three_accounts, dispatched,
):
    from app.mcp.errors import RateLimited

    a, b, c = three_accounts.ids
    three_accounts.outcomes[b] = RateLimited("Write limit spent.", code="rate_limited")

    first = await _call(fastapi_app, "POST", "/api/v1/posts", three_accounts.key, three_accounts.send, {"Idempotency-Key": "now-3"})

    assert first.status_code == 201, first.text
    body, lines = first.json(), _lines(first)
    assert body["status"] == "mixed" and body["post_id"]
    assert [lines[i]["status"] for i in (a, b, c)] == ["success", "failed", "success"]
    assert lines[b]["ok"] is False and lines[b]["label"] and lines[b]["error"]["code"] == "rate_limited"
    assert f"/drafts/{body['post_id']}/preflight" in lines[b]["note"] and "/publish" in lines[b]["note"]
    sent = [str(db.get(PublishTask, task).social_connection_id) for task in dispatched]
    assert sorted(sent) == sorted([a, c])

    three_accounts.outcomes.clear()
    replay = await _call(fastapi_app, "POST", "/api/v1/posts", three_accounts.key, three_accounts.send, {"Idempotency-Key": "now-3"})
    assert replay.json() == body and len(dispatched) == 2


@pytest_db
async def test_posts_mode_now_a_lost_answer_is_unknown_never_not_sent(
    fastapi_app, db, fake_redis, three_accounts, dispatched,
):
    a, b, c = three_accounts.ids
    three_accounts.outcomes[b] = TimeoutError()

    response = await _call(fastapi_app, "POST", "/api/v1/posts", three_accounts.key, three_accounts.send)

    assert response.status_code == 202, response.text
    lines = _lines(response)
    assert response.json()["status"] == "mixed" and len(dispatched) == 2
    assert lines[b]["status"] == "unknown" and "error" not in lines[b]
    assert "may be live" in lines[b]["note"] and "delivered_to" in lines[b]["note"]


@pytest_db
async def test_posts_mode_now_every_account_refused_is_the_first_refusal(
    fastapi_app, db, fake_redis, three_accounts, dispatched,
):
    from app.mcp.errors import McpFailure

    for i, connection_id in enumerate(three_accounts.ids):
        three_accounts.outcomes[connection_id] = McpFailure(f"No {i}.", code="draft_changed" if i == 0 else "conflict")

    response = await _call(fastapi_app, "POST", "/api/v1/posts", three_accounts.key, three_accounts.send)

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "draft_changed" and response.json()["post_id"]
    assert "deliveries" not in response.json() and dispatched == []


@pytest_db
async def test_a_refused_step_after_the_draft_names_the_post(fastapi_app, db, fake_redis, owner, monkeypatch):
    """A refusal only the step can know (here a stubbed conflict) leaves the
    draft and names it; a knowable one (a bad time) refuses before it
    (``test_v1_b5b``)."""
    user, _ = owner
    _, key = _key(db, user)
    from app.api.routes.v1 import posts as posts_route
    from app.mcp.errors import McpFailure

    real = posts_route.run_operation

    async def refusing(op, caller, /, **kwargs):
        if op == "schedule_draft":
            raise McpFailure("Pace.", code="conflict")
        return await real(op, caller, **kwargs)

    monkeypatch.setattr(posts_route, "run_operation", refusing)
    response = await _call(fastapi_app, "POST", "/api/v1/posts", key, {
        "parts": [{"text": "later"}], "mode": "schedule", "scheduled_at": _soon(45),
    })

    assert response.status_code == 409, response.text
    problem = response.json()
    assert problem["post_id"] and db.get(Post, problem["post_id"]).status == "draft"


@pytest_db
async def test_a_drafts_only_key_cannot_publish(fastapi_app, db, fake_redis, owner):
    user, _ = owner
    _, key = api_keys.create_key(db, user, name="drafts", scopes=[])
    post_id = (await _call(fastapi_app, "POST", "/api/v1/drafts", key, {"parts": [{"text": "p"}]})).json()["draft"]["id"]

    response = await _call(fastapi_app, "POST", f"/api/v1/drafts/{post_id}/preflight", key)

    assert response.status_code == 403 and response.json()["code"] == "scope_required"


@pytest_db
async def test_posts_mode_queue_takes_the_next_slot_through_schedule_draft(fastapi_app, db, fake_redis, owner, monkeypatch):
    user, _ = owner
    _, key = _key(db, user)
    seen = []
    from app.mcp import schedule_ops

    real = schedule_ops.parse_when
    monkeypatch.setattr(schedule_ops, "parse_when", lambda value, name, zone=None: (seen.append(value), real(value, name, zone))[1])

    both = await _call(fastapi_app, "POST", "/api/v1/posts", key, {
        "parts": [{"text": "q"}], "mode": "queue", "scheduled_at": _soon(45),
    })
    assert both.status_code == 422 and both.json()["code"] == "validation_failed"
    assert db.query(Post).filter(Post.user_id == user.id).count() == 0

    response = await _call(fastapi_app, "POST", "/api/v1/posts", key, {"parts": [{"text": "queued"}], "mode": "queue"})
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["mode"] == "queue" and body["status"] == "scheduled"
    assert seen == ["next_slot"]
    row = db.get(ScheduledPost, body["schedule"]["scheduled_post_id"])
    assert row.scheduled_at == datetime.fromisoformat(body["schedule"]["scheduled_at"])
    assert row.scheduled_at > datetime.now(timezone.utc)


# --------------------------------------------------------------------------- #
# a retry after an unstored failure resumes on the saved draft
# --------------------------------------------------------------------------- #
@pytest_db
async def test_a_retry_after_a_429_schedules_the_first_draft_not_a_second(fastapi_app, db, fake_redis, owner, monkeypatch):
    from app.api.routes.v1 import posts as posts_route
    from app.mcp.errors import RateLimited

    user, _ = owner
    _, key = _key(db, user)
    real = posts_route.run_operation
    refused = []

    async def flaky(op, caller, **kwargs):
        if op == "schedule_draft" and not refused:
            refused.append(kwargs["post_id"])
            raise RateLimited("Write limit spent.", code="rate_limited")
        return await real(op, caller, **kwargs)

    monkeypatch.setattr(posts_route, "run_operation", flaky)
    send = {"parts": [{"text": "once"}], "mode": "schedule", "scheduled_at": _soon(45)}

    first = await _call(fastapi_app, "POST", "/api/v1/posts", key, send, {"Idempotency-Key": "resume-1"})
    assert first.status_code == 429 and first.json()["post_id"] == refused[0]
    again = await _call(fastapi_app, "POST", "/api/v1/posts", key, send, {"Idempotency-Key": "resume-1"})

    assert again.status_code == 201, again.text
    assert again.json()["post_id"] == refused[0] and again.json()["status"] == "scheduled"
    assert db.query(Post).filter(Post.user_id == user.id).count() == 1
    replay = await _call(fastapi_app, "POST", "/api/v1/posts", key, send, {"Idempotency-Key": "resume-1"})
    assert replay.headers["Idempotent-Replayed"] == "true" and replay.json() == again.json()


# --------------------------------------------------------------------------- #
# the status says what was scheduled
# --------------------------------------------------------------------------- #
@pytest_db
async def test_posts_schedule_reports_refused_and_partial_accounts(fastapi_app, db, fake_redis, owner, monkeypatch):
    from app.config import settings
    from tests.factories import make_bluesky_connection

    monkeypatch.setattr(settings, "plan_enforcement_enabled", False)  # three accounts, none suspended
    user, _x = owner
    threads = make_threads_connection(db, user)
    bluesky = make_bluesky_connection(db, user)
    _, key = _key(db, user)

    long = "a" * 600  # over Threads' 500 and Bluesky's 300
    refused = await _call(fastapi_app, "POST", "/api/v1/posts", key, {
        "parts": [{"text": long}], "connection_ids": [str(threads.id), str(bluesky.id)],
        "mode": "schedule", "scheduled_at": _soon(45),
    })
    assert refused.status_code >= 400, refused.text
    body = refused.json()
    assert body["post_id"] and [d["ok"] for d in body["schedule"]["deliveries"]] == [False, False]
    assert db.query(ScheduledPost).filter(ScheduledPost.user_id == user.id).count() == 0

    partial = await _call(fastapi_app, "POST", "/api/v1/posts", key, {
        "parts": [{"text": "b" * 400}], "connection_ids": [str(threads.id), str(bluesky.id)],
        "mode": "schedule", "scheduled_at": _soon(50),
    })
    assert partial.status_code == 201, partial.text
    assert partial.json()["status"] == "partially_scheduled"
    assert sorted(d["ok"] for d in partial.json()["schedule"]["deliveries"]) == [False, True]


# --------------------------------------------------------------------------- #
# labels on REST writes, tag on REST reads
# --------------------------------------------------------------------------- #
@pytest_db
async def test_rest_drafts_take_labels_and_reads_filter_by_tag(fastapi_app, db, fake_redis, owner):
    user, _ = owner
    _, key = _key(db, user)

    made = await _call(fastapi_app, "POST", "/api/v1/drafts", key, {"parts": [{"text": "tagged"}], "labels": ["launch"]})
    assert made.status_code == 201, made.text
    other = await _call(fastapi_app, "POST", "/api/v1/drafts", key, {"parts": [{"text": "plain"}]})
    tagged_id, other_id = made.json()["post_id"], other.json()["post_id"]

    listed = await _call(fastapi_app, "GET", "/api/v1/drafts?tag=launch", key)
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()["items"]] == [tagged_id]

    relabel = await _call(fastapi_app, "PATCH", f"/api/v1/drafts/{other_id}", key, {"labels": ["launch"]})
    assert relabel.status_code == 200, relabel.text
    both = await _call(fastapi_app, "GET", "/api/v1/drafts?tag=launch", key)
    assert sorted(item["id"] for item in both.json()["items"]) == sorted([tagged_id, other_id])

    scheduled = await _call(fastapi_app, "POST", f"/api/v1/drafts/{tagged_id}/schedule", key, {"scheduled_at": _soon(60)})
    assert scheduled.status_code == 201, scheduled.text
    deliveries = await _call(fastapi_app, "GET", "/api/v1/deliveries?tag=launch", key)
    none = await _call(fastapi_app, "GET", "/api/v1/deliveries?tag=nothing", key)
    assert deliveries.status_code == 200 and len(deliveries.json()["items"]) == 1, deliveries.text
    assert none.json()["items"] == []


# --------------------------------------------------------------------------- #
# Live — a refused or preview-only /posts call leaves no second draft
# --------------------------------------------------------------------------- #
@pytest_db
async def test_the_confirm_after_a_preview_publishes_the_previewed_draft(fastapi_app, db, fake_redis, owner, dispatched, monkeypatch):
    user, _ = owner
    _, key = _key(db, user)

    async def settled(caller, body, *, started):
        return {**body, "status": "success", "permalink": "https://x.com/keyowner/status/2"}

    monkeypatch.setattr("app.mcp.publish_outcome.await_outcome", settled)
    send = {"parts": [{"text": "one draft only"}], "mode": "now", "confirm": False}

    asked = await _call(fastapi_app, "POST", "/api/v1/posts", key, send)
    assert asked.status_code == 201 and asked.json()["status"] == "needs_confirmation", asked.text
    again = await _call(fastapi_app, "POST", "/api/v1/posts", key, send)
    assert again.json()["post_id"] == asked.json()["post_id"]
    done = await _call(fastapi_app, "POST", "/api/v1/posts", key, {**send, "confirm": True})

    assert done.status_code == 201, done.text
    assert done.json()["post_id"] == asked.json()["post_id"] and done.json()["status"] == "success"
    assert db.query(Post).filter(Post.user_id == user.id).count() == 1


@pytest_db
async def test_a_resend_after_a_refused_schedule_reuses_its_draft(fastapi_app, db, fake_redis, owner, monkeypatch):
    """No Idempotency-Key: the ``posting_too_often`` retry live QA saw (a 409
    since 11-19: a pace refusal names ``next_allowed_at``, no Retry-After)."""
    from app.api.routes.v1 import posts as posts_route
    from app.mcp.errors import RateLimited

    user, _ = owner
    _, key = _key(db, user)
    real = posts_route.run_operation
    refusals = []

    async def pacing(op, caller, **kwargs):
        if op == "schedule_draft" and len(refusals) < 2:
            refusals.append(kwargs["post_id"])
            raise RateLimited("Posting too often.", code="posting_too_often")
        return await real(op, caller, **kwargs)

    monkeypatch.setattr(posts_route, "run_operation", pacing)
    send = {"parts": [{"text": "paced"}], "mode": "schedule", "scheduled_at": _soon(45)}

    first = await _call(fastapi_app, "POST", "/api/v1/posts", key, send)
    second = await _call(fastapi_app, "POST", "/api/v1/posts", key, send)
    assert first.status_code == second.status_code == 409
    assert first.json()["post_id"] == second.json()["post_id"] == refusals[0] == refusals[1]
    later = await _call(fastapi_app, "POST", "/api/v1/posts", key, {**send, "scheduled_at": _soon(90)})
    assert later.status_code == 201 and later.json()["post_id"] == refusals[0], later.text
    assert db.query(Post).filter(Post.user_id == user.id).count() == 1

    # Finished: the same post sent again is a new draft, as before.
    fresh = await _call(fastapi_app, "POST", "/api/v1/posts", key, {"parts": send["parts"], "mode": "draft"})
    assert fresh.status_code == 201 and fresh.json()["post_id"] != refusals[0], fresh.text


@pytest_db
async def test_an_edited_leftover_draft_is_not_reused(fastapi_app, db, fake_redis, owner):
    user, _ = owner
    _, key = _key(db, user)
    send = {"parts": [{"text": "edit me later"}], "mode": "now", "confirm": False}

    asked = await _call(fastapi_app, "POST", "/api/v1/posts", key, send)
    post_id = asked.json()["post_id"]
    edited = await _call(fastapi_app, "PATCH", f"/api/v1/drafts/{post_id}", key, {"parts": [{"text": "edited in the app"}]})
    assert edited.status_code == 200, edited.text
    again = await _call(fastapi_app, "POST", "/api/v1/posts", key, send)

    assert again.status_code == 201 and again.json()["post_id"] != post_id


@pytest_db
async def test_drafts_take_several_posts_and_their_times_in_one_request(fastapi_app, db, fake_redis, owner):
    """Over REST: `posts` and `scheduled_at` on POST /drafts."""
    user, connection = owner
    _, key = _key(db, user)

    response = await _call(fastapi_app, "POST", "/api/v1/drafts", key, {
        "posts": [{"parts": [{"text": f"rest {i}"}], "scheduled_at": _soon(60 + 30 * i)} for i in range(2)],
    })
    assert response.status_code == 201, response.text
    body = response.json()
    assert len(body["drafts"]) == 2 and body["scheduled"] == 2
    assert [line["connection_id"] for line in body["deliveries"]] == [str(connection.id)] * 2

    both = await _call(fastapi_app, "POST", "/api/v1/drafts", key, {"parts": [{"text": "a"}], "posts": [{"parts": [{"text": "b"}]}]})
    assert both.status_code == 422 and both.json()["code"] == "invalid_argument"
    assert db.query(Post).filter(Post.user_id == user.id).count() == 2


@pytest_db
async def test_a_drafts_posts_connection_id_is_that_posts_account(fastapi_app, db, fake_redis, owner):
    """Over REST: taken in `posts[]` as on MCP, and in no served schema."""
    user, _connection = owner
    other = make_threads_connection(db, user, platform_username="other_threads")
    _, key = _key(db, user)

    response = await _call(fastapi_app, "POST", "/api/v1/drafts", key, {
        "posts": [{"parts": [{"text": "mine"}], "connection_id": str(other.id)}],
    })
    assert response.status_code == 201, response.text
    (draft,) = response.json()["drafts"]
    post = db.get(Post, UUID(draft["id"]))
    assert str(post.social_connection_id) == str(other.id)
    assert "connection_id" not in fastapi_app.openapi()["components"]["schemas"]["NewPost"]["properties"]


@pytest_db
async def test_connect_link_takes_the_account_to_reconnect(fastapi_app, db, fake_redis, owner):
    user, connection = owner
    _, key = _key(db, user)

    response = await _call(fastapi_app, "GET", f"/api/v1/networks/x/connect-link?connection_id={connection.id}", key)
    assert response.status_code == 200, response.text
    assert response.json()["reconnect"]["connection_id"] == str(connection.id)
    assert response.json()["connect_url"].endswith(f"&reconnect=1&account={connection.id}")


@pytest_db
async def test_a_preflight_on_a_key_asks_for_no_approval_and_its_token_publishes(
    fastapi_app, db, fake_redis, owner, dispatched, monkeypatch,
):
    user, _ = owner
    user.mcp_require_browser_approval = True
    db.flush()
    _, key = _key(db, user)

    async def settled(caller, body, *, started):
        return {**body, "status": "success", "permalink": "https://x.com/keyowner/status/2"}

    monkeypatch.setattr("app.mcp.publish_outcome.await_outcome", settled)
    saved = await _call(fastapi_app, "POST", "/api/v1/posts", key, {"parts": [{"text": "two calls"}]})
    post_id = saved.json()["post_id"]

    checked = (await _call(fastapi_app, "POST", f"/api/v1/drafts/{post_id}/preflight", key, {})).json()
    assert checked["approval_required"] is False and checked["approval_status"] == "not_required", checked
    assert "approval_url" not in checked and "yes" not in checked["note"]

    sent = await _call(fastapi_app, "POST", f"/api/v1/drafts/{post_id}/publish", key,
                       {"confirmation_token": checked["confirmation_token"]})
    assert sent.status_code == 200, sent.text
    assert len(dispatched) == 1
