"""DPoP request loop + JWT proofs + refresh (``app.services.bluesky.oauth``).

Split from ``test_oauth.py`` to keep each file focused. DPoP binds every
token to a key and a server-issued nonce; the request loop must fetch that nonce on
the first challenge, retry exactly once, and never spin forever. The proofs must
carry the precise claims the PDS validates (``ath`` = hash of the access token,
short expiries), and no code path may ever log the refresh token.
"""

from __future__ import annotations

import json
import logging

import httpx
import pytest
from authlib.jose import jwt
from authlib.oauth2.rfc7636 import create_s256_code_challenge

from app.services.bluesky import oauth
from tests.factories.bluesky_oauth import (
    es256_jwk,
    es256_jwk_json,
    patch_public_dns,
    valid_authserver_meta,
)
from tests.support.time import freeze

PDS = "https://pds.example.com"


def _user(**over) -> dict:
    user = {
        "dpop_private_jwk": es256_jwk_json(),
        "access_token": "access-tok",
        "dpop_pds_nonce": "",
    }
    user.update(over)
    return user


def _nonce_challenge(nonce: str) -> httpx.Response:
    return httpx.Response(
        401,
        headers={"WWW-Authenticate": 'DPoP error="use_dpop_nonce"', "DPoP-Nonce": nonce},
    )


# ── pds_authed_req: nonce handshake ────────────────────────────────────────────


def test_pds_authed_req_fetches_nonce_then_succeeds(monkeypatch, mock_http):
    patch_public_dns(monkeypatch)
    route = mock_http.get(f"{PDS}/xrpc/get").mock(
        side_effect=[_nonce_challenge("server-nonce"), httpx.Response(200, json={"ok": True})]
    )
    user = _user()

    resp, nonce = oauth.pds_authed_req("GET", f"{PDS}/xrpc/get", user)

    assert route.call_count == 2  # first 401 nonce challenge, then the real call
    assert resp.status_code == 200
    assert nonce == "server-nonce"
    assert user["dpop_pds_nonce"] == "server-nonce"


def test_pds_authed_req_retries_at_most_once_on_repeated_nonce_error(
    monkeypatch, mock_http
):
    """A server that keeps demanding a new nonce must not loop forever — the retry is
    bounded to two attempts, then the last response is returned as-is."""
    patch_public_dns(monkeypatch)
    route = mock_http.get(f"{PDS}/xrpc/get").mock(
        side_effect=[_nonce_challenge("n1"), _nonce_challenge("n2")]
    )
    user = _user()

    resp, nonce = oauth.pds_authed_req("GET", f"{PDS}/xrpc/get", user)

    assert route.call_count == 2
    assert resp.status_code == 401  # last response, not an exception, not a hang
    assert user["dpop_pds_nonce"] == "n2"


def test_pds_authed_req_rotates_nonce_from_successful_response(monkeypatch, mock_http):
    patch_public_dns(monkeypatch)
    route = mock_http.get(f"{PDS}/xrpc/get").mock(
        return_value=httpx.Response(200, json={}, headers={"DPoP-Nonce": "fresh-nonce"})
    )
    user = _user(dpop_pds_nonce="old")

    _resp, nonce = oauth.pds_authed_req("GET", f"{PDS}/xrpc/get", user)

    assert route.call_count == 1
    assert nonce == "fresh-nonce"
    assert user["dpop_pds_nonce"] == "fresh-nonce"


def test_pds_authed_req_posts_raw_bytes_with_content_type(monkeypatch, mock_http):
    patch_public_dns(monkeypatch)
    route = mock_http.post(f"{PDS}/xrpc/uploadBlob").mock(
        return_value=httpx.Response(200, json={"blob": {}})
    )
    payload = b"\x00\x01\x02binary"

    oauth.pds_authed_req(
        "POST",
        f"{PDS}/xrpc/uploadBlob",
        _user(),
        raw_body=payload,
        content_type="video/mp4",
    )

    req = route.calls.last.request
    assert req.method == "POST"
    assert req.headers["content-type"] == "video/mp4"
    assert req.content == payload  # raw bytes, not a JSON envelope


# ── JWT proofs ─────────────────────────────────────────────────────────────────


def test_client_assertion_jwt_claims():
    jwk = es256_jwk()
    with freeze():
        token_a = oauth.client_assertion_jwt("client-id", "https://as.example", jwk)
        token_b = oauth.client_assertion_jwt("client-id", "https://as.example", jwk)
    claims = jwt.decode(token_a, jwk)

    assert claims["iss"] == claims["sub"] == "client-id"
    assert claims["aud"] == "https://as.example"
    assert claims["exp"] - claims["iat"] == 60
    # jti is a nonce — two assertions never share one.
    assert claims["jti"] != jwt.decode(token_b, jwk)["jti"]


def test_pds_dpop_jwt_binds_access_token_and_request():
    jwk = es256_jwk()
    with freeze():
        token = oauth.pds_dpop_jwt(
            "POST", "https://pds.example/xrpc/x", "the-access-token", "", jwk
        )
    claims = jwt.decode(token, jwk)

    assert claims.header["typ"] == "dpop+jwt"
    assert claims["ath"] == create_s256_code_challenge("the-access-token")
    assert claims["htm"] == "POST"
    assert claims["htu"] == "https://pds.example/xrpc/x"
    assert claims["exp"] - claims["iat"] == 10


def test_authserver_dpop_jwt_omits_nonce_claim_when_blank():
    jwk = es256_jwk()
    without = jwt.decode(oauth.authserver_dpop_jwt("POST", "https://as", "", jwk), jwk)
    with_nonce = jwt.decode(oauth.authserver_dpop_jwt("POST", "https://as", "abc", jwk), jwk)

    assert "nonce" not in without
    assert with_nonce["nonce"] == "abc"


# ── refresh_token_request ──────────────────────────────────────────────────────


def test_refresh_token_request_raises_and_never_logs_the_refresh_token(
    monkeypatch, mock_http, caplog
):
    """A non-2xx refresh must raise (caller reports it) after logging the status and
    body for context — but the refresh token itself must never reach a log record."""
    patch_public_dns(monkeypatch)
    secret_refresh = "SECRET-REFRESH-TOKEN-do-not-log"
    mock_http.get(
        "https://bsky.social/.well-known/oauth-authorization-server"
    ).mock(return_value=httpx.Response(200, json=valid_authserver_meta()))
    mock_http.post("https://bsky.social/oauth/token").mock(
        return_value=httpx.Response(400, text="invalid_grant")
    )
    user = {
        "authserver_iss": "https://bsky.social",
        "refresh_token": secret_refresh,
        "dpop_private_jwk": es256_jwk_json(),
        "dpop_authserver_nonce": "",
    }

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(httpx.HTTPStatusError):
            oauth.refresh_token_request(user, "https://postory.io/client", es256_jwk())

    assert secret_refresh not in caplog.text
    # The status/body context we DO log is present.
    assert any("400" in r.getMessage() for r in caplog.records)

