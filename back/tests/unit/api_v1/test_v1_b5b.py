"""B5's qa findings on ``/api/v1``: REST words for an MCP
hint, attach before the PUT, ``POST /posts`` refusing before its draft, the
documented statuses and header, slots that agree with ``mode: queue``, the
problem+json 404/405, ``post_id`` on draft answers, and the default account
over REST. That no REST sentence names an MCP tool: ``test_v1_rest_words``."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.api.routes.v1 import public_openapi
from app.api.v1_invoke import json_answer, problem_response
from app.api.v1_rest_text import rest_text
from app.edition_text import SELLS
from app.mcp import errors
from app.mcp.scopes import SCOPE_PUBLISH
from app.models.post import Post
from app.models.post_media import PostMedia
from app.services import api_keys
from tests.factories import make_credit_purchase, make_post, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._media_support import store  # noqa: F401  (fixture import)

TASK = "6f1c2f9e-1111-4111-8111-111111111111"


# --------------------------------------------------------------------------- #
# REST words — no DB
# --------------------------------------------------------------------------- #
def test_a_marked_hint_names_the_route_and_fills_its_own_id():
    failure = errors.McpFailure(
        "In progress.", code="already_publishing", task_id=TASK,
        hint="Poll get_publish_status with that task_id.", hint_id="poll_task",
    )
    # MCP keeps its words.
    assert errors.error_body(failure)["hint"] == "Poll get_publish_status with that task_id."

    problem = json.loads(bytes(problem_response(failure).body))
    assert problem["hint"] == f"Poll GET /api/v1/deliveries/{TASK}."
    assert problem["hint_id"] == "poll_task" and problem["status"] == 409


def test_message_ids_notes_and_nested_items_are_rewritten_unknown_ones_kept():
    answer = {
        "note": "Re-time it with bulk_deliveries action reschedule.", "hint_id": "reschedule_existing",
        "scheduled_post_id": "sp-1",
        "deliveries": [{"message": "check list_scheduled", "message_id": "delivery_not_found"}],
        "other": {"hint": "as is", "hint_id": "no_such_id"},
    }
    out = json.loads(bytes(json_answer(answer).body))
    assert out["note"].endswith("POST /api/v1/deliveries/sp-1/reschedule.")
    assert "GET /api/v1/deliveries" in out["deliveries"][0]["message"]
    assert out["other"]["hint"] == "as is"


def test_rest_text_leaves_plain_values_alone():
    assert rest_text([1, "a", None, {"hint": "h"}]) == [1, "a", None, {"hint": "h"}]


# --------------------------------------------------------------------------- #
# OpenAPI
# --------------------------------------------------------------------------- #
def test_openapi_documents_the_key_header_202_and_the_route_statuses(fastapi_app):
    paths = public_openapi(fastapi_app)["paths"]
    posts = paths["/api/v1/posts"]["post"]
    sold = {"402"} if SELLS else set()  # an edition that sells nothing never runs out of credits
    assert {"201", "202", "404", "409"} | sold <= set(posts["responses"])
    assert [p["name"] for p in posts["parameters"]] == ["Idempotency-Key"]
    for path in ("/api/v1/drafts", "/api/v1/drafts/{post_id}/publish", "/api/v1/drafts/{post_id}/schedule",
                 "/api/v1/replies"):
        assert "Idempotency-Key" in [p["name"] for p in paths[path]["post"].get("parameters", [])], path
    attach = paths["/api/v1/media/{media_id}/attach"]["post"]["responses"]
    assert {"404", "409", "410", "413"} <= set(attach)
    assert attach["410"]["content"]["application/problem+json"]["schema"] == {"$ref": "#/components/schemas/Problem"}
    assert "404" in paths["/api/v1/deliveries/{task_id}"]["get"]["responses"]
    assert "Idempotency-Key" not in [p["name"] for p in paths["/api/v1/me"]["get"].get("parameters", [])]


# --------------------------------------------------------------------------- #
# Over HTTP
# --------------------------------------------------------------------------- #
async def _call(app, method: str, path: str, key: str | None = None, json=None) -> httpx.Response:
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        return await client.request(method, path, headers=headers, json=json)


async def test_unknown_v1_paths_and_methods_are_problem_json(fastapi_app):
    missing = await _call(fastapi_app, "GET", "/api/v1/no-such-thing")
    assert missing.status_code == 404
    assert missing.headers["content-type"].startswith("application/problem+json")
    assert missing.json()["code"] == "not_found"

    wrong = await _call(fastapi_app, "DELETE", "/api/v1/posts")
    assert wrong.status_code == 405 and wrong.json()["code"] == "method_not_allowed"
    assert "POST" in wrong.headers["allow"]

    # Outside the public API FastAPI answers as before.
    elsewhere = await _call(fastapi_app, "GET", "/api/no-such-thing")
    assert elsewhere.status_code == 404 and elsewhere.json() == {"detail": "Not Found"}


@pytest.fixture()
def owner(db):
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    connection = make_x_connection(db, user, platform_user_id="1", platform_username="keyowner")
    return user, connection


def _soon(**delta) -> str:
    return (datetime.now(timezone.utc) + timedelta(**delta)).isoformat()


@pytest.mark.db
async def test_posts_refuses_a_bad_time_or_a_missing_scope_before_any_draft(fastapi_app, db, fake_redis, owner):
    user, _ = owner
    _, key = api_keys.create_key(db, user, name="script", scopes=[SCOPE_PUBLISH])
    for when in ("tomorrow-ish", _soon(seconds=30), _soon(days=31)):
        response = await _call(fastapi_app, "POST", "/api/v1/posts", key, {
            "parts": [{"text": "t"}], "mode": "schedule", "scheduled_at": when,
        })
        assert response.status_code == 422, (when, response.text)
        assert response.json()["code"] == "invalid_argument" and "post_id" not in response.json()

    _, drafts_only = api_keys.create_key(db, user, name="drafts", scopes=[])
    for mode in ("schedule", "queue", "now"):
        body = {"parts": [{"text": "t"}], "mode": mode}
        if mode == "schedule":
            body["scheduled_at"] = _soon(hours=2)
        response = await _call(fastapi_app, "POST", "/api/v1/posts", drafts_only, body)
        assert response.status_code == 403 and response.json()["code"] == "scope_required", mode
    assert db.query(Post).filter(Post.user_id == user.id).count() == 0


@pytest.mark.db
async def test_slots_list_where_queue_lands(fastapi_app, db, fake_redis, owner):
    user, connection = owner
    _, key = api_keys.create_key(db, user, name="script", scopes=[SCOPE_PUBLISH])

    slots = await _call(fastapi_app, "GET", f"/api/v1/accounts/{connection.id}/slots?count=3", key)
    assert slots.status_code == 200, slots.text
    body = slots.json()
    assert body["source"] == "default" and len(body["slots"]) == 3
    assert {s["time"] for s in body["weekly"]} == {"09:00", "17:00"}
    first, second = body["slots"][0]["at"], body["slots"][1]["at"]

    queued = await _call(fastapi_app, "POST", "/api/v1/posts", key, {"parts": [{"text": "q1"}], "mode": "queue"})
    assert queued.status_code == 201, queued.text
    assert datetime.fromisoformat(queued.json()["schedule"]["scheduled_at"]) == datetime.fromisoformat(first)
    # The answer's draft is read after the step, not create_draft's snapshot.
    assert queued.json()["draft"]["status"] == "scheduled" and queued.json()["draft"]["schedules"]

    after = (await _call(fastapi_app, "GET", f"/api/v1/accounts/{connection.id}/slots", key)).json()
    assert datetime.fromisoformat(after["slots"][0]["at"]) == datetime.fromisoformat(second)


@pytest.mark.db
async def test_attach_before_the_put_says_put_first_and_an_old_link_says_expired(fastapi_app, db, fake_redis, store, monkeypatch):
    monkeypatch.setattr(
        "app.services.r2_storage.generate_presigned_upload_url",
        lambda key, content_type, expires_in=3600: f"https://r2.invalid/{key}",
    )
    user = make_user(db)
    make_x_connection(db, user, platform_user_id="1", platform_username="me")
    _, key = api_keys.create_key(db, user, name="uploader", scopes=[])
    post = make_post(db, user, content="pic")
    media_id = (await _call(fastapi_app, "POST", "/api/v1/media", key, {
        "post_id": str(post.id), "file_name": "a.png", "mime_type": "image/png", "file_size": 100,
    })).json()["media_id"]

    early = await _call(fastapi_app, "POST", f"/api/v1/media/{media_id}/attach", key)
    assert early.status_code == 410 and early.json()["code"] == "upload_not_found"
    assert "PUT the file" in early.json()["message"]

    row = db.get(PostMedia, media_id)
    row.created_at = datetime.now(timezone.utc) - timedelta(hours=2)
    db.commit()
    late = await _call(fastapi_app, "POST", f"/api/v1/media/{media_id}/attach", key)
    assert late.status_code == 410 and late.json()["code"] == "upload_link_expired"


@pytest.mark.db
async def test_draft_answers_carry_post_id(fastapi_app, db, fake_redis, owner):
    user, _ = owner
    _, key = api_keys.create_key(db, user, name="script", scopes=[])
    created = await _call(fastapi_app, "POST", "/api/v1/drafts", key, {"parts": [{"text": "one"}]})
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["post_id"] == body["draft"]["id"]

    edited = await _call(fastapi_app, "PATCH", f"/api/v1/drafts/{body['post_id']}", key, {"parts": [{"text": "two"}]})
    assert edited.status_code == 200, edited.text
    assert edited.json()["post_id"] == body["post_id"]


@pytest.mark.db
async def test_the_default_account_over_rest(fastapi_app, db, fake_redis, owner):
    user, first = owner
    second = make_x_connection(db, user, platform_user_id="2", platform_username="second")
    _, key = api_keys.create_key(db, user, name="script", scopes=[])
    setter = "PUT /api/v1/accounts/{connection_id}/default"

    listed = (await _call(fastapi_app, "GET", "/api/v1/accounts", key)).json()
    assert setter in listed["write_choice"] and "set_default_account" not in listed["write_choice"]
    refused = await _call(fastapi_app, "POST", "/api/v1/drafts", key, {"parts": [{"text": "one"}]})
    assert refused.status_code == 409 and refused.json()["code"] == "account_choice_required"
    assert setter in refused.json()["hint"] and "set_default_account" not in refused.json()["hint"]

    made = await _call(fastapi_app, "PUT", f"/api/v1/accounts/{second.id}/default", key)
    assert made.status_code == 200, made.text
    assert made.json()["default_account"]["connection_id"] == str(second.id)
    created = await _call(fastapi_app, "POST", "/api/v1/drafts", key, {"parts": [{"text": "one"}]})
    assert created.status_code == 201, created.text
    assert "write_choice" not in (await _call(fastapi_app, "GET", "/api/v1/accounts", key)).json()

    other = await _call(fastapi_app, "PUT", f"/api/v1/accounts/{TASK}/default", key)
    assert other.status_code == 404 and other.json()["code"] == "not_found"
    assert other.json()["hint"].startswith("GET /api/v1/accounts")

    cleared = await _call(fastapi_app, "DELETE", "/api/v1/accounts/default", key)
    assert cleared.status_code == 200 and cleared.json()["default_account"] is None
    again = await _call(fastapi_app, "POST", "/api/v1/drafts", key, {"parts": [{"text": "two"}]})
    assert again.status_code == 409 and first


@pytest.mark.db
async def test_a_spent_confirmation_points_at_the_preflight_route(fastapi_app, db, fake_redis, owner):
    user, _ = owner
    _, key = api_keys.create_key(db, user, name="script", scopes=[SCOPE_PUBLISH])
    post = make_post(db, user, content="hello")
    response = await _call(fastapi_app, "POST", f"/api/v1/drafts/{post.id}/publish", key, {
        "confirmation_token": "pct_" + "a" * 40,
    })
    assert response.status_code == 409, response.text
    problem = response.json()
    assert problem["code"] == "confirmation_expired"
    assert f"POST /api/v1/drafts/{post.id}/preflight" not in problem["message"]  # no post_id in the problem
    assert "POST /api/v1/drafts/{post_id}/preflight" in problem["message"]
    assert "preflight_publish" not in problem["message"]
