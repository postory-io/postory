"""An X sign-up that typed someone else's address.

X gives no address for some accounts, so the sign-up takes a typed one
(complete-signup, PUT /api/auth/x/unverified-email) and the row stays
unverified. When the mailbox's owner proves the address first by Google or a
password reset or their own X, the X sign-in on that row is the typist's: it
is detached, its X channel disconnected and the typist's sessions end, so
"Continue with X" no longer opens the owner's account (it asks for an address,
and complete-signup refuses the owner's as taken). A row whose address was
already proven keeps its X sign-in.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

import app.api.routes.auth_x as auth_x_routes
import app.services.auth as auth_svc
from app.config import settings
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services import oauth_attempts
from app.utils.security import emailed_token_digest
from tests.factories import auth_headers, make_connection, make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

X_ID = "x-typist-1"
NEW_PW = "NewValidPass2@"


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    monkeypatch.setattr(settings, "registration_enabled", True)
    monkeypatch.setattr(auth_svc, "GOOGLE_OAUTH_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setattr("app.api.routes.auth_x.attach_x_connection", lambda *a, **kw: None)

    async def _noop(*a, **kw):
        return None

    monkeypatch.setattr(auth_svc, "queue_welcome_letter", lambda user: None)
    monkeypatch.setattr(auth_svc, "send_security_notice", _noop)
    monkeypatch.setattr("app.services.lifecycle_emails.welcome.queue_welcome_letter", lambda user: None)
    monkeypatch.setattr("app.services.x_login._send_x_verification_email", _noop)
    revoked: list = []
    monkeypatch.setattr(
        "app.tasks.connector_revoke.revoke_connection_task.apply_async",
        lambda args: revoked.append(args),
    )


@pytest.fixture(autouse=True)
def _sessions_table(db):
    """``disconnect_connection`` cleans the ADK ``sessions`` table, which google-adk makes at runtime."""
    db.execute(text(
        "CREATE TABLE IF NOT EXISTS sessions (app_name VARCHAR(128) NOT NULL, user_id VARCHAR(128) NOT NULL, "
        "id VARCHAR(128) NOT NULL, state JSONB NOT NULL, create_time TIMESTAMP NOT NULL, "
        "update_time TIMESTAMP NOT NULL, PRIMARY KEY (app_name, user_id, id))"
    ))
    db.flush()


def _x_typed_row(db, *, verified: bool) -> User:
    """What an X sign-up with a typed address leaves: no password, the X id,
    its X connection."""
    u = make_user(
        db,
        email=f"owner-{uuid.uuid4().hex[:6]}@example.com",
        is_test_user=False,
        is_email_verified=verified,
        x_user_id=X_ID,
        x_username="typist",
    )
    u.password_hash = None
    make_connection(db, u, platform="x", platform_user_id=X_ID)
    db.commit()
    return u


def _google(client, monkeypatch, email: str):
    monkeypatch.setattr(
        auth_svc.id_token,
        "verify_oauth2_token",
        lambda *a, **kw: {"sub": "g-owner", "email": email, "email_verified": True, "name": "Owner"},
    )
    return client.post("/api/auth/google", json={"token": "id.jwt.token"})


def _reset(client, db, u: User):
    token = f"tok-{uuid.uuid4().hex[:6]}"
    u.password_reset_token = emailed_token_digest(token)
    db.commit()
    return client.post(
        "/api/auth/reset-password",
        json={"token": token, "password": NEW_PW, "password_confirm": NEW_PW},
    )


def _x_sign_in(client, monkeypatch, *, x_id: str = X_ID, confirmed_email: str | None = None):
    profile = {"id": x_id, "username": "typist", "name": "Typist", "profile_image_url": None}
    if confirmed_email:
        profile["confirmed_email"] = confirmed_email
    payload = {
        "access_token": "x-access",
        "refresh_token": "x-refresh",
        "expires_in": 7200,
        "profile": profile,
        "next": None,
        "visitor_id": None,
        "source": None,
    }

    async def _exchange(code: str, state: str) -> dict:
        oauth_attempts.take_from_state({"attempt_id": "att-1", "flow": "login"})
        return payload

    monkeypatch.setattr("app.api.routes.auth_x.exchange_x_login_code", _exchange)
    client.cookies.set(auth_x_routes._state_cookie_name("s"), "s", path="/api/auth/x")
    return client.post("/api/auth/x/callback", json={"code": "c", "state": "s"})


def _typist_is_shut_out(client, db, monkeypatch, u: User) -> None:
    """The typist's X channel is gone from the owner's account, X sign-in asks
    for an address again, and the owner's address is refused as taken."""
    assert (
        db.query(SocialConnection)
        .filter(SocialConnection.platform == "x", SocialConnection.platform_user_id == X_ID)
        .count()
        == 0
    )
    r = _x_sign_in(client, monkeypatch)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "email_required"
    taken = client.post(
        "/api/auth/x/complete-signup", json={"ticket": r.json()["ticket"], "email": u.email}
    )
    assert taken.status_code == 409, taken.text


def test_google_proof_detaches_typists_x_sign_in(client, db, monkeypatch, fake_redis):
    u = _x_typed_row(db, verified=False)
    typist = auth_headers(u)

    assert _google(client, monkeypatch, u.email).status_code == 200
    db.refresh(u)
    assert u.is_email_verified is True
    assert u.x_user_id is None and u.x_username is None
    assert client.get("/api/auth/me", headers=typist).status_code == 401

    _typist_is_shut_out(client, db, monkeypatch, u)


def test_reset_proof_detaches_typists_x_sign_in(client, db, monkeypatch, fake_redis):
    u = _x_typed_row(db, verified=False)
    typist = auth_headers(u)

    assert _reset(client, db, u).status_code == 200
    db.refresh(u)
    assert u.x_user_id is None and u.x_username is None
    assert client.get("/api/auth/me", headers=typist).status_code == 401

    _typist_is_shut_out(client, db, monkeypatch, u)


def test_owners_own_x_proof_replaces_typists_x_sign_in(client, db, monkeypatch, fake_redis):
    u = _x_typed_row(db, verified=False)
    typist = auth_headers(u)

    r = _x_sign_in(client, monkeypatch, x_id="x-owner-9", confirmed_email=u.email)
    assert r.status_code == 200, r.text
    db.refresh(u)
    assert u.is_email_verified is True
    assert u.x_user_id == "x-owner-9"
    assert client.get("/api/auth/me", headers=typist).status_code == 401
    owner = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert client.get("/api/auth/me", headers=owner).status_code == 200

    _typist_is_shut_out(client, db, monkeypatch, u)


def test_verified_x_row_keeps_x_sign_in_on_google(client, db, monkeypatch, fake_redis):
    u = _x_typed_row(db, verified=True)

    assert _google(client, monkeypatch, u.email).status_code == 200
    db.refresh(u)
    assert u.x_user_id == X_ID
    r = _x_sign_in(client, monkeypatch)
    assert r.status_code == 200, r.text


def test_verified_x_row_keeps_x_sign_in_on_reset(client, db, monkeypatch, fake_redis):
    u = _x_typed_row(db, verified=True)

    assert _reset(client, db, u).status_code == 200
    db.refresh(u)
    assert u.x_user_id == X_ID
