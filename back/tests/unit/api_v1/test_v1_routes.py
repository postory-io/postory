"""The public ``/api/v1`` routes: each one runs one Postory
operation through the MCP guard with a ``pst_`` key — same answer as the MCP
tool, refusals as problem+json, the rate limit taken once — and the web app's
own ``/api/v1/*`` routes stay on the login session.

``v1_routes_golden.json`` freezes route -> operation -> scope, class and rate
bucket: a route that changes what it runs, or a tool that changes its scope
under a route, is a reviewed diff. Regenerate with ``REGEN_V1_ROUTES_GOLDEN=1``.
"""

from __future__ import annotations

import inspect
import json
import os
import typing
from pathlib import Path

import httpx
import pytest
from fastapi.routing import APIRoute

from app.api.routes.v1 import OPERATION_KEY, public_routes
from app.api.v1_invoke import operation_spec
from app.mcp import ratelimit
from app.mcp.errors import RateLimited
from app.mcp.scopes import SCOPE_DATA
from app.models.mcp_oauth import McpAuditEvent, McpCallLog
from app.services import api_keys
from tests.factories import make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

GOLDEN = Path(__file__).with_name("v1_routes_golden.json")


def _table(app) -> dict[str, dict]:
    out = {}
    for route in public_routes(app):
        spec = operation_spec(route.openapi_extra[OPERATION_KEY])
        for method in sorted(route.methods):
            # `path_format`: the path as the document names it (`{post_id}`,
            # not the route's `{post_id:path}` convertor).
            out[f"{method} {route.path_format}"] = {
                "operation": spec.name, "scope": spec.scope,
                "class": spec.tool_class.value, "rate": spec.rate_class.value,
            }
    return dict(sorted(out.items()))


def test_routes_match_the_golden_operation_table(fastapi_app):
    live = _table(fastapi_app)
    if os.environ.get("REGEN_V1_ROUTES_GOLDEN") == "1":
        GOLDEN.write_text(json.dumps(live, indent=2) + "\n", encoding="utf-8")
    assert live == json.loads(GOLDEN.read_text(encoding="utf-8")), (
        "The public /api/v1 route table moved; review, then REGEN_V1_ROUTES_GOLDEN=1."
    )


#: A parameter answered by an operation of its own, not the route's: ``link`` reads one post.
OWN_OPERATION = {("/api/v1/drafts", "link"): "find_draft_by_link"}


def test_every_route_parameter_is_its_operations_parameter(fastapi_app):
    """A route's query and path names are the tool's own parameter names, and a
    choice list is the tool's own — so a renamed tool parameter cannot be
    silently dropped on REST."""
    for route in public_routes(fastapi_app):
        spec = operation_spec(route.openapi_extra[OPERATION_KEY])
        body = inspect.signature(spec.body).parameters
        hints = typing.get_type_hints(spec.body, include_extras=True)
        for param in (*route.dependant.query_params, *route.dependant.path_params):
            if own := OWN_OPERATION.get((route.path, param.name)):
                assert param.name in inspect.signature(operation_spec(own).body).parameters
                continue
            assert param.name in body, f"{route.path}: {param.name!r} is not a {spec.name} parameter"
            want = _choices(hints.get(param.name))
            if want:
                assert _choices(param.field_info.annotation) == want, f"{route.path}: {param.name}"


def _choices(annotation) -> frozenset:
    found: set = set()
    stack = [annotation]
    while stack:
        node = stack.pop()
        if typing.get_origin(node) is typing.Literal:
            found.update(typing.get_args(node))
        else:
            stack.extend(typing.get_args(node))
    return frozenset(found)


def test_app_routes_under_v1_are_not_public_api_routes(fastapi_app):
    public = {r.path for r in public_routes(fastapi_app)}
    app_v1 = {
        r.path for r in fastapi_app.routes
        if isinstance(r, APIRoute) and r.path.startswith(("/api/v1/scheduled-posts", "/api/v1/calendar/"))
    }
    assert app_v1 and not (public & app_v1)


