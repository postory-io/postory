"""A bare OPTIONS on the MCP surface must not 500.

The MCP SDK mounts its Dynamic Client Registration routes for ``["POST",
"OPTIONS"]`` but their handlers unconditionally ``await request.json()``. A
*browser* preflight never reaches them — it carries both ``Origin`` and
``Access-Control-Request-Method``, so one of the two CORSMiddlewares
short-circuits it. Anything else sending OPTIONS (a scanner, curl, an HTTP
client probing the endpoint) fell through to the handler and blew up on the
empty body with ``JSONDecodeError`` — a 500 on the public OAuth surface,
reachable without credentials.

``McpWildcardCORSMiddleware`` now answers those itself. These tests pin both
halves: the bare OPTIONS is handled, and a real preflight still gets its CORS
headers from the middleware below.
"""

import pytest

# /register is the route that actually 500'd in production; the other two share
# the same handler shape and the same mount (/mcp since 2026-09-13).
DCR_PATHS = ["/mcp/register"]


@pytest.mark.parametrize("path", DCR_PATHS)
def test_bare_options_is_answered_not_500(client, path):
    """No Origin at all — the scanner/curl case from Analytics."""
    resp = client.options(path)
    assert resp.status_code == 204, resp.text
    assert "OPTIONS" in resp.headers.get("allow", "")


@pytest.mark.parametrize("path", DCR_PATHS)
def test_options_with_origin_but_no_request_method_is_answered(client, path):
    """An Origin without Access-Control-Request-Method is not a preflight.

    Starlette's CORSMiddleware only short-circuits when BOTH are present, so
    this shape used to reach the handler too.
    """
    resp = client.options(path, headers={"Origin": "https://evil.example"})
    assert resp.status_code == 204, resp.text


@pytest.mark.parametrize("path", DCR_PATHS)
def test_real_browser_preflight_still_gets_cors_headers(client, path):
    """The guard must not swallow a genuine preflight — MCP clients need these."""
    resp = client.options(
        path,
        headers={
            "Origin": "https://inspector.example",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.headers.get("access-control-allow-origin") == "*"
    assert "POST" in resp.headers.get("access-control-allow-methods", "")


@pytest.mark.parametrize("body", [b"", b"not json"])
def test_post_register_with_malformed_body_is_400_not_500(client, body):
    """The other half of the same hole, and the one the middleware can't catch.

    The SDK's handler reaches ``await request.json()`` on any POST, so a body
    that isn't JSON raised straight out of it. Exercises the handler, not the
    middleware — a malformed POST is a client error, never a server one.
    """
    resp = client.post("/mcp/register", content=body)
    assert resp.status_code == 400, resp.text
    # Our JSONDecodeError guard answers `invalid_request`; the SDK's /register now
    # catches the bad body itself and answers RFC 7591's `invalid_client_metadata`.
    # Either is the contract: a 4xx OAuth error body, never a 500.
    assert resp.json()["error"] in {"invalid_request", "invalid_client_metadata"}


# --------------------------------------------------------------------------- #
# The move off /api/mcp (clean cut). Against the real
# app.main wiring — the ordering between the internal routers, the /mcp mount
# and everything else is only real there.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("path", [
    "/api/mcp", "/api/mcp/", "/api/mcp/register", "/api/mcp/token",
    "/.well-known/oauth-protected-resource/api/mcp",
    "/.well-known/oauth-authorization-server/api/mcp",
])
def test_old_public_mcp_surface_no_longer_answers(client, path):
    method = client.get if path.startswith("/.well-known") else client.post
    resp = method(path, follow_redirects=False)
    assert resp.status_code in (404, 405), (path, resp.status_code, resp.text)
    assert "www-authenticate" not in resp.headers


def test_bare_options_on_the_old_mcp_path_is_not_answered_by_the_mcp_guard(client):
    """The CORS guard's 204 covers the MCP surface only, not the dead path."""
    assert client.options("/api/mcp/register").status_code != 204


@pytest.mark.parametrize("path", ["/mcp", "/mcp/"])
def test_new_mcp_endpoint_challenges_without_redirect(client, path):
    resp = client.post(path, json={}, follow_redirects=False)
    assert resp.status_code == 401
    assert f"/.well-known/oauth-protected-resource{path}\"" in resp.headers["www-authenticate"]


def test_internal_mcp_rest_routers_still_match(raw_client):
    """Reached as APIRoutes: 401 from get_current_user, not a 404."""
    assert raw_client.get("/api/mcp/grants").status_code == 401
    assert raw_client.get("/api/mcp/oauth/txn/nope").status_code == 401
