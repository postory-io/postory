"""The second live API audit (MCP), each pinned where it was fixed:

* every field of a request body (its nested items too) and every query
  parameter has a description in the public contract, in single backticks;
  the item models a body shares with an MCP tool get theirs in the contract
  only, so no MCP tool schema grows;
* a list's ``limit`` states the cap the operation clamps it to;
* ``rate_limited`` on REST says which limit and to wait for Retry-After,
  with no AI-app wording; MCP keeps its own;
* a body or query refused before the handler still carries ``acting_as``; a
  body that is not JSON says so, field ``body`` (was field ``"1"``);
* ``Idempotency-Key`` is declared exactly on the routes that honour it, and
  ``POST /webhooks`` honours it (a retry made a second webhook).
"""

from __future__ import annotations

import inspect
import json

import httpx
import pytest

from app.api.routes.v1 import SHARED_FIELD_DOCS, public_openapi, public_routes
from app.api.v1_invoke import problem_response
from app.mcp import import_runs_ops
from app.mcp.draft_inputs import NewPost, EditPart, EditVersion, NewPart, NewVersion
from app.mcp.ratelimit import RateClass, _limited
from app.mcp.tools_bulk import BulkDeliveryItem, BulkDraftItem
from app.mcp.tools_reply import ReplyItem
from app.models.webhook import WebhookEndpoint
from app.services import api_keys
from app.utils import url_safety
from tests.factories import make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

#: Served only behind a settings flag production leaves off (the agent
#: bundle drops it from the docs' copy).
FLAGGED_BODIES = {"WritePostsBody"}


def _refs(node) -> set[str]:
    return {part.split('"')[0].rsplit("/", 1)[-1] for part in json.dumps(node).split('"$ref": "')[1:]}


def _body_schemas(doc: dict) -> set[str]:
    """Every component a request body reaches, nested items included."""
    schemas = doc["components"]["schemas"]
    todo = {ref for ops in doc["paths"].values() for o in ops.values() for ref in _refs(o.get("requestBody", {}))}
    seen: set[str] = set()
    while todo:
        name = todo.pop()
        if name in seen or name not in schemas:
            continue
        seen.add(name)
        todo |= _refs(schemas[name].get("properties", {}))
    return seen - FLAGGED_BODIES


def test_every_body_field_and_query_parameter_is_described(fastapi_app):
    doc = public_openapi(fastapi_app)
    schemas = doc["components"]["schemas"]
    bare = [
        f"{name}.{field}"
        for name in _body_schemas(doc)
        for field, prop in schemas[name].get("properties", {}).items()
        if not prop.get("description")
    ]
    bare += [
        f"{method.upper()} {path} ?{param['name']}"
        for path, ops in doc["paths"].items()
        for method, o in ops.items()
        for param in o.get("parameters", [])
        if param["in"] == "query" and not param.get("description")
    ]
    assert bare == []


def test_the_contract_quotes_in_single_backticks(fastapi_app):
    assert "``" not in json.dumps(public_openapi(fastapi_app))


def test_shared_item_docs_land_in_the_contract_and_not_in_mcp_schemas(fastapi_app):
    schemas = public_openapi(fastapi_app)["components"]["schemas"]
    for name, fields in SHARED_FIELD_DOCS.items():
        for field, text in fields.items():
            assert schemas[name]["properties"][field]["description"] == text, (name, field)
    # The MCP tools validate against these models: a description on them is
    # served in every session's tool schemas (the catalog budget).
    for model in (NewPart, EditPart, NewVersion, EditVersion, NewPost, BulkDraftItem, BulkDeliveryItem, ReplyItem):
        props = model.model_json_schema()["properties"]
        assert not [f for f, p in props.items() if "description" in p], model.__name__


