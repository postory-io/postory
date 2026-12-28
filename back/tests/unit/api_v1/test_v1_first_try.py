"""What a REST client's first try met on the live API audit (MCP), each
pinned where it was fixed:

* a route that picks one account by a ``connection_id`` query parameter documents the 404 and the
  ``409 account_choice_required`` it answers;
* a pace refusal is a 409 with ``next_allowed_at`` and no Retry-After (was a
  429 ``Retry-After: 518998`` on a schedule), worded for the account's network;
* a body that is not JSON says how to send one;
* a bulk item's refusal names REST routes, not MCP tools;
* a browser can read the headers the docs tell it to read;
* a Bluesky post id (an at:// URI) reaches ``GET /archive/media/{post_id}``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest
from starlette.routing import Match

from app.api.routes.v1 import OPERATION_KEY, public_openapi, public_routes
from app.api.v1_invoke import STATUS_BY_CODE, problem_response
from app.mcp.errors import RateLimited
from app.services import api_keys
from app.services.publish import pacing
from tests.factories import make_bluesky_connection, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

PACE_CODES = ("posting_too_often", "daily_post_limit", "replying_too_often", "reply_daily_limit")
#: Take a connection_id but find their object across every account (or, the
#: calendar, list every account when none is chosen): no 409.
#: `get_connect_link` reads its `connection_id` only to name the
#: account a reconnect link is for: never a choice to ask.
#: The three searches cover every archive account when none is named.
NO_ACCOUNT_CHOICE = {
    "get_post_stats", "get_post_media", "get_platform_rules", "list_scheduled", "get_connect_link",
    "search_posts", "search_replies", "search_replies_by_parent", "list_posts", "list_replies",
    "list_tool_connectors",  # its connection_id is a tool connector's, not a social account's
}


def test_every_account_route_documents_404_and_409(fastapi_app):
    doc = public_openapi(fastapi_app)
    missing = []
    for path, item in doc["paths"].items():
        for method, op in item.items():
            names = {p["name"] for p in op.get("parameters", []) if p["in"] == "query"}
            if "connection_id" not in names:
                continue
            want = ("404",) if op[OPERATION_KEY] in NO_ACCOUNT_CHOICE else ("404", "409")
            missing += [f"{method.upper()} {path} {code}" for code in want if code not in op["responses"]]
    assert not missing, missing


@pytest.mark.parametrize("code", PACE_CODES)
def test_a_pace_refusal_is_409_without_retry_after(code):
    assert STATUS_BY_CODE[code] == 409
    later = (datetime.now(timezone.utc) + timedelta(days=6)).isoformat()
    response = problem_response(RateLimited("taken", code=code, next_allowed_at=later))
    assert response.status_code == 409
    assert "retry-after" not in response.headers


def test_a_pace_message_names_the_accounts_network():
    slot = datetime(2026, 11, 25, 16, 10, tzinfo=timezone.utc)
    gap = timedelta(minutes=10)
    bluesky = pacing._message("posting_too_often", "me.bsky.social", gap, 30, slot, "bluesky")
    assert "Bluesky can restrict or ban" in bluesky and "X can" not in bluesky
    assert "Threads treats repeated" in pacing._message("duplicate_content", None, gap, 30, slot, "threads")
    assert "X can restrict or ban" in pacing._message("daily_post_limit", "me", gap, 30, slot)


def test_a_bluesky_post_id_reaches_the_post_media_route(fastapi_app):
    uri = "at://did:plc:abc/app.bsky.feed.post/3n2cabxbaer2a"
    (route,) = [r for r in public_routes(fastapi_app) if r.openapi_extra[OPERATION_KEY] == "get_post_media"]
    match, child = route.matches({"type": "http", "path": f"/api/v1/archive/media/{uri}", "method": "GET"})
    assert match == Match.FULL
    assert child["path_params"]["post_id"] == uri


async def _request(app, method: str, path: str, key: str | None = None, **kw) -> httpx.Response:
    headers = {**({"Authorization": f"Bearer {key}"} if key else {}), **kw.pop("headers", {})}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        return await client.request(method, path, headers=headers, **kw)


@pytest.mark.db
async def test_a_body_that_is_not_json_says_how_to_send_one(fastapi_app, db, fake_redis):
    user = make_user(db)
    make_x_connection(db, user, platform_user_id="1", platform_username="me")
    _row, key = api_keys.create_key(db, user, name="script", scopes=[])

    # `curl -d '{…}'` without the header sends a form.
    form = await _request(
        fastapi_app, "POST", "/api/v1/drafts", key, content=b'{"parts":[{"text":"hi"}]}',
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    empty = await _request(fastapi_app, "POST", "/api/v1/drafts", key)

    assert form.status_code == 422, form.text
    assert form.json()["code"] == "validation_failed"
    assert "Content-Type: application/json" in form.json()["message"]
    assert [i["field"] for i in form.json()["issues"]] == ["body"]
    assert empty.status_code == 422
    assert "takes a JSON object body" in empty.json()["message"]


@pytest.mark.db
async def test_a_bulk_cancel_refusal_names_rest_routes(fastapi_app, db, fake_redis):
    user = make_user(db)
    make_bluesky_connection(db, user)
    _row, key = api_keys.create_key(db, user, name="script", scopes=["postory:publish"])

    response = await _request(
        fastapi_app, "POST", "/api/v1/deliveries/bulk", key,
        json={"action": "cancel", "items": [{"scheduled_post_id": "00000000-0000-0000-0000-000000000000"}]},
    )

    assert response.status_code == 200, response.text
    (item,) = response.json()["results"]
    assert item["error"]["code"] == "not_found"
    assert "GET /api/v1/deliveries" in item["error"]["message"]
    assert "list_scheduled" not in item["error"]["message"]


async def test_a_browser_may_read_the_documented_headers(fastapi_app):
    response = await _request(fastapi_app, "GET", "/api/v1/openapi.json", headers={"Origin": "https://tool.example"})
    exposed = {h.strip().lower() for h in response.headers["access-control-expose-headers"].split(",")}
    assert {"retry-after", "idempotent-replayed", "allow"} <= exposed


@pytest.mark.db
async def test_a_json_object_our_model_check_refuses_answers_that_checks_sentence(fastapi_app, db, fake_redis):
    """`{}` on delete-from-network answered "The request body must
    be a JSON object." — it is one. A model-level check's own sentence answers, with no
    pydantic "Value error," prefix; a body that is no object keeps its own message."""
    import uuid

    user = make_user(db)
    make_x_connection(db, user, platform_user_id="1", platform_username="me")
    _row, key = api_keys.create_key(db, user, name="script", scopes=["postory:publish"])
    route = f"/api/v1/posts/{uuid.uuid4()}/delete-from-network"

    empty_object = await _request(fastapi_app, "POST", route, key, json={})
    a_list = await _request(fastapi_app, "POST", route, key, json=[])

    assert empty_object.status_code == 422, empty_object.text
    body = empty_object.json()
    assert body["code"] == "validation_failed"
    assert body["message"] == "Name delivery_ids or connection_ids."
    assert body["issues"] == [{"field": "body", "message": "Name delivery_ids or connection_ids."}]
    assert a_list.status_code == 422
    assert a_list.json()["message"] == "The request body must be a JSON object."