# --------------------------------------------------------------------------- #
# Over HTTP
# --------------------------------------------------------------------------- #
async def _get(app, path: str, key: str | None = None, **params) -> httpx.Response:
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        return await client.get(path, headers=headers, params=params)


@pytest.mark.db
async def test_openapi_lists_only_the_public_routes_with_the_bearer_scheme(fastapi_app):
    response = await _get(fastapi_app, "/api/v1/openapi.json")
    assert response.status_code == 200
    doc = response.json()
    served = {
        f"{method.upper()} {path}": op[OPERATION_KEY]
        for path, item in doc["paths"].items() for method, op in item.items()
    }
    assert served == {route: row["operation"] for route, row in _table(fastapi_app).items()}
    assert doc["components"]["securitySchemes"]["apiKey"] == {
        "type": "http", "scheme": "bearer", "bearerFormat": "pst_ API key",
    }
    assert doc["security"] == [{"apiKey": []}]


@pytest.mark.db
async def test_a_key_reads_accounts_once_through_the_guard(fastapi_app, db, fake_redis, monkeypatch):
    user = make_user(db)
    make_x_connection(db, user, platform_user_id="1", platform_username="keyowner")
    row, key = api_keys.create_key(db, user, name="script", scopes=[])
    takes = []
    real = ratelimit.take
    monkeypatch.setattr(ratelimit, "take", lambda *a, **kw: (takes.append(a), real(*a, **kw))[1])

    response = await _get(fastapi_app, "/api/v1/accounts", key)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["acting_as"]["postory"] == user.email
    assert [a["handle"] for a in body["accounts"]] == ["keyowner"]
    assert len(takes) == 1
    (audit,) = db.query(McpAuditEvent).filter(
        McpAuditEvent.user_id == user.id, McpAuditEvent.tool == "list_accounts"
    ).all()
    assert (audit.tool, audit.status, audit.transport) == ("list_accounts", "ok", "rest")
    assert audit.client_id == f"apikey:{row['id']}"
    (log,) = db.query(McpCallLog).filter(McpCallLog.user_id == user.id).all()
    assert (log.tool, log.status, log.client_id) == ("list_accounts", "ok", f"apikey:{row['id']}")
    assert "keyowner" in log.response_text


@pytest.mark.db
async def test_me_names_the_key_and_its_scopes(fastapi_app, db, fake_redis):
    user = make_user(db)
    _, key = api_keys.create_key(db, user, name="cron", scopes=[SCOPE_DATA])

    body = (await _get(fastapi_app, "/api/v1/me", key)).json()

    assert body["key"] == {"name": "cron", "kind": "api_key"}
    assert body["scopes"] == ["postory:read", "postory:drafts", "postory:data"]
    assert body["user_id"] == str(user.id)


@pytest.mark.db
async def test_no_key_and_a_revoked_key_get_a_401_problem(fastapi_app, db, fake_redis):
    user = make_user(db)
    row, key = api_keys.create_key(db, user, name="gone", scopes=[])
    api_keys.revoke_key(db, user, row["id"])

    for response in (
        await _get(fastapi_app, "/api/v1/accounts"),
        await _get(fastapi_app, "/api/v1/accounts", key),
    ):
        assert response.status_code == 401
        assert response.headers["content-type"] == "application/problem+json"
        assert response.headers["www-authenticate"] == 'Bearer realm="postory-api"'
        assert response.json()["code"] == "unauthorized"


@pytest.mark.db
async def test_a_key_without_the_scope_gets_403_scope_required(fastapi_app, db, fake_redis):
    user = make_user(db)
    make_x_connection(db, user, platform_user_id="1", platform_username="keyowner")
    _, key = api_keys.create_key(db, user, name="drafts only", scopes=[])

    response = await _get(fastapi_app, "/api/v1/archive/posts", key, refresh="false")

    assert response.status_code == 403
    problem = response.json()
    assert (problem["code"], problem["required_scope"]) == ("scope_required", SCOPE_DATA)
    assert problem["type"].endswith("#scope_required")
    assert problem["acting_as"]["postory"] == user.email


