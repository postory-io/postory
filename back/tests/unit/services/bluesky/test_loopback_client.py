"""Loopback (public) vs confidential client selection (``bluesky.core`` + ``oauth``).

An auth server cannot fetch client metadata from a localhost URL, so an empty or
localhost client id runs as the atproto loopback client: a ``http://localhost?…``
client id, a ``127.0.0.1`` redirect and no ``client_assertion`` (auth method
"none"). An https client id stays the confidential ``private_key_jwt`` client.
https://atproto.com/specs/oauth#localhost-client-development
"""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi import HTTPException

from app.services.bluesky import core, metadata, oauth
from tests.factories.bluesky_oauth import es256_jwk, es256_jwk_json, patch_public_dns

PROD_CLIENT_ID = "https://postory.io/api/oauth/bluesky/client-metadata.json"
PROD_REDIRECT = "https://postory.io/accounts/bluesky/callback"
DEV_CLIENT_ID = "http://localhost:5551/api/oauth/bluesky/client-metadata.json"
TOKEN_URL = "https://bsky.social/oauth/token"


def _configure(monkeypatch, client_id, redirect=PROD_REDIRECT, frontend="https://postory.io"):
    monkeypatch.setattr(core.settings, "bluesky_client_id", client_id)
    monkeypatch.setattr(core.settings, "bluesky_redirect_uri", redirect)
    monkeypatch.setattr(core.settings, "frontend_url", frontend)
    monkeypatch.setattr(core.settings, "bluesky_client_secret_jwk", es256_jwk_json())


@pytest.mark.parametrize(
    "client_id, loopback",
    [
        (None, True),
        ("", True),
        (DEV_CLIENT_ID, True),
        ("http://127.0.0.1:5551/api/oauth/bluesky/client-metadata.json", True),
        (PROD_CLIENT_ID, False),
    ],
)
def test_is_loopback_client(monkeypatch, client_id, loopback):
    _configure(monkeypatch, client_id)
    assert core.is_loopback_client() is loopback


def test_confidential_client_keeps_configured_id_redirect_and_key(monkeypatch):
    _configure(monkeypatch, PROD_CLIENT_ID)
    assert core._client_id_and_redirect() == (PROD_CLIENT_ID, PROD_REDIRECT)
    assert core._client_secret_jwk() is not None


def test_loopback_client_id_and_127_redirect(monkeypatch):
    _configure(monkeypatch, DEV_CLIENT_ID, redirect="http://localhost:5550/accounts/bluesky/callback")
    client_id, redirect = core._client_id_and_redirect()

    assert redirect == "http://127.0.0.1:5550/accounts/bluesky/callback"
    parsed = urlparse(client_id)
    assert (parsed.scheme, parsed.netloc, parsed.path) == ("http", "localhost", "")
    query = parse_qs(parsed.query)
    assert query == {"redirect_uri": [redirect], "scope": [core.OAUTH_SCOPE]}
    assert core._client_secret_jwk() is None


def test_loopback_with_prod_redirect_uses_the_front_origin_port(monkeypatch):
    _configure(monkeypatch, None, frontend="http://localhost:5550")
    _, redirect = core._client_id_and_redirect()
    assert redirect == "http://127.0.0.1:5550/accounts/bluesky/callback"


def test_loopback_serves_no_metadata_or_jwks(monkeypatch):
    _configure(monkeypatch, DEV_CLIENT_ID)
    for document in (metadata.client_metadata_document, metadata.jwks_document):
        with pytest.raises(HTTPException) as exc:
            document()
        assert exc.value.status_code == 404


def _posted_form(monkeypatch, mock_http, client_secret_jwk) -> dict:
    patch_public_dns(monkeypatch)
    route = mock_http.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={}))
    oauth.auth_server_post(
        authserver_url="https://bsky.social",
        client_id="the-client-id",
        client_secret_jwk=client_secret_jwk,
        dpop_private_jwk=es256_jwk(),
        dpop_authserver_nonce="",
        post_url=TOKEN_URL,
        post_data={"grant_type": "refresh_token"},
    )
    return {k: v[0] for k, v in parse_qs(route.calls.last.request.content.decode()).items()}


def test_public_client_post_sends_client_id_and_no_assertion(monkeypatch, mock_http):
    form = _posted_form(monkeypatch, mock_http, None)
    assert form == {"grant_type": "refresh_token", "client_id": "the-client-id"}


def test_confidential_client_post_sends_private_key_jwt(monkeypatch, mock_http):
    form = _posted_form(monkeypatch, mock_http, es256_jwk())
    assert form["client_id"] == "the-client-id"
    assert form["client_assertion_type"] == (
        "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
    )
    assert form["client_assertion"].count(".") == 2
