"""The X OAuth 2.0 (PKCE) connect flow.

`get_x_auth_url` / `exchange_x_token` mint and single-use consume a PKCE
`(verifier, challenge)` pair and POST the confidential-client grant to X. The
whole flow had ZERO test coverage (see §05 line 7), yet every mistake in it is
silent and terminal for the primary platform:

* a dropped `offline.access` scope -> no refresh token -> every connection dies
  in ~2h; a dropped `media.write` -> every image post 403s;
* a wrong `redirect_uri`, a switch away from S256, or a Basic->body client-auth
  change -> X rejects the exchange and connect is broken for everyone;
* a verifier that is not `getdel`-consumed -> an authorization code becomes
  replayable.

These pin the request shape so any such change fails here before it ships (§05
3.1). Pure unit tests: no DB, httpx mocked at the transport (respx), Redis faked.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import HTTPException

from app.services import x_connector as xc
from app.services.x_connector import (
    X_OAUTH2_AUTHORIZE_URL,
    X_OAUTH2_SCOPES,
    _fetch_x_profile_me,
    _pkce_pair,
    _x_basic_auth_header,
    exchange_x_token,
    get_x_auth_url,
)
from tests.support.fakes.http import mock_x_api  # builder, not the fixture
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

_PKCE_KEY = "x:oauth:pkce:"
USER = "11111111-1111-1111-1111-111111111111"
OTHER_USER = "22222222-2222-2222-2222-222222222222"


def _stash(fake_redis, state: str, verifier: str, user_id: str | None = USER) -> None:
    """Write the state payload the way `get_x_auth_url` does."""
    body = {"verifier": verifier}
    if user_id is not None:
        body["user_id"] = user_id
    fake_redis.set(f"{_PKCE_KEY}{state}", json.dumps(body), ex=600)


def _s256(verifier: str) -> str:
    """Recompute the PKCE S256 challenge the way the RFC (and X) require."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _query(url: str) -> dict[str, list[str]]:
    return parse_qs(urlparse(url).query)


# --------------------------------------------------------------------------- #
# _pkce_pair
# --------------------------------------------------------------------------- #
def test_pkce_pair_verifier_length_and_s256_challenge_without_padding():
    """RFC 7636: verifier is 43-128 unreserved chars; challenge is the base64url
    S of it with the `=` padding stripped. A switch to `plain` or a stray
    `=` would make X reject every exchange."""
    verifier, challenge = _pkce_pair()

    assert 43 <= len(verifier) <= 128
    assert all(c.isalnum() or c in "-_" for c in verifier)
    assert "=" not in challenge
    assert challenge == _s256(verifier)


def test_pkce_pair_is_never_reused():
    """Each authorize must mint a fresh secret; reuse would let one leaked
    verifier complete a different user's exchange."""
    assert _pkce_pair() != _pkce_pair()


# --------------------------------------------------------------------------- #
# _x_basic_auth_header
# --------------------------------------------------------------------------- #
def test_basic_auth_header_is_b64_of_client_id_colon_secret(monkeypatch):
    """The v2 token endpoint is a confidential client: credentials go in an HTTP
    Basic header, NOT the form body. A Basic->body regression would 401 the grant."""
    monkeypatch.setattr(xc.settings, "x_client_id", "cid")
    monkeypatch.setattr(xc.settings, "x_client_secret", "sec")

    header = _x_basic_auth_header()

    assert header == "Basic " + base64.b64encode(b"cid:sec").decode()
    scheme, b64 = header.split(" ", 1)
    assert scheme == "Basic"
    assert base64.b64decode(b64).decode() == "cid:sec"


