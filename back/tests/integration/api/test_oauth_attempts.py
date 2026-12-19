"""Server-side OAuth attempts and the credit refusal.

Tracking plan rows TG-1a/b/d/f/g: every OAuth start carries an opaque
``attempt_id`` and a ``flow`` in its Redis state, and the server emits
``oauth_attempt_started`` / ``social_account_connected`` (+ ``attempt_id``,
``flow``, ``first_for_platform``) / ``oauth_attempt_completed`` /
``oauth_attempt_failed`` and ``credit_spend_refused``.

What matters beyond the event shapes: the revenue funnel must not break. Old
states (no attempt keys) still complete, and an exception inside the new
tracking code never reaches an OAuth start or callback.

Analytics is captured at each emitting module's ``analytics_capture`` binding.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

import app.api.routes.auth_x as auth_x_routes
import app.services.x_login as x_login
from app import edition
from app.config import settings
from app.models.user import User
from app.services import oauth_attempts
from app.services.connectors.threads_oauth import THREADS_STATE_PREFIX
from app.services.oauth_state import consume_state, issue_state
from app.services.plan_limits import CreditShortfall, LimitExceeded
from tests.factories import (
    auth_headers,
    make_threads_connection,
    make_user,
    make_x_connection,
)
from tests.support.fakes.http import mock_threads_graph, mock_x_api
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

_CAPTURE_SEAMS = (
    "app.services.oauth_attempts.analytics_capture",
    "app.services.connector_events.analytics_capture",
    "app.api.routes.connectors.analytics_capture",
    *(("app.services.credit_refusal_events.analytics_capture",) if edition.CLOUD else ()),
)


@pytest.fixture()
def events(monkeypatch):
    got: list[dict] = []
    for seam in _CAPTURE_SEAMS:
        monkeypatch.setattr(seam, lambda **kw: got.append(kw))
    return got


def _of(events: list[dict], name: str) -> list[dict]:
    return [e for e in events if e["event"] == name]


@pytest.fixture()
def _no_bg(monkeypatch):
    async def _noop(*a, **kw):
        return None

    monkeypatch.setattr(
        "app.services.connectors.lifecycle.run_threads_background_analysis", _noop
    )


def _stored(fake_redis, prefix: str, state: str) -> dict:
    return json.loads(fake_redis.get(f"{prefix}{state}"))


def _start_threads(client, user) -> str:
    resp = client.get("/api/accounts/threads/auth-url", headers=auth_headers(user))
    assert resp.status_code == 200
    return resp.json()["state"]


def _mock_threads_exchange(router, *, profile: dict) -> None:
    mock_threads_graph(router, "/oauth/access_token", {"access_token": "s"}, method="POST")
    mock_threads_graph(router, "/access_token", {"access_token": "l", "expires_in": 5184000})
    mock_threads_graph(router, "/v1.0/me", profile)


def _threads_callback(client, user, state):
    return client.post(
        "/api/accounts/threads/callback",
        json={"code": "c", "state": state, "entry_point": "accounts_page"},
        headers=auth_headers(user),
    )


# ─── Starts ────────────────────────────────────────────────────────────────


def test_threads_start_mints_an_attempt_into_the_state(client, db, fake_redis, events):
    user = make_user(db)
    state = _start_threads(client, user)

    stored = _stored(fake_redis, THREADS_STATE_PREFIX, state)
    assert len(stored["attempt_id"]) == 32
    assert stored["flow"] == "connect"
    assert stored["user_id"] == str(user.id)
    [started] = _of(events, "oauth_attempt_started")
    assert str(started["distinct_id"]) == str(user.id)
    assert started["properties"] == {
        "attempt_id": stored["attempt_id"],
        "flow": "connect",
        "platform": "threads",
        "entry_point": None,
    }


def test_x_connect_start_mints_an_attempt_beside_the_verifier(
    client, db, fake_redis, events, monkeypatch
):
    monkeypatch.setattr(settings, "x_client_id", "cid")
    user = make_user(db)
    resp = client.get("/api/accounts/x/auth-url", headers=auth_headers(user))
    assert resp.status_code == 200

    stored = _stored(fake_redis, "x:oauth:pkce:", resp.json()["state"])
    assert stored["verifier"]
    assert stored["flow"] == "connect"
    [started] = _of(events, "oauth_attempt_started")
    assert str(started["distinct_id"]) == str(user.id)
    assert started["properties"]["attempt_id"] == stored["attempt_id"]
    assert started["properties"]["platform"] == "x"


async def test_bluesky_start_mints_an_attempt_into_the_state(
    fake_redis, events, monkeypatch
):
    from app.services.bluesky import connect_flow

    monkeypatch.setattr(settings, "bluesky_client_secret_jwk", "set")
    monkeypatch.setattr(
        connect_flow.oauth,
        "fetch_authserver_meta",
        lambda url: {
            "issuer": "https://bsky.social",
            "authorization_endpoint": "https://bsky.social/oauth/authorize",
        },
    )
    par_resp = SimpleNamespace(status_code=201, json=lambda: {"request_uri": "urn:r"})
    monkeypatch.setattr(
        connect_flow.oauth,
        "send_par_auth_request",
        lambda *a, **kw: ("verifier", "bsky-state", "nonce", par_resp),
    )
    monkeypatch.setattr(connect_flow, "is_safe_url", lambda url: True)
    monkeypatch.setattr(connect_flow, "_client_id_and_redirect", lambda: ("cid", "https://r"))
    monkeypatch.setattr(connect_flow, "_client_secret_jwk", lambda: None)
    user_id = str(uuid4())

    result = await connect_flow.get_bluesky_auth_url(None, user_id)

    assert result["state"] == "bsky-state"
    stored = _stored(fake_redis, "bluesky:oauth:state:", "bsky-state")
    assert stored["flow"] == "connect" and stored["pkce_verifier"] == "verifier"
    [started] = _of(events, "oauth_attempt_started")
    assert started["distinct_id"] == user_id
    assert started["properties"]["attempt_id"] == stored["attempt_id"]
    assert started["properties"]["platform"] == "bluesky"


@pytest.mark.parametrize(
    ("mode", "flow"),
    [("signup", "signup"), ("login", "login"), (None, "unknown"), ("connect", "unknown")],
)
def test_x_sign_in_start_labels_the_flow_from_mode(
    client, fake_redis, events, monkeypatch, mode, flow
):
    monkeypatch.setattr(settings, "x_client_id", "cid")
    params = {"mode": mode} if mode else {}
    resp = client.get("/api/auth/x/auth-url", params=params)
    assert resp.status_code == 200

    stored = _stored(fake_redis, x_login._X_LOGIN_PKCE_PREFIX, resp.json()["state"])
    assert stored["flow"] == flow
    [started] = _of(events, "oauth_attempt_started")
    # Anonymous: the attempt id is the distinct id, and no person is minted.
    assert started["distinct_id"] == stored["attempt_id"]
    assert started["properties"] == {
        "attempt_id": stored["attempt_id"],
        "flow": flow,
        "platform": "x",
        "entry_point": "x_login",
        "scope_variant": "write",  # Always labelled on an X sign-in
        "$process_person_profile": False,
    }


# ─── Connect callbacks ─────────────────────────────────────────────────────


def test_threads_connect_carries_the_attempt_and_first_for_platform(
    client, db, fake_redis, mock_http, _no_bg, events
):
    user = make_user(db, plan="free")
    _mock_threads_exchange(mock_http, profile={"id": "tid-a1", "username": "u", "name": "U"})
    state = _start_threads(client, user)
    attempt_id = _stored(fake_redis, THREADS_STATE_PREFIX, state)["attempt_id"]

    assert _threads_callback(client, user, state).status_code == 200

    [connected] = _of(events, "social_account_connected")
    props = connected["properties"]
    assert props["attempt_id"] == attempt_id
    assert props["flow"] == "connect"
    assert props["first_for_platform"] is True
    assert props["is_reconnect"] is False
    assert props["entry_point"] == "accounts_page"
    assert _of(events, "oauth_attempt_failed") == []


def test_a_second_account_on_the_platform_is_not_first(
    client, db, fake_redis, mock_http, _no_bg, events
):
    # An admin is outside the connection cap, so a second Threads account fits.
    user = make_user(db, is_admin=True)
    make_threads_connection(db, user, platform_user_id="tid-old")
    _mock_threads_exchange(mock_http, profile={"id": "tid-new", "username": "u", "name": "U"})

    assert _threads_callback(client, user, _start_threads(client, user)).status_code == 200

    [connected] = _of(events, "social_account_connected")
    assert connected["properties"]["is_reconnect"] is False
    assert connected["properties"]["first_for_platform"] is False


def test_a_reconnect_is_not_first_for_platform(
    client, db, fake_redis, mock_http, _no_bg, events
):
    user = make_user(db, plan="free")
    make_threads_connection(db, user, platform_user_id="tid-again")
    _mock_threads_exchange(mock_http, profile={"id": "tid-again", "username": "u", "name": "U"})

    assert _threads_callback(client, user, _start_threads(client, user)).status_code == 200

    [connected] = _of(events, "social_account_connected")
    assert connected["properties"]["is_reconnect"] is True
    assert connected["properties"]["first_for_platform"] is False


def test_a_state_issued_before_the_deploy_still_connects(
    client, db, fake_redis, mock_http, _no_bg, events
):
    user = make_user(db, plan="free")
    _mock_threads_exchange(mock_http, profile={"id": "tid-old-state", "username": "u", "name": "U"})
    state = issue_state(THREADS_STATE_PREFIX, user.id)  # pre-T-2: no attempt keys

    assert _threads_callback(client, user, state).status_code == 200

    [connected] = _of(events, "social_account_connected")
    assert connected["properties"]["attempt_id"] is None
    assert connected["properties"]["flow"] == "connect"


def test_unknown_state_fails_the_attempt_as_state_missing(client, db, fake_redis, events):
    user = make_user(db)
    assert _threads_callback(client, user, "never-issued").status_code == 400

    [failed] = _of(events, "oauth_attempt_failed")
    assert str(failed["distinct_id"]) == str(user.id)
    assert failed["properties"] == {
        "attempt_id": None,
        "flow": "connect",
        "platform": "threads",
        "reason": "state_missing",
    }


def test_foreign_state_fails_as_owner_mismatch_with_the_attempt(
    client, db, fake_redis, events
):
    owner, intruder = make_user(db), make_user(db)
    state = _start_threads(client, owner)
    attempt_id = _stored(fake_redis, THREADS_STATE_PREFIX, state)["attempt_id"]

    assert _threads_callback(client, intruder, state).status_code == 400

    [failed] = _of(events, "oauth_attempt_failed")
    assert str(failed["distinct_id"]) == str(intruder.id)
    assert failed["properties"]["attempt_id"] == attempt_id
    assert failed["properties"]["reason"] == "state_owner_mismatch"


def test_provider_refusing_the_code_is_exchange_failed(
    client, db, fake_redis, mock_http, events
):
    user = make_user(db)
    mock_threads_graph(
        mock_http, "/oauth/access_token", {"error": "x"}, method="POST", status_code=400
    )
    state = _start_threads(client, user)
    attempt_id = _stored(fake_redis, THREADS_STATE_PREFIX, state)["attempt_id"]

    assert _threads_callback(client, user, state).status_code == 400

    [failed] = _of(events, "oauth_attempt_failed")
    assert failed["properties"]["attempt_id"] == attempt_id
    assert failed["properties"]["reason"] == "exchange_failed"


def test_x_connect_token_refusal_is_exchange_failed(
    client, db, fake_redis, mock_http, events, monkeypatch
):
    monkeypatch.setattr(settings, "x_client_id", "cid")
    user = make_user(db)
    state = client.get("/api/accounts/x/auth-url", headers=auth_headers(user)).json()["state"]
    attempt_id = _stored(fake_redis, "x:oauth:pkce:", state)["attempt_id"]
    mock_x_api(mock_http, "/2/oauth2/token", {"error": "x"}, method="POST", status_code=400)

    resp = client.post(
        "/api/accounts/x/callback", json={"code": "c", "state": state}, headers=auth_headers(user)
    )
    assert resp.status_code == 400
    [failed] = _of(events, "oauth_attempt_failed")
    assert failed["properties"] == {
        "attempt_id": attempt_id,
        "flow": "connect",
        "platform": "x",
        "reason": "exchange_failed",
    }


def test_bluesky_unknown_state_is_state_missing(client, db, fake_redis, events):
    user = make_user(db)
    resp = client.post(
        "/api/accounts/bluesky/callback",
        json={"code": "c", "state": "nope", "iss": "https://bsky.social"},
        headers=auth_headers(user),
    )
    assert resp.status_code == 400
    [failed] = _of(events, "oauth_attempt_failed")
    assert failed["properties"]["platform"] == "bluesky"
    assert failed["properties"]["reason"] == "state_missing"


# ─── X sign-in / sign-up ───────────────────────────────────────────────────


def _profile(**over) -> dict:
    return {"id": over.pop("id", "x-att-1"), "username": "janet", "name": "V", **over}


def _exchanged(profile: dict) -> dict:
    return {
        "access_token": "a",
        "refresh_token": "r",
        "expires_in": 7200,
        "profile": profile,
        "next": None,
        "visitor_id": None,
        "source": None,
    }


@pytest.fixture()
def x_sign_in(monkeypatch):
    """The real start and the real state consume; only X's token call is faked."""
    monkeypatch.setattr(settings, "x_client_id", "cid")
    monkeypatch.setattr(settings, "registration_enabled", True)
    attached: list[dict] = []
    monkeypatch.setattr(
        auth_x_routes, "attach_x_connection", lambda db, user, data, bg: attached.append(data)
    )

    async def _noop(*a, **kw):
        return None

    monkeypatch.setattr("app.services.lifecycle_emails.welcome.queue_welcome_letter", lambda user: None)
    monkeypatch.setattr(x_login, "_send_x_verification_email", _noop)
    profile_box: dict = {}

    async def _exchange(code: str, state: str) -> dict:
        consume_state(x_login._X_LOGIN_PKCE_PREFIX, x_login._ANON_OWNER, state)
        return _exchanged(profile_box["profile"])

    monkeypatch.setattr(auth_x_routes, "exchange_x_login_code", _exchange)
    return SimpleNamespace(attached=attached, profile=profile_box)


