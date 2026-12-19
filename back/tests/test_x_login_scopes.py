"""X sign-in scope variant.

Flag OFF (the front sends no ``scopes``) is today's flow byte for byte; ``scopes=read``
asks X for read scopes only, creates the account, stores NO connection, and the
later Connect X asks the write scopes.
"""

from __future__ import annotations

import json
import uuid
from urllib.parse import parse_qs, urlparse

import pytest

import app.api.routes.auth_x as auth_x_routes
import app.services.x_login as x_login
from app.config import settings
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services.oauth_state import consume_state
from tests.factories import auth_headers, make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

# Spelled out on purpose: a change to what X is asked must show up here.
# follows.write left with unfollow on X (account health moved to another product);
# the read sign-in stays read-only.
WRITE_LOGIN_SCOPES = (
    "tweet.read tweet.write users.read media.write offline.access users.email"
)
READ_LOGIN_SCOPES = "tweet.read users.read users.email offline.access"
CONNECT_SCOPES = "tweet.read tweet.write users.read media.write offline.access"


@pytest.fixture()
def events(monkeypatch):
    got: list[dict] = []
    monkeypatch.setattr(
        "app.services.oauth_attempts.analytics_capture", lambda **kw: got.append(kw)
    )
    return got


@pytest.fixture(autouse=True)
def _x_configured(monkeypatch):
    monkeypatch.setattr(settings, "x_client_id", "cid")
    monkeypatch.setattr(settings, "registration_enabled", True)


def _scope_of(resp) -> str:
    return parse_qs(urlparse(resp.json()["auth_url"]).query)["scope"][0]


def _stored(fake_redis, state: str) -> dict:
    return json.loads(fake_redis.get(f"{x_login._X_LOGIN_PKCE_PREFIX}{state}"))


def _of(events, name):
    return [e for e in events if e["event"] == name]


def test_flag_off_is_todays_scope_string_and_labelled_write(
    client, fake_redis, events
):
    resp = client.get("/api/auth/x/auth-url", params={"mode": "signup"})

    assert _scope_of(resp) == WRITE_LOGIN_SCOPES
    assert _stored(fake_redis, resp.json()["state"])["scope_variant"] == "write"
    [started] = _of(events, "oauth_attempt_started")
    assert started["properties"]["scope_variant"] == "write"


@pytest.mark.parametrize("value", ["write", "READ", "", "all", "tweet.write"])
def test_anything_but_read_is_todays_write_scopes(client, fake_redis, value):
    resp = client.get("/api/auth/x/auth-url", params={"scopes": value})
    assert _scope_of(resp) == WRITE_LOGIN_SCOPES


def test_flag_on_asks_read_scopes_only(client, fake_redis, events):
    resp = client.get("/api/auth/x/auth-url", params={"scopes": "read"})

    scope = _scope_of(resp)
    assert scope == READ_LOGIN_SCOPES
    assert "tweet.write" not in scope and "media.write" not in scope
    assert "follows.write" not in scope
    assert _stored(fake_redis, resp.json()["state"])["scope_variant"] == "read"
    [started] = _of(events, "oauth_attempt_started")
    assert started["properties"]["scope_variant"] == "read"


def _faithful_exchange(monkeypatch, profile: dict):
    """Fake the X round trip but still consume the real state (as the real one does)."""

    async def _exchange(code: str, state: str) -> dict:
        payload = consume_state(
            x_login._X_LOGIN_PKCE_PREFIX, x_login._ANON_OWNER, state
        )
        return {
            "access_token": "x-access",
            "refresh_token": "x-refresh",
            "expires_in": 7200,
            "profile": profile,
            "next": payload.get("next"),
            "visitor_id": None,
            "source": None,
            "promo_code": None,
        }

    monkeypatch.setattr(auth_x_routes, "exchange_x_login_code", _exchange)

    monkeypatch.setattr("app.services.lifecycle_emails.welcome.queue_welcome_letter", lambda user: None)


def _sign_in(client, scopes: str | None) -> dict:
    params = {"scopes": scopes} if scopes else {}
    state = client.get("/api/auth/x/auth-url", params=params).json()["state"]
    client.cookies.set(
        auth_x_routes._state_cookie_name(state), state, path="/api/auth/x"
    )
    resp = client.post("/api/auth/x/callback", json={"code": "c", "state": state})
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_flag_on_creates_user_without_a_connection_then_connect_asks_write_scopes(
    client, db, monkeypatch, fake_redis, events
):
    email = f"xread-{uuid.uuid4().hex[:8]}@example.com"
    _faithful_exchange(
        monkeypatch,
        {"id": "x-read-1", "username": "readonly", "name": "R", "confirmed_email": email},
    )
    # The write path would call these; the read path must not reach them.
    monkeypatch.setattr(
        "app.services.x_connector.upsert_x_connection",
        lambda *a, **kw: pytest.fail("read sign-in must not store a connection"),
    )

    body = _sign_in(client, "read")

    assert body["is_new_user"] is True
    assert body["requires_welcome"] is True  # /welcome connect step: Connect X
    user = db.query(User).filter(User.email == email).one()
    assert user.x_user_id == "x-read-1"
    assert (
        db.query(SocialConnection).filter(SocialConnection.user_id == user.id).count()
        == 0
    )
    [completed] = _of(events, "oauth_attempt_completed")
    assert completed["properties"]["scope_variant"] == "read"
    assert completed["properties"]["outcome"] == "signup"

    # Connect X later, once the trial runs, asks the write scopes.
    user.plan = "trial"
    db.commit()
    connect = client.get("/api/accounts/x/auth-url", headers=auth_headers(user))
    assert connect.status_code == 200, connect.text
    assert _scope_of(connect) == CONNECT_SCOPES


def test_flag_on_returning_user_keeps_their_write_connection(
    client, db, monkeypatch, fake_redis
):
    from tests.factories import make_x_connection

    user = make_user(db, x_user_id="x-ret-1")
    conn = make_x_connection(db, user, access_token="write-token")
    _faithful_exchange(
        monkeypatch, {"id": "x-ret-1", "username": "ret", "name": "Ret"}
    )

    body = _sign_in(client, "read")

    assert body["is_new_user"] is False
    db.refresh(conn)
    assert conn.access_token == "write-token"  # the read token never overwrote it


def test_flag_off_still_stores_the_connection(client, db, monkeypatch, fake_redis, events):
    email = f"xwrite-{uuid.uuid4().hex[:8]}@example.com"
    _faithful_exchange(
        monkeypatch,
        {"id": "x-write-1", "username": "writer", "name": "W", "confirmed_email": email},
    )
    stored = []
    monkeypatch.setattr(
        "app.services.x_connector.upsert_x_connection",
        lambda db_, uid, data, bg: stored.append(data) or None,
    )

    _sign_in(client, None)

    assert len(stored) == 1
    assert stored[0]["scope_variant"] == "write"
    [completed] = _of(events, "oauth_attempt_completed")
    assert completed["properties"]["scope_variant"] == "write"