# --------------------------------------------------------------------------- #
# get_x_auth_url
# --------------------------------------------------------------------------- #
async def test_auth_url_500_and_no_redis_write_when_client_id_missing(
    fake_redis, monkeypatch
):
    """Unconfigured X must fail before any PKCE state is stashed — a half-written
    verifier for a URL we never returned is just Redis litter."""
    monkeypatch.setattr(xc.settings, "x_client_id", None)

    with pytest.raises(HTTPException) as exc:
        await get_x_auth_url(USER)

    assert exc.value.status_code == 500
    assert exc.value.detail == "X connection is not configured."
    assert fake_redis.keys(f"{_PKCE_KEY}*") == []


async def test_auth_url_carries_the_full_pkce_authorize_query(fake_redis, monkeypatch):
    """Every query param X's authorize endpoint requires must be present and
    correct — response_type, client_id, redirect_uri, the pinned scope string,
    S256, and the state that ties this URL to its stored verifier."""
    monkeypatch.setattr(xc.settings, "x_client_id", "test-client-id")

    result = await get_x_auth_url(USER)

    assert result["auth_url"].startswith(X_OAUTH2_AUTHORIZE_URL)
    q = _query(result["auth_url"])
    assert q["response_type"] == ["code"]
    assert q["client_id"] == ["test-client-id"]
    assert q["redirect_uri"] == [xc.settings.x_redirect_uri]
    assert q["scope"] == [X_OAUTH2_SCOPES]
    assert q["code_challenge_method"] == ["S256"]
    assert q["state"] == [result["state"]]
    assert q["code_challenge"][0]  # non-empty


async def test_auth_url_stashes_verifier_in_redis_with_ttl_and_nx(fake_redis, monkeypatch):
    """The verifier is stored under the state key with a 10-min TTL and `nx=True`
    (so a colliding state can never silently overwrite a live one), and the
    challenge in the URL is the S256 of exactly that stored verifier."""
    monkeypatch.setattr(xc.settings, "x_client_id", "test-client-id")

    recorded: list[dict] = []
    orig_set = fake_redis.set

    def _recording_set(key, value, *args, **kwargs):
        recorded.append({"key": key, "value": value, "kwargs": kwargs})
        return orig_set(key, value, *args, **kwargs)

    monkeypatch.setattr(fake_redis, "set", _recording_set)

    result = await get_x_auth_url(USER)
    state = result["state"]

    assert len(recorded) == 1
    call = recorded[0]
    assert call["key"] == f"{_PKCE_KEY}{state}"
    assert call["kwargs"]["ex"] == 600
    assert call["kwargs"]["nx"] is True

    stored = json.loads(fake_redis.get(f"{_PKCE_KEY}{state}"))
    assert json.loads(call["value"]) == stored
    assert 0 < fake_redis.ttl(f"{_PKCE_KEY}{state}") <= 600
    assert _query(result["auth_url"])["code_challenge"] == [_s256(stored["verifier"])]
    # The state is bound to the user who asked for the URL.
    assert stored["user_id"] == USER


def test_scopes_constant_contains_every_required_scope():
    """Dropping any of these is a silent, terminal break: offline.access ->
    no refresh token; media.write -> image posts 403; tweet.write -> no posting."""
    scopes = set(X_OAUTH2_SCOPES.split())
    assert {
        "tweet.read",
        "tweet.write",
        "users.read",
        "media.write",
        "offline.access",
    } <= scopes
    # follows.write left with unfollow on X: Postory asks no follow-graph write.
    assert "follows.write" not in scopes


# --------------------------------------------------------------------------- #
# exchange_x_token
# --------------------------------------------------------------------------- #
async def test_exchange_rejects_unknown_state_without_calling_x(fake_redis, mock_http):
    """A callback whose state is not in Redis is stale or forged; the token
    endpoint must never be hit for it."""
    token_route = mock_x_api(mock_http, "/2/oauth2/token", {}, method="POST")

    with pytest.raises(HTTPException) as exc:
        await exchange_x_token("the-code", "unknown-state", USER)

    assert exc.value.status_code == 400
    assert "Invalid or expired" in exc.value.detail
    assert token_route.called is False