def _x_start(client, mode: str | None = "signup") -> str:
    params = {"mode": mode} if mode else {}
    return client.get("/api/auth/x/auth-url", params=params).json()["state"]


def _x_callback(client, state: str, *, cookie: bool = True):
    client.cookies.clear()
    if cookie:
        client.cookies.set(auth_x_routes._state_cookie_name(state), state, path="/api/auth/x")
    return client.post("/api/auth/x/callback", json={"code": "c", "state": state})


def test_x_signup_completes_with_the_attempt_and_outcome_signup(
    client, db, fake_redis, events, x_sign_in
):
    email = f"xatt-{uuid4().hex[:8]}@example.com"
    x_sign_in.profile["profile"] = _profile(confirmed_email=email)
    state = _x_start(client, "signup")
    attempt_id = _stored(fake_redis, x_login._X_LOGIN_PKCE_PREFIX, state)["attempt_id"]

    resp = _x_callback(client, state)
    assert resp.status_code == 200, resp.text
    assert resp.json()["is_new_user"] is True

    user = db.query(User).filter(User.email == email).one()
    [completed] = _of(events, "oauth_attempt_completed")
    assert str(completed["distinct_id"]) == str(user.id)
    assert completed["properties"] == {
        "attempt_id": attempt_id,
        "flow": "signup",
        "platform": "x",
        "outcome": "signup",
        "scope_variant": "write",
    }
    # The connection event reads the attempt off the exchanged tokens.
    assert x_sign_in.attached[0]["attempt_id"] == attempt_id
    assert x_sign_in.attached[0]["flow"] == "signup"


