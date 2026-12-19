"""AT-Protocol OAuth metadata validation + DPoP-nonce detection + SSRF gates
(``app.services.bluesky.oauth``).

``is_valid_authserver_meta`` is the security boundary between an attacker-supplied
authorization-server document and our token exchange: every field it checks is a way
a hostile server could downgrade the flow (drop PKCE, drop PAR, borrow another
issuer's identity). The checks are deliberately ``if ...: raise`` — never ``assert`` —
so ``python -O`` cannot strip them. The SSRF helpers must refuse an unsafe URL
*before* any socket is opened.
"""

from __future__ import annotations

import ast
import inspect
import textwrap

import httpx
import pytest

from app.services.bluesky import oauth
from tests.factories.bluesky_oauth import (
    es256_jwk,
    patch_public_dns,
    valid_authserver_meta,
)

FETCH_URL = "https://bsky.social"


# ── is_valid_authserver_meta: happy + issuer identity ──────────────────────────


def test_valid_metadata_returns_true():
    assert oauth.is_valid_authserver_meta(valid_authserver_meta(), FETCH_URL) is True


def test_issuer_hostname_must_match_fetch_url():
    meta = valid_authserver_meta(issuer="https://evil.example")
    with pytest.raises(ValueError, match="issuer"):
        oauth.is_valid_authserver_meta(meta, FETCH_URL)


def test_issuer_must_be_https():
    meta = valid_authserver_meta(issuer="http://bsky.social")
    with pytest.raises(ValueError, match="https"):
        oauth.is_valid_authserver_meta(meta, FETCH_URL)


@pytest.mark.parametrize(
    "issuer",
    [
        "https://bsky.social:8443",  # port
        "https://bsky.social/oauth",  # path
        "https://bsky.social/;a=b",  # params
        "https://bsky.social#frag",  # fragment
    ],
)
def test_issuer_must_be_bare_origin(issuer: str):
    with pytest.raises(ValueError):
        oauth.is_valid_authserver_meta(valid_authserver_meta(issuer=issuer), FETCH_URL)


# ── is_valid_authserver_meta: capability requirements ──────────────────────────


@pytest.mark.parametrize(
    "field,value",
    [
        ("code_challenge_methods_supported", []),  # no S256 PKCE
        ("token_endpoint_auth_methods_supported", ["none"]),  # no private_key_jwt
        ("token_endpoint_auth_signing_alg_values_supported", []),  # no ES256
        ("scopes_supported", ["transition:generic"]),  # no atproto
    ],
)
def test_missing_required_capability_raises(field: str, value):
    meta = valid_authserver_meta(**{field: value})
    with pytest.raises(ValueError):
        oauth.is_valid_authserver_meta(meta, FETCH_URL)


def test_par_must_be_required():
    meta = valid_authserver_meta(require_pushed_authorization_requests=False)
    with pytest.raises(ValueError, match="pushed"):
        oauth.is_valid_authserver_meta(meta, FETCH_URL)


def test_client_id_metadata_document_must_be_supported():
    meta = valid_authserver_meta(client_id_metadata_document_supported=False)
    with pytest.raises(ValueError, match="client_id"):
        oauth.is_valid_authserver_meta(meta, FETCH_URL)


def test_iss_response_parameter_must_be_supported():
    meta = valid_authserver_meta(authorization_response_iss_parameter_supported=False)
    with pytest.raises(ValueError, match="iss"):
        oauth.is_valid_authserver_meta(meta, FETCH_URL)


def test_validation_uses_no_assert_so_dash_O_cannot_strip_it():
    """The checks must survive ``python -O`` (which drops ``assert``). Structural
    guard: the function body contains zero ``assert`` statements. Pairs with the
    runtime cases above, which prove the ``if ...: raise`` checks actually fire."""
    src = textwrap.dedent(inspect.getsource(oauth.is_valid_authserver_meta))
    tree = ast.parse(src)
    asserts = [n for n in ast.walk(tree) if isinstance(n, ast.Assert)]
    assert asserts == [], "security checks must be `if ...: raise`, never `assert`"


# ── is_use_dpop_nonce_error_response ───────────────────────────────────────────


def test_nonce_error_via_www_authenticate_header():
    resp = httpx.Response(401, headers={"WWW-Authenticate": 'DPoP error="use_dpop_nonce"'})
    assert oauth.is_use_dpop_nonce_error_response(resp) is True


def test_nonce_error_via_json_body():
    resp = httpx.Response(400, json={"error": "use_dpop_nonce"})
    assert oauth.is_use_dpop_nonce_error_response(resp) is True


def test_nonce_error_ignored_on_non_4xx_status():
    # A 500 carrying the same header is a server error, not a nonce challenge.
    resp = httpx.Response(500, headers={"WWW-Authenticate": 'DPoP error="use_dpop_nonce"'})
    assert oauth.is_use_dpop_nonce_error_response(resp) is False


def test_malformed_www_authenticate_falls_through_without_raising():
    # Parser choke on the header must not bubble up; body check then returns False.
    resp = httpx.Response(401, headers={"WWW-Authenticate": "=="}, text="not json")
    assert oauth.is_use_dpop_nonce_error_response(resp) is False


# ── SSRF gates fire before any request ─────────────────────────────────────────


def test_resolve_pds_authserver_rejects_unsafe_url_before_requesting(mock_http):
    with pytest.raises(ValueError, match="SSRF"):
        oauth.resolve_pds_authserver("http://169.254.169.254")
    assert mock_http.calls.call_count == 0


def test_auth_server_post_rejects_unsafe_post_url_before_posting(monkeypatch, mock_http):
    patch_public_dns(monkeypatch)
    with pytest.raises(ValueError, match="SSRF"):
        oauth.auth_server_post(
            authserver_url="https://bsky.social",
            client_id="https://postory.io/client",
            client_secret_jwk=es256_jwk(),
            dpop_private_jwk=es256_jwk(),
            dpop_authserver_nonce="",
            post_url="http://internal.metadata",
            post_data={},
        )
    assert mock_http.calls.call_count == 0

