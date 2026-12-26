"""CORS on the public /api/v1 routes vs the web app's routes under the same prefix.

The public routes (marked ``x-postory-operation``, plus /api/v1/openapi.json)
take a ``pst_`` key as a bearer token, never a cookie: any origin may call them,
and no answer carries ``Access-Control-Allow-Credentials`` — from the app's own
origin too. The web app's /api/v1/calendar routes keep the credentialed,
allowlisted policy exactly. Against the real ``app.main`` wiring: the middleware
order is only real there.
"""

import itertools

from app.config import settings

# The stack's own front origin (prod: https://postory.io; a dev or worktree
# stack sets ALLOWED_ORIGINS to its front).
APP_ORIGIN = settings.allowed_origins[0]
FOREIGN_ORIGIN = "https://tool.example"

PUBLIC_PATHS = [
    "/api/v1/me",
    "/api/v1/drafts/123",  # a path parameter: matched by the route's pattern
    "/api/v1/platforms/x/rules",
    "/api/v1/openapi.json",
]
APP_PATH = "/api/v1/calendar/history/publications"


def _preflight(client, path, origin):
    return client.options(
        path,
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )


def test_public_preflight_is_wildcard_without_credentials(client):
    for path, origin in itertools.product(PUBLIC_PATHS, (APP_ORIGIN, FOREIGN_ORIGIN)):
        resp = _preflight(client, path, origin)
        assert resp.status_code == 200, (path, origin, resp.text)
        assert resp.headers.get("access-control-allow-origin") == "*", (path, origin)
        assert "access-control-allow-credentials" not in resp.headers, (path, origin)
        assert "authorization" in resp.headers.get("access-control-allow-headers", "").lower()
        assert "GET" in resp.headers.get("access-control-allow-methods", "")


def test_public_request_is_wildcard_without_credentials(client):
    for path, origin in itertools.product(PUBLIC_PATHS, (APP_ORIGIN, FOREIGN_ORIGIN)):
        resp = client.get(path, headers={"Origin": origin})
        # No key: the key routes answer their 401 problem; openapi.json answers 200.
        assert resp.status_code in (200, 401), (path, origin, resp.text)
        assert resp.headers.get("access-control-allow-origin") == "*", (path, origin)
        assert "access-control-allow-credentials" not in resp.headers, (path, origin)
        assert "retry-after" in resp.headers.get("access-control-expose-headers", "").lower()


def test_app_route_keeps_credentialed_cors_for_the_app_origin(client):
    pre = _preflight(client, APP_PATH, APP_ORIGIN)
    assert pre.status_code == 200, pre.text
    assert pre.headers.get("access-control-allow-origin") == APP_ORIGIN
    assert pre.headers.get("access-control-allow-credentials") == "true"

    resp = client.get(APP_PATH, headers={"Origin": APP_ORIGIN})
    assert resp.headers.get("access-control-allow-origin") == APP_ORIGIN
    assert resp.headers.get("access-control-allow-credentials") == "true"


def test_app_route_refuses_a_foreign_origin(client):
    pre = _preflight(client, APP_PATH, FOREIGN_ORIGIN)
    assert pre.status_code == 400
    assert "access-control-allow-origin" not in pre.headers

    resp = client.get(APP_PATH, headers={"Origin": FOREIGN_ORIGIN})
    assert "access-control-allow-origin" not in resp.headers