def test_x_login_of_a_known_account_is_outcome_login(
    client, db, fake_redis, events, x_sign_in
):
    user = make_user(db)
    user.x_user_id = "x-known"
    db.commit()
    x_sign_in.profile["profile"] = _profile(id="x-known")

    assert _x_callback(client, _x_start(client, "login")).status_code == 200

    [completed] = _of(events, "oauth_attempt_completed")
    assert completed["properties"]["outcome"] == "login"
    assert completed["properties"]["flow"] == "login"


def test_x_signup_through_the_email_detour_keeps_its_attempt(
    client, db, fake_redis, events, x_sign_in
):
    x_sign_in.profile["profile"] = _profile(id="x-detour")
    state = _x_start(client, "signup")
    attempt_id = _stored(fake_redis, x_login._X_LOGIN_PKCE_PREFIX, state)["attempt_id"]
    ticket = _x_callback(client, state).json()["ticket"]
    assert _of(events, "oauth_attempt_completed") == []  # not finished yet

    resp = client.post(
        "/api/auth/x/complete-signup",
        json={"ticket": ticket, "email": f"xdet-{uuid4().hex[:8]}@example.com"},
    )
    assert resp.status_code == 200, resp.text

    [completed] = _of(events, "oauth_attempt_completed")
    assert completed["properties"]["attempt_id"] == attempt_id
    assert completed["properties"]["outcome"] == "signup"
    assert x_sign_in.attached[-1]["attempt_id"] == attempt_id