@pytest.mark.db
async def test_a_spent_bucket_is_429_with_retry_after(fastapi_app, db, fake_redis, monkeypatch):
    user = make_user(db)
    _, key = api_keys.create_key(db, user, name="busy", scopes=[])

    def _spent(*_a, **_kw):
        raise RateLimited("Slow down.", reset_at="2999-01-01T00:00:00+00:00")

    monkeypatch.setattr(ratelimit, "take", _spent)
    response = await _get(fastapi_app, "/api/v1/accounts", key)

    assert response.status_code == 429
    assert response.json()["code"] == "rate_limited"
    assert int(response.headers["Retry-After"]) > 0


@pytest.mark.db
async def test_a_bad_parameter_is_a_422_problem(fastapi_app, db, fake_redis):
    user = make_user(db)
    _, key = api_keys.create_key(db, user, name="typo", scopes=[])

    response = await _get(fastapi_app, "/api/v1/drafts", key, status="bogus")

    assert response.status_code == 422
    problem = response.json()
    assert problem["code"] == "validation_failed"
    assert problem["issues"][0]["field"] == "status"


@pytest.mark.db
async def test_the_session_app_route_still_refuses_a_key(fastapi_app, db, fake_redis):
    user = make_user(db)
    _, key = api_keys.create_key(db, user, name="wrong door", scopes=[])

    response = await _get(fastapi_app, "/api/v1/scheduled-posts/", key)

    assert response.status_code == 401
    assert response.headers["content-type"] == "application/json"


@pytest.mark.db
async def test_a_request_refused_before_its_operation_is_a_logged_call(fastapi_app, db, fake_redis):
    """A bad parameter and a path that does not exist: where a script gets stuck or
    asks for what Postory lacks (``middleware/api_refusal_log``)."""
    user = make_user(db)
    _, key = api_keys.create_key(db, user, name="script", scopes=[])

    bad = await _get(fastapi_app, "/api/v1/drafts", key, limit="many")
    gone = await _get(fastapi_app, "/api/v1/analytics/followers", key)
    await _get(fastapi_app, "/api/v1/analytics/followers")  # no key: nobody's call

    assert (bad.status_code, gone.status_code) == (422, 404)
    audits = db.query(McpAuditEvent).filter(
        McpAuditEvent.user_id == user.id, McpAuditEvent.transport == "rest"
    ).order_by(McpAuditEvent.id).all()
    assert [(a.tool, a.status, a.error_code, a.transport) for a in audits] == [
        ("list_drafts", "refused", "validation_failed", "rest"),
        ("unknown_route", "refused", "not_found", "rest"),
    ]
    logs = db.query(McpCallLog).filter(McpCallLog.user_id == user.id).order_by(McpCallLog.id).all()
    assert [log.status for log in logs] == ["rejected", "rejected"]
    assert logs[0].args["query"] == {"limit": "many"}
    assert logs[1].args["path"] == "/api/v1/analytics/followers"


@pytest.mark.db
async def test_an_operations_refusal_is_logged_once(fastapi_app, db, fake_redis):
    user = make_user(db)
    _, key = api_keys.create_key(db, user, name="script", scopes=[])

    response = await _get(fastapi_app, "/api/v1/drafts/00000000-0000-0000-0000-000000000000", key)

    assert response.status_code == 404
    (log,) = db.query(McpCallLog).filter(McpCallLog.user_id == user.id).all()
    assert db.query(McpAuditEvent).filter(
        McpAuditEvent.user_id == user.id, McpAuditEvent.transport == "rest"
    ).count() == 1
    assert log.error_code and log.error_code in log.response_text


def test_the_call_log_drops_a_presigned_links_query():
    from app.mcp import call_log

    answer = {"upload": {"method": "PUT", "url": "https://r2.example/key.png?X-Amz-Signature=abc"}}
    text, _ = call_log.response_payload(answer)
    assert "X-Amz-Signature" not in text and "https://r2.example/key.png" in text
