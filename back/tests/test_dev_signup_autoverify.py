"""Local dev signup is never stuck unverified.

In `development` the dev allowlist drops every verification letter to an
address outside it, so such an account could never verify. Registration takes
the click path at once for it; an allowlisted inbox keeps the real letter, and
every other environment is unchanged.
"""

from __future__ import annotations

import uuid

import pytest

from app.config import settings
from app.models.user import User
from app.services.signup_welcome import WELCOME_KEY

PW = "ValidPass1!"


@pytest.fixture
def sent(monkeypatch):
    monkeypatch.setattr(settings, "registration_enabled", True)
    calls: list[str] = []

    async def _spy(email, token, *a, **kw):
        calls.append(email)

    monkeypatch.setattr("app.services.auth.send_verification_email", _spy)
    return calls


def _register(client, db, email: str) -> User:
    resp = client.post("/api/auth/register", json={"email": email, "password": PW})
    assert resp.status_code == 201, resp.text
    user = db.query(User).filter(User.email == email).one()
    assert resp.json()["is_email_verified"] is user.is_email_verified
    return user


def test_development_non_allowlisted_signup_is_verified_without_a_letter(
    client, db, monkeypatch, sent
):
    monkeypatch.setattr(settings, "environment", "development")
    user = _register(client, db, f"qa-dev-{uuid.uuid4().hex[:10]}@example.com")

    assert user.is_email_verified is True
    assert user.email_verified_at is not None
    assert user.email_verification_token is None
    assert user.onboarding_checklist.get(WELCOME_KEY) == "pending"
    assert sent == []

    login = client.post(
        "/api/auth/login", data={"username": user.email, "password": PW}
    )
    assert login.status_code == 200, login.text
    assert login.json()["access_token"]


@pytest.mark.parametrize("environment", ["test", "e2e", "staging", "production"])
def test_other_environments_leave_signup_unverified(
    client, db, monkeypatch, sent, environment
):
    monkeypatch.setattr(settings, "environment", environment)
    email = f"qa-{uuid.uuid4().hex[:10]}@example.com"
    user = _register(client, db, email)

    assert user.is_email_verified is False
    assert user.email_verification_token
    assert sent == [email]