def test_x_callback_in_another_browser_is_browser_mismatch(
    client, fake_redis, events, x_sign_in
):
    state = _x_start(client, "login")
    attempt_id = _stored(fake_redis, x_login._X_LOGIN_PKCE_PREFIX, state)["attempt_id"]

    assert _x_callback(client, state, cookie=False).status_code == 400

    [failed] = _of(events, "oauth_attempt_failed")
    assert failed["distinct_id"] == attempt_id
    assert failed["properties"] == {
        "attempt_id": attempt_id,
        "flow": "login",
        "platform": "x",
        "reason": "browser_mismatch",
        "scope_variant": "write",
        "$process_person_profile": False,
    }
    # Peeked, never consumed: the same browser can still finish.
    assert fake_redis.get(f"{x_login._X_LOGIN_PKCE_PREFIX}{state}") is not None


def test_x_callback_with_a_spent_state_is_state_missing(client, fake_redis, events, monkeypatch):
    assert _x_callback(client, "spent").status_code == 400  # the real exchange: no network

    [failed] = _of(events, "oauth_attempt_failed")
    assert failed["properties"]["attempt_id"] is None
    assert failed["properties"]["flow"] == "unknown"
    assert failed["properties"]["reason"] == "state_missing"


def test_x_sign_in_state_from_before_the_deploy_still_completes(
    client, db, fake_redis, events, x_sign_in
):
    email = f"xold-{uuid4().hex[:8]}@example.com"
    x_sign_in.profile["profile"] = _profile(id="x-old", confirmed_email=email)
    state = issue_state(
        x_login._X_LOGIN_PKCE_PREFIX, x_login._ANON_OWNER, {"verifier": "v", "next": None}
    )

    assert _x_callback(client, state).status_code == 200

    [completed] = _of(events, "oauth_attempt_completed")
    assert completed["properties"]["attempt_id"] is None
    assert completed["properties"]["flow"] == "unknown"


