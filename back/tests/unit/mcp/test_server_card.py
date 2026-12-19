"""serverInfo and the public Server Card say who the server is, from one source
(Manufact's MCP quality check)."""

import re

import httpx
import pytest
from fastapi import FastAPI

from app.config import settings
from app.mcp.oauth_policy import mcp_issuer
from app.mcp.resource_paths import install_mcp_routes
from app.mcp.server import auth_provider, build_mcp_http_app, mcp
from app.mcp.server_card import (
    WEBSITE_PATH,
    CARD_PATHS,
    SERVER_DESCRIPTION,
    SERVER_NAME,
    SERVER_TITLE,
    server_card,
    website_url,
)
from app.mcp.version import server_version
from tests.factories import make_user
from tests.unit.mcp.test_mcp_auth import _make_grant, _mcp_token

SITE = settings.frontend_url.rstrip("/")


def _host():
    # Same wiring as app/main.py (test_mcp_resource_spellings does the same).
    app = FastAPI()
    install_mcp_routes(app, build_mcp_http_app(), auth_provider)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test")


def _expected_server_info() -> dict:
    return {
        "name": SERVER_NAME,
        "title": SERVER_TITLE,
        "description": SERVER_DESCRIPTION,
        "version": server_version(),
        "websiteUrl": website_url(),
        "icons": [
            {"src": f"{SITE}/icon0.svg", "mimeType": "image/svg+xml", "sizes": ["any"]},
            {"src": f"{SITE}/web-app-manifest-512x512.png", "mimeType": "image/png", "sizes": ["512x512"]},
        ],
    }


def test_identity_copy_fits_the_card_schema_and_positioning():
    assert SERVER_NAME == "Postory"  # stable: clients key on it
    assert 1 <= len(SERVER_TITLE) <= 100
    assert 1 <= len(SERVER_DESCRIPTION) <= 100  # Server Card v1 maxLength
    assert website_url() == f"{SITE}{WEBSITE_PATH}"
    lowered = SERVER_DESCRIPTION.lower()
    # Claude's connector reads it too.
    for banned in ("voice", "style", "shadowban", "account health", "image", "video"):
        assert banned not in lowered


def test_low_level_server_carries_the_identity():
    info = mcp._mcp_server.server_info.model_dump(by_alias=True, mode="json", exclude_none=True)
    assert info == _expected_server_info()


def test_card_matches_server_info_and_the_v1_schema_rules():
    card = server_card()
    info = _expected_server_info()
    assert card["$schema"] == "https://static.modelcontextprotocol.io/schemas/v1/server-card.schema.json"
    assert re.fullmatch(r"[a-zA-Z0-9.-]+/[a-zA-Z0-9._-]+", card["name"])
    # The registry's form: the owner's domain reversed, then the server's name (ours: io.postory/postory).
    host = settings.public_origin().split("://", 1)[1].split("/")[0].split(":")[0]
    assert card["name"] == ".".join(reversed(host.split("."))) + "/postory"
    for card_key, info_key in (("title", "title"), ("description", "description"),
                               ("version", "version"), ("websiteUrl", "websiteUrl"), ("icons", "icons")):
        assert card[card_key] == info[info_key], card_key
    assert card["remotes"] == [{"type": "streamable-http", "url": mcp_issuer()}]
    auth = card["_meta"]["io.postory/auth"]
    assert auth == {
        "type": "oauth2",
        "protectedResourceMetadata": f"{settings.mcp_public_origin}/.well-known/oauth-protected-resource/mcp",
    }
    allowed = {"$schema", "name", "description", "version", "title", "icons", "remotes",
               "repository", "websiteUrl", "_meta"}
    assert set(card) <= allowed


async def test_card_is_public_on_every_path_and_its_auth_document_resolves():
    assert set(CARD_PATHS) == {"/mcp/server-card", "/.well-known/mcp/server-card.json", "/.well-known/mcp.json"}
    async with _host() as client:
        for path in CARD_PATHS:
            # No credentials, a browser-style Accept too: never the MCP 401.
            for accept in ("application/json", "text/html,*/*;q=0.8"):
                response = await client.get(path, headers={"accept": accept})
                assert response.status_code == 200, (path, accept)
                assert response.headers["content-type"].startswith("application/json")
                assert response.json() == server_card()
        metadata = server_card()["_meta"]["io.postory/auth"]["protectedResourceMetadata"]
        document = await client.get(metadata.removeprefix(settings.mcp_public_origin))
        assert document.status_code == 200
        assert document.json()["resource"] == mcp_issuer()


@pytest.mark.db
async def test_initialize_advertises_title_description_website_and_icons(db):
    user = make_user(db)
    token = _mcp_token(user, _make_grant(db, user))
    app = build_mcp_http_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
            response = await client.post("/", headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json, text/event-stream",
            }, json={
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                           "clientInfo": {"name": "Postory card test", "version": "0.0.0"}},
            })
    assert response.status_code == 200, response.text
    assert response.json()["result"]["serverInfo"] == _expected_server_info()