def test_a_list_limit_states_its_cap(fastapi_app):
    doc = public_openapi(fastapi_app)
    (limit,) = [p for p in doc["paths"]["/api/v1/imports"]["get"]["parameters"] if p["name"] == "limit"]
    assert f"1-{import_runs_ops.LIST_CAP}" in limit["description"]
    assert f"read as {import_runs_ops.LIST_CAP}" in limit["description"]


def test_rate_limited_reads_for_an_api_client():
    exc = _limited(RateClass.WRITE, "m", 60, bucket=0, cap=30, current=31)

    response = problem_response(exc)
    body = json.loads(bytes(response.body))

    assert response.status_code == 429 and response.headers["Retry-After"]
    assert body["message"].startswith("You have reached Postory's limit of 30 write calls per minute")
    assert "Retry-After" in body["message"] and "AI apps" in body["message"]
    assert "for AI apps" not in body["message"]
    assert "for AI apps" in exc.to_dict()["message"]  # MCP's own words


def test_idempotency_key_is_declared_where_it_is_honoured(fastapi_app):
    for route in public_routes(fastapi_app):
        declared = any(p.get("name") == "Idempotency-Key" for p in route.openapi_extra.get("parameters", []))
        honoured = "await idempotent(" in inspect.getsource(route.endpoint)
        assert declared == honoured, f"{sorted(route.methods)} {route.path}"


async def _request(app, method: str, path: str, key: str, **kw) -> httpx.Response:
    headers = {"Authorization": f"Bearer {key}", **kw.pop("headers", {})}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        return await client.request(method, path, headers=headers, **kw)


@pytest.mark.db
async def test_a_refusal_before_the_handler_names_the_caller(fastapi_app, db, fake_redis):
    user = make_user(db)
    make_x_connection(db, user, platform_user_id="1", platform_username="me")
    _row, key = api_keys.create_key(db, user, name="script", scopes=[])

    body = await _request(fastapi_app, "POST", "/api/v1/drafts", key, json={"parts": []})
    query = await _request(fastapi_app, "GET", "/api/v1/drafts?status=nope", key)

    for response in (body, query):
        assert response.status_code == 422, response.text
        assert response.json()["acting_as"]["postory"] == user.email


@pytest.mark.db
async def test_a_body_that_is_not_json_says_so_and_names_the_caller(fastapi_app, db, fake_redis):
    user = make_user(db)
    _row, key = api_keys.create_key(db, user, name="script", scopes=[])
    bad = {"content": b"{bad", "headers": {"Content-Type": "application/json"}}

    response = await _request(fastapi_app, "POST", "/api/v1/drafts", key, **bad)
    no_key = await _request(fastapi_app, "POST", "/api/v1/drafts", "pst_not_a_key", **bad)

    assert response.status_code == 422, response.text
    body = response.json()
    assert body["message"].startswith("The body is not valid JSON: ") and "at character 1" in body["message"]
    assert [issue["field"] for issue in body["issues"]] == ["body"]
    assert body["acting_as"]["postory"] == user.email
    assert "acting_as" not in no_key.json()


@pytest.mark.db
async def test_a_webhook_create_retried_with_its_key_makes_one(fastapi_app, db, fake_redis, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "webhooks_allow_private_targets", False)
    monkeypatch.setattr(url_safety, "_resolve", lambda host: ["93.184.216.34"])
    user = make_user(db)
    _row, key = api_keys.create_key(db, user, name="script", scopes=[])
    create = {"url": "https://hooks.example.com/in", "events": ["post.published"]}

    first, retry = [
        await _request(fastapi_app, "POST", "/api/v1/webhooks", key, json=create, headers={"Idempotency-Key": "k1"})
        for _ in range(2)
    ]

    assert first.status_code == retry.status_code == 201, first.text
    assert retry.headers.get("Idempotent-Replayed") == "true"
    assert retry.json()["webhook"]["id"] == first.json()["webhook"]["id"]
    assert db.query(WebhookEndpoint).filter(WebhookEndpoint.user_id == user.id).count() == 1