def test_attach_x_connection_hands_the_attempt_to_the_connection_event(monkeypatch):
    from app.services.x_login_connection import attach_x_connection

    connection = SimpleNamespace(connection_event_needed=True)
    monkeypatch.setattr(
        "app.services.x_connector.upsert_x_connection", lambda *a, **kw: connection
    )
    seen: list[dict] = []
    monkeypatch.setattr(
        "app.services.connector_events.capture_social_connected",
        lambda *a, **kw: seen.append(kw),
    )
    data = {"access_token": "a", "attempt_id": "att-1", "flow": "signup"}

    assert attach_x_connection(None, SimpleNamespace(id="u1"), data, None) is connection
    assert seen[0]["attempt"] == {"attempt_id": "att-1", "flow": "signup"}
    assert seen[0]["entry_point"] == "x_login"


# ─── The new code never breaks the flow ────────────────────────────────────


def test_a_broken_attempt_id_still_starts_the_connect(
    client, db, fake_redis, events, monkeypatch
):
    def _boom():
        raise RuntimeError("uuid down")

    monkeypatch.setattr(oauth_attempts, "uuid4", _boom)
    user = make_user(db)
    state = _start_threads(client, user)

    stored = _stored(fake_redis, THREADS_STATE_PREFIX, state)
    assert "attempt_id" not in stored and stored["user_id"] == str(user.id)
    assert _of(events, "oauth_attempt_started") == []