async def test_exchange_verifier_is_single_use(fake_redis, mock_http):
    """The verifier is `getdel`-consumed: the same state twice must fail the
    second time, so an intercepted authorization code cannot be replayed."""
    _stash(fake_redis, "st", "the-verifier")
    token_route = mock_x_api(
        mock_http,
        "/2/oauth2/token",
        {"access_token": "AT", "refresh_token": "RT", "expires_in": 7200},
        method="POST",
    )
    mock_x_api(mock_http, "/2/users/me", {"data": {"username": "janet"}})

    await exchange_x_token("code", "st", USER)
    with pytest.raises(HTTPException) as exc:
        await exchange_x_token("code", "st", USER)

    assert exc.value.status_code == 400
    assert token_route.call_count == 1


async def test_exchange_rejects_a_state_issued_to_another_user(fake_redis, mock_http):
    """The attack: the attacker mints a state, completes X's consent
    with THEIR account, leaves the code unconsumed and hands the callback URL to
    a logged-in victim, whose own JWT then POSTs it. Without the owner check the
    attacker's X account lands in the victim's Postory account. The token
    endpoint must never be reached, and the state must be burned either way so
    the callback cannot be retried against a third user."""
    _stash(fake_redis, "st", "the-verifier", user_id=OTHER_USER)
    token_route = mock_x_api(mock_http, "/2/oauth2/token", {}, method="POST")

    with pytest.raises(HTTPException) as exc:
        await exchange_x_token("code", "st", USER)

    assert exc.value.status_code == 400
    assert token_route.called is False
    assert fake_redis.get(f"{_PKCE_KEY}st") is None


async def test_exchange_accepts_a_pre_binding_bare_verifier_once(fake_redis, mock_http):
    """Rollover affordance: states minted by the previous deploy hold a bare
    verifier string, not JSON. Those must still complete (they expire within 10
    minutes) rather than 500 on json.loads — the deploy must not strand every
    connect that is mid-consent."""
    fake_redis.set(f"{_PKCE_KEY}st", "legacy-verifier", ex=600)
    token_route = mock_x_api(
        mock_http,
        "/2/oauth2/token",
        {"access_token": "AT", "refresh_token": "RT", "expires_in": 7200},
        method="POST",
    )
    mock_x_api(mock_http, "/2/users/me", {"data": {"username": "janet"}})

    await exchange_x_token("code", "st", USER)

    assert parse_qs(token_route.calls.last.request.content.decode())["code_verifier"] == [
        "legacy-verifier"
    ]


async def test_exchange_posts_the_confidential_client_grant(fake_redis, mock_http, monkeypatch):
    """The grant body and Basic header are the contract with X: authorization_code
    grant, the exact redirect_uri, the stored verifier, and the confidential
    client's Basic auth. A change to any of these breaks connect silently."""
    monkeypatch.setattr(xc.settings, "x_client_id", "cid")
    monkeypatch.setattr(xc.settings, "x_client_secret", "sec")
    _stash(fake_redis, "st", "stored-verifier")
    token_route = mock_x_api(
        mock_http,
        "/2/oauth2/token",
        {"access_token": "AT", "refresh_token": "RT", "expires_in": 7200},
        method="POST",
    )
    mock_x_api(mock_http, "/2/users/me", {"data": {"username": "janet"}})

    await exchange_x_token("the-code", "st", USER)

    req = token_route.calls.last.request
    body = parse_qs(req.content.decode())
    assert body["grant_type"] == ["authorization_code"]
    assert body["code"] == ["the-code"]
    assert body["redirect_uri"] == [xc.settings.x_redirect_uri]
    assert body["code_verifier"] == ["stored-verifier"]
    assert req.headers["Authorization"] == _x_basic_auth_header()


