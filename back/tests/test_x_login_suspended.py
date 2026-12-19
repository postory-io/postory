"""A suspended X account at sign-in gets a coded refusal.

X issues tokens to a suspended account and then 403s ``/2/users/me`` with
``problems/user-suspended``. The connect flow keeps its plain human detail
(byte-identical to before); the sign-in flow answers with
``{"code": "x_account_suspended", "message": ...}`` so ``/auth/x/callback`` can
offer Google and email sign-up instead of a dead end. Both flows name the
refusal ``account_suspended`` in ``oauth_attempt_failed``, and that tracking can
never change the refusal.
"""

from __future__ import annotations

import json

import pytest
from fastapi import HTTPException

import app.api.routes.auth_x as auth_x_routes
from app.config import settings
from app.services import oauth_attempts
from app.services import x_connector_auth as xca
from app.services.x_connector_auth import (
    X_ACCOUNT_SUSPENDED_CODE,
    XAccountSuspended,
    _fetch_x_profile_me,
    exchange_x_token,
    fetch_x_login_profile,
)
from tests.support.fakes.http import mock_x_api
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

USER = "11111111-1111-1111-1111-111111111111"
CONNECT_DETAIL = (
    "This X account is suspended, so X won't share its profile with Postory. "
    "Connect a different account, or try again once X lifts the suspension."
)
SIGN_IN_DETAIL = {
    "code": "x_account_suspended",
    "message": "This X account is suspended, so X won't let Postory sign you in "
    "with it. You can still sign up with Google or email.",
}
_SUSPENDED = {"type": "https://api.twitter.com/2/problems/user-suspended"}


def _x_refuses_as_suspended(mock_http) -> None:
    mock_x_api(
        mock_http,
        "/2/oauth2/token",
        {"access_token": "AT", "refresh_token": "RT", "expires_in": 7200},
        method="POST",
    )
    mock_x_api(mock_http, "/2/users/me", _SUSPENDED, status_code=403)


@pytest.fixture()
def events(monkeypatch):
    got: list[dict] = []
    monkeypatch.setattr(
        "app.services.oauth_attempts.analytics_capture", lambda **kw: got.append(kw)
    )
    return got


def _failed(events: list[dict]) -> list[dict]:
    return [e for e in events if e["event"] == "oauth_attempt_failed"]


# --------------------------------------------------------------------------- #
# The profile read
# --------------------------------------------------------------------------- #
async def test_connect_profile_read_keeps_the_plain_detail(mock_http):
    mock_x_api(mock_http, "/2/users/me", _SUSPENDED, status_code=403)

    with pytest.raises(HTTPException) as exc:
        await _fetch_x_profile_me("bearer")

    assert type(exc.value) is HTTPException
    assert isinstance(exc.value.__cause__, XAccountSuspended)
    assert exc.value.status_code == 400
    assert exc.value.detail == CONNECT_DETAIL


async def test_sign_in_profile_read_returns_the_coded_detail(mock_http):
    route = mock_x_api(mock_http, "/2/users/me", _SUSPENDED, status_code=403)

    with pytest.raises(HTTPException) as exc:
        await fetch_x_login_profile("bearer")

    assert exc.value.status_code == 400
    assert exc.value.detail == SIGN_IN_DETAIL
    assert exc.value.detail["code"] == X_ACCOUNT_SUSPENDED_CODE
    assert exc.value.__cause__ is None
    # Sign-in still asks for the address it needs.
    assert "confirmed_email" in str(route.calls.last.request.url)


async def test_sign_in_profile_read_passes_other_refusals_through(mock_http):
    mock_x_api(mock_http, "/2/users/me", {"type": "other"}, status_code=403)

    with pytest.raises(HTTPException) as exc:
        await fetch_x_login_profile("bearer")

    assert exc.value.detail == "Failed to fetch X profile"


async def test_a_note_that_throws_does_not_change_the_refusal(mock_http, monkeypatch):
    def _boom(reason):
        raise RuntimeError("tracking down")

    monkeypatch.setattr(oauth_attempts, "note_failure", _boom)
    mock_x_api(mock_http, "/2/users/me", _SUSPENDED, status_code=403)

    with pytest.raises(HTTPException) as exc:
        await fetch_x_login_profile("bearer")
    assert exc.value.status_code == 400
    assert exc.value.detail == SIGN_IN_DETAIL

    with pytest.raises(HTTPException) as exc:
        await xca._fetch_x_profile_me("bearer")
    assert exc.value.detail == CONNECT_DETAIL


# --------------------------------------------------------------------------- #
# The connect flow: same response, now named in oauth_attempt_failed
# --------------------------------------------------------------------------- #
async def test_connect_callback_is_unchanged_and_tracked_as_suspended(
    fake_redis, mock_http, events
):
    fake_redis.set(
        "x:oauth:pkce:st",
        json.dumps(
            {"verifier": "v", "user_id": USER, "attempt_id": "a1", "flow": "connect"}
        ),
        ex=600,
    )
    _x_refuses_as_suspended(mock_http)

    @oauth_attempts.track_callback("x", flow="connect")
    async def _callback():
        return await exchange_x_token("code", "st", USER)

    with pytest.raises(HTTPException) as exc:
        await _callback()

    assert exc.value.status_code == 400
    assert exc.value.detail == CONNECT_DETAIL
    [failed] = _failed(events)
    assert failed["properties"]["reason"] == oauth_attempts.REASON_ACCOUNT_SUSPENDED
    assert failed["properties"]["flow"] == "connect"
    assert failed["properties"]["attempt_id"] == "a1"


def test_account_suspended_is_in_the_closed_vocabulary():
    assert oauth_attempts.REASON_ACCOUNT_SUSPENDED == "account_suspended"
    assert "account_suspended" in oauth_attempts.REASONS


# --------------------------------------------------------------------------- #
# The sign-in route, end to end (only X itself is faked)
# --------------------------------------------------------------------------- #
@pytest.fixture()
def x_sign_in(monkeypatch):
    monkeypatch.setattr(settings, "x_client_id", "cid")
    monkeypatch.setattr(settings, "registration_enabled", True)


def _sign_in_callback(client, mode: str = "signup"):
    state = client.get("/api/auth/x/auth-url", params={"mode": mode}).json()["state"]
    client.cookies.clear()
    client.cookies.set(auth_x_routes._state_cookie_name(state), state, path="/api/auth/x")
    return client.post("/api/auth/x/callback", json={"code": "c", "state": state})


def test_sign_in_route_returns_the_coded_detail_and_tracks_it(
    client, fake_redis, mock_http, events, x_sign_in
):
    _x_refuses_as_suspended(mock_http)

    resp = _sign_in_callback(client, "signup")

    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"] == SIGN_IN_DETAIL
    [failed] = _failed(events)
    assert failed["properties"]["reason"] == "account_suspended"
    assert failed["properties"]["flow"] == "signup"
    assert failed["properties"]["platform"] == "x"


def test_sign_in_route_refusal_survives_a_capture_that_throws(
    client, fake_redis, mock_http, monkeypatch, x_sign_in
):
    def _boom(**kw):
        raise RuntimeError("analytics down")

    monkeypatch.setattr("app.services.oauth_attempts.analytics_capture", _boom)
    _x_refuses_as_suspended(mock_http)

    resp = _sign_in_callback(client, "login")

    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"] == SIGN_IN_DETAIL
