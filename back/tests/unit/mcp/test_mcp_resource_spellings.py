"""`/mcp` and `/mcp/` are one protected resource, neither redirected.

Prod 2026-09-13: the bare spelling 307'd to the slash one and advertised the
slash resource, so Claude Code (registered with the bare URL, as the product
page says) refused OAuth. The same day the server moved from `/api/mcp` to
`/mcp` — a clean cut: the old spelling binds nothing. See
app/mcp/resource_paths.py.
"""

import httpx
import pytest
from fastapi import FastAPI
from starlette.applications import Starlette

from app.config import settings
from app.mcp.auth import verify_postory_token
from app.mcp.oauth_policy import mcp_issuer, mcp_resource, valid_resource
from app.mcp.oauth_provider import PostoryOAuthProvider
from app.mcp.resource_paths import install_mcp_routes
from app.mcp.server import auth_provider, build_mcp_http_app
from app.mcp.server_card import WEBSITE_PATH
from tests.factories import make_user
from tests.unit.mcp.test_mcp_auth import _make_grant, _mcp_token

WELL_KNOWN = "/.well-known/oauth-protected-resource"
AS_WELL_KNOWN = "/.well-known/oauth-authorization-server"
HTML = {"accept": "text/html,application/xhtml+xml,*/*;q=0.8"}


def _host():
    # Same wiring as app/main.py, without paying `import app.main`.
    app = FastAPI()
    install_mcp_routes(app, build_mcp_http_app(), auth_provider)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test")


def _old(path: str = "") -> str:
    """The retired public spelling, on our own origin."""
    return f"{settings.mcp_public_origin}/api/mcp{path}"


def test_issuer_is_the_new_path():
    assert mcp_issuer() == f"{settings.mcp_public_origin}/mcp"
    assert mcp_resource() == f"{settings.mcp_public_origin}/mcp/"


@pytest.mark.parametrize("path", ["/mcp", "/mcp/"])
async def test_both_spellings_challenge_directly_with_their_own_metadata(path):
    async with _host() as client:
        response = await client.post(path, json={})
        assert response.status_code == 401  # never a 307
        challenge = response.headers["www-authenticate"]
        origin = mcp_issuer().removesuffix("/mcp")
        assert f'resource_metadata="{origin}{WELL_KNOWN}{path}"' in challenge

        document = await client.get(f"{WELL_KNOWN}{path}")
        assert document.status_code == 200
        expected = mcp_resource() if path.endswith("/") else mcp_issuer()
        assert document.json()["resource"] == expected


async def test_documents_differ_only_in_resource_and_root_serves_bare():
    async with _host() as client:
        bare = (await client.get(f"{WELL_KNOWN}/mcp")).json()
        slash = (await client.get(f"{WELL_KNOWN}/mcp/")).json()
        root = await client.get(WELL_KNOWN)
        issuer = await client.get(f"{AS_WELL_KNOWN}/mcp")
        old = await client.get(f"{WELL_KNOWN}/api/mcp")
    assert {**bare, "resource": None} == {**slash, "resource": None}
    assert root.status_code == 200 and root.json() == bare
    assert issuer.status_code == 200
    assert issuer.json()["issuer"] == mcp_issuer()
    assert issuer.json()["token_endpoint"] == f"{mcp_issuer()}/token"
    assert old.status_code == 404


@pytest.mark.parametrize("path,page", [
    # The endpoint opens the public setup page, the rest Settings.
    ("/mcp", WEBSITE_PATH), ("/mcp/", WEBSITE_PATH),
    ("/mcp/connect?txn=a%2Bb&x=1", "/ai-apps/connect?txn=a%2Bb&x=1"),
    ("/mcp/approve?proposal=p1", "/ai-apps/approve?proposal=p1"),
])
async def test_browser_page_load_goes_to_the_frontend_page(path, page):
    async with _host() as client:
        response = await client.get(path, headers=HTML)
    assert response.status_code == 302
    assert response.headers["location"] == f"{settings.frontend_url.rstrip('/')}{page}"


@pytest.mark.parametrize("method,headers,status", [
    # Stateless JSON transport: the SDK serves no GET stream, so 405 as before.
    ("GET", {"accept": "text/event-stream"}, 405), ("POST", HTML, 401), ("DELETE", HTML, 401),
])
async def test_mcp_protocol_requests_are_never_redirected(method, headers, status):
    async with _host() as client:
        for path in ("/mcp", "/mcp/"):
            response = await client.request(method, path, headers=headers)
            assert response.status_code == status, (method, path)
        # The OAuth authorize page IS a browser GET — it must stay the SDK's.
        authorize = await client.get("/mcp/authorize", headers=HTML)
        assert authorize.status_code != 302 or not any(
            page in authorize.headers["location"] for page in ("/ai-apps", WEBSITE_PATH))


def test_resource_parameter_accepts_both_spellings_only():
    assert valid_resource(mcp_issuer()) and valid_resource(mcp_resource())
    assert valid_resource(None)
    for foreign in ("https://elsewhere.example/mcp", mcp_resource() + "x", [mcp_issuer()],
                    _old(), _old("/")):
        assert not valid_resource(foreign)


@pytest.mark.parametrize("resource,refused", [
    (lambda: mcp_issuer(), False), (lambda: mcp_resource(), False),
    (lambda: "https://elsewhere.example/mcp", True), (lambda: _old("/"), True),
])
async def test_token_endpoint_resource_guard(resource, refused):
    app = Starlette(routes=PostoryOAuthProvider().get_routes(mcp_path="/"))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        response = await client.post("/token", data={"grant_type": "authorization_code", "resource": resource()})
    assert (response.json().get("error") == "invalid_target") is refused


@pytest.mark.db
@pytest.mark.parametrize("aud,iss,accepted", [
    (lambda: mcp_resource(), lambda: mcp_issuer(), True),
    (lambda: mcp_issuer(), lambda: mcp_issuer(), True),
    (lambda: "https://elsewhere.example/mcp", lambda: mcp_issuer(), False),
    (lambda: [mcp_resource(), mcp_issuer()], lambda: mcp_issuer(), False),
    # Clean cut: a token minted before the move is refused, not migrated.
    (lambda: _old("/"), lambda: _old(), False),
    (lambda: mcp_resource(), lambda: _old(), False),
])
async def test_access_token_binding_accepts_both_new_spellings_only(db, aud, iss, accepted):
    user = make_user(db)
    grant = _make_grant(db, user)
    token = _mcp_token(user, grant, extra={"aud": aud(), "iss": iss()})
    assert (await verify_postory_token(token) is not None) is accepted


@pytest.mark.parametrize("path", ["/mcp/claude", "/mcp/claude/"])
async def test_the_directory_address_challenges_with_its_own_resource(path):
    """Claude's directory listing at /mcp/claude compares the
    advertised resource with the URL it was given, strictly."""
    from app.mcp.oauth_policy import directory_resources

    async with _host() as client:
        response = await client.post(path, json={})
        assert response.status_code == 401
        origin = mcp_issuer().removesuffix("/mcp")
        assert f'resource_metadata="{origin}{WELL_KNOWN}{path}"' in response.headers["www-authenticate"]
        document = (await client.get(f"{WELL_KNOWN}{path}")).json()
        page = await client.get(path, headers=HTML)
    assert document["resource"] == f"{origin}{path}" and document["resource"] in directory_resources()
    assert [a.rstrip("/") for a in document["authorization_servers"]] == [mcp_issuer()]
    assert valid_resource(document["resource"])
    assert page.status_code == 302 and page.headers["location"].endswith(WEBSITE_PATH)