def test_broken_attempt_tracking_still_completes_the_callback(
    client, db, fake_redis, mock_http, _no_bg, events, monkeypatch
):
    def _boom(*a, **kw):
        raise RuntimeError("tracking down")

    user = make_user(db, plan="free")
    _mock_threads_exchange(mock_http, profile={"id": "tid-boom", "username": "u", "name": "U"})
    state = _start_threads(client, user)
    monkeypatch.setattr(oauth_attempts, "_record", _boom)

    assert _threads_callback(client, user, state).status_code == 200
    [connected] = _of(events, "social_account_connected")
    assert connected["properties"]["attempt_id"] is None


def test_a_failing_capture_breaks_neither_start_nor_callback(
    client, db, fake_redis, x_sign_in, monkeypatch
):
    def _boom(**kw):
        raise RuntimeError("analytics down")

    monkeypatch.setattr("app.services.oauth_attempts.analytics_capture", _boom)
    x_sign_in.profile["profile"] = _profile(
        id="x-boom", confirmed_email=f"xboom-{uuid4().hex[:8]}@example.com"
    )
    state = _x_start(client, "signup")
    assert state
    assert _x_callback(client, state).status_code == 200
    assert _x_callback(client, "spent-too").status_code == 400  # failure path, same


@pytest.mark.parametrize(
    ("holder", "exc", "reason"),
    [
        ({"stage": "start"}, HTTPException(400), "state_missing"),
        ({"stage": "consumed"}, HTTPException(400), "exchange_failed"),
        ({"stage": "exchanged"}, HTTPException(400), "refused"),
        ({"stage": "exchanged"}, HTTPException(409), "account_conflict"),
        ({"stage": "consumed"}, HTTPException(503), "provider_unreachable"),
        ({"stage": "exchanged"}, HTTPException(500), "error"),
        ({"stage": "exchanged"}, RuntimeError("x"), "error"),
        ({"stage": "exchanged"}, LimitExceeded("social_account_limit", "social_accounts", 1, 1, "free"), "plan_limit"),
        ({"stage": "start", "reason": "browser_mismatch"}, HTTPException(400), "browser_mismatch"),
    ],
)
def test_failure_reasons_are_a_closed_vocabulary(holder, exc, reason):
    assert oauth_attempts._reason_for(holder, exc) == reason
    assert reason in oauth_attempts.REASONS


# ─── credit_spend_refused ──────────────────────────────────────────────────


def _shortfall() -> CreditShortfall:
    return CreditShortfall(balance=3, cost=100, current=100, limit=3, plan="free")