@pytest.mark.parametrize("bad_status", [400, 401, 500])
async def test_exchange_maps_token_error_to_400_and_skips_profile(
    fake_redis, mock_http, bad_status
):
    """Any non-200 from the token endpoint is a failed authorization: return 400
    and never make the follow-up /users/me call."""
    _stash(fake_redis, "st", "v")
    mock_x_api(mock_http, "/2/oauth2/token", {"error": "x"}, method="POST", status_code=bad_status)
    me_route = mock_x_api(mock_http, "/2/users/me", {"data": {}})

    with pytest.raises(HTTPException) as exc:
        await exchange_x_token("code", "st", USER)

    assert exc.value.status_code == 400
    assert exc.value.detail == "Failed to complete X authorization"
    assert me_route.called is False


async def test_exchange_defaults_expires_in_to_7200_when_absent(fake_redis, mock_http):
    """X occasionally omits expires_in; the connector must fall back to the ~2h
    default rather than crash or store a null expiry."""
    _stash(fake_redis, "st", "v")
    mock_x_api(
        mock_http, "/2/oauth2/token", {"access_token": "AT", "refresh_token": "RT"}, method="POST"
    )
    mock_x_api(mock_http, "/2/users/me", {"data": {"username": "janet"}})

    result = await exchange_x_token("code", "st", USER)

    assert result["expires_in"] == 7200


async def test_exchange_tolerates_missing_refresh_token(fake_redis, mock_http):
    """No refresh_token in the grant (e.g. offline.access not granted) must yield
    `None`, not a KeyError that aborts the whole connect."""
    _stash(fake_redis, "st", "v")
    mock_x_api(mock_http, "/2/oauth2/token", {"access_token": "AT", "expires_in": 7200}, method="POST")
    mock_x_api(mock_http, "/2/users/me", {"data": {"username": "janet"}})

    result = await exchange_x_token("code", "st", USER)

    assert result["access_token"] == "AT"
    assert result["refresh_token"] is None


# --------------------------------------------------------------------------- #
# _fetch_x_profile_me
# --------------------------------------------------------------------------- #
async def test_profile_me_suspended_account_maps_to_human_400_at_warning(mock_http, caplog):
    """A suspended account gets tokens but 403s every read with
    `problems/user-suspended`: tell the user that, and log at WARNING so it does
    not pollute error tracking."""
    mock_x_api(
        mock_http,
        "/2/users/me",
        {"type": "https://api.twitter.com/2/problems/user-suspended"},
        status_code=403,
    )

    with caplog.at_level(logging.WARNING, logger="app.services.x_connector"):
        with pytest.raises(HTTPException) as exc:
            await _fetch_x_profile_me("bearer")

    assert exc.value.status_code == 400
    assert "suspended" in exc.value.detail.lower()
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


async def test_profile_me_non_json_403_falls_back_to_generic_400(mock_http):
    """`_x_problem_type` must swallow a non-JSON body (X sometimes returns HTML
    on 403) rather than crash; the caller gets the generic profile-fetch 400."""
    mock_x_api(mock_http, "/2/users/me", None, status_code=403).mock(
        return_value=__import__("httpx").Response(403, text="<html>nope</html>")
    )

    with pytest.raises(HTTPException) as exc:
        await _fetch_x_profile_me("bearer")

    assert exc.value.status_code == 400
    assert exc.value.detail == "Failed to fetch X profile"


async def test_profile_me_200_returns_data_and_requests_metric_fields(mock_http):
    """A 200 returns `payload["data"]`, and the request must ask for
    public_metrics + verified_type — the fields connect persists to avoid
    re-billing GET /2/users on every page view."""
    route = mock_x_api(
        mock_http,
        "/2/users/me",
        {"data": {"id": "1", "username": "janet", "public_metrics": {"followers_count": 5}}},
    )

    data = await _fetch_x_profile_me("bearer")

    assert data == {"id": "1", "username": "janet", "public_metrics": {"followers_count": 5}}
    fields = _query(str(route.calls.last.request.url))["user.fields"][0]
    assert "public_metrics" in fields
    assert "verified_type" in fields
