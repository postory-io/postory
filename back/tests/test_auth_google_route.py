"""`POST /api/auth/google` over the real app + real DB session.

Google sign-in is the account-takeover surface: it is the one route that will create,
link, or authenticate an account from a bearer credential minted by a third party. These
pin the legitimate flows (new / returning / link-to-password), the two audience/identity
guards, and the two takeover guards: a token without `sub` and an unverified Google email
are both refused.

`app.services.auth.GOOGLE_OAUTH_CLIENT_ID` is captured at import from settings, so every
test sets it on the module directly; the ID-token path is faked at
`app.services.auth.id_token.verify_oauth2_token`, the access-token path via respx.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from google.auth.exceptions import TransportError

import app.services.auth as auth_svc
from app.config import settings
from app.models.user import User
from tests.factories import make_user

CLIENT_ID = "postory-oauth-client.apps.googleusercontent.com"


def _configure(monkeypatch, *, registration=True, client_id=CLIENT_ID):
    monkeypatch.setattr(auth_svc, "GOOGLE_OAUTH_CLIENT_ID", client_id)
    monkeypatch.setattr(settings, "registration_enabled", registration)


def _fake_idinfo(monkeypatch, payload: dict):
    monkeypatch.setattr(auth_svc.id_token, "verify_oauth2_token", lambda *a, **kw: payload)


def _spy_welcome(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(
        auth_svc, "queue_welcome_letter", lambda user: calls.append("welcome")
    )
    return calls


def _post(client, token="id.jwt.token"):
    return client.post("/api/auth/google", json={"token": token})


def _count_users(db) -> int:
    return db.query(User).count()


# --------------------------------------------------------------------------- #
# new user
# --------------------------------------------------------------------------- #
def test_google_new_user_is_created_and_verified(client, db, monkeypatch):
    _configure(monkeypatch)
    welcome = _spy_welcome(monkeypatch)
    email = f"newg-{uuid.uuid4().hex[:8]}@example.com"
    _fake_idinfo(
        monkeypatch,
        {"sub": "google-sub-new", "email": email, "email_verified": True, "name": "Gina New"},
    )

    r = client.post(
        "/api/auth/google",
        json={"token": "id.jwt.token", "next": "/pricing-tour", "source": "hook-generator"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["is_new_user"] is True
    assert r.json()["requires_welcome"] is True

    row = db.query(User).filter(User.email == email).first()
    assert row is not None
    assert row.google_id == "google-sub-new"
    # The sign-up link's ?ref: without it no Google sign-up is credited to its page.
    assert row.signup_source == "hook-generator"
    assert row.is_email_verified is True
    # The durable verified-registration anchor lands in the insert's commit.
    assert row.email_verified_at is not None
    # The sign-up signs them in: it counts as their first login.
    assert row.last_login_at is not None
    assert row.password_hash is None
    assert row.onboarding_checklist == {
        "signup_welcome": "pending",
        "signup_welcome_requires_connect": True,
        "signup_welcome_next": "/pricing-tour",
    }

    from app.models.email_notification_preferences import EmailNotificationPreferences

    assert (
        db.query(EmailNotificationPreferences)
        .filter(EmailNotificationPreferences.user_id == row.id)
        .first()
        is not None
    )
    assert welcome == ["welcome"]


# --------------------------------------------------------------------------- #
# returning user
# --------------------------------------------------------------------------- #
def test_google_returning_user_no_second_welcome(client, db, monkeypatch):
    _configure(monkeypatch)
    welcome = _spy_welcome(monkeypatch)
    old_login = datetime.now(timezone.utc) - timedelta(days=5)
    u = make_user(db, google_id="google-sub-ret", last_login_at=old_login)
    _fake_idinfo(monkeypatch, {"sub": "google-sub-ret", "email": u.email, "email_verified": True})

    r = _post(client)
    assert r.status_code == 200
    assert r.json()["is_new_user"] is False
    assert r.json()["requires_welcome"] is False
    assert welcome == []
    db.refresh(u)
    assert u.last_login_at > old_login
    # A row verified before the column existed stays NULL: a Google login is not
    # its verification moment, so it must not be re-anchored to today.
    assert u.email_verified_at is None


def test_google_returning_user_resumes_unfinished_welcome(client, db, monkeypatch):
    _configure(monkeypatch)
    _spy_welcome(monkeypatch)
    user = make_user(
        db,
        google_id="google-sub-pending",
        onboarding_checklist={
            "signup_welcome": "pending",
            "signup_welcome_requires_connect": True,
        },
    )
    _fake_idinfo(
        monkeypatch,
        {"sub": "google-sub-pending", "email": user.email, "email_verified": True},
    )

    response = _post(client)

    assert response.status_code == 200
    assert response.json()["is_new_user"] is False
    assert response.json()["requires_welcome"] is True


def test_google_returning_user_with_pending_welcome_keeps_its_sign_in_next(
    client, db, monkeypatch
):
    """The sign-in's own ?next, not the one stored at signup, is the
    welcome's exit."""
    _configure(monkeypatch)
    _spy_welcome(monkeypatch)
    user = make_user(
        db,
        google_id="google-sub-next",
        onboarding_checklist={"signup_welcome": "pending", "signup_welcome_next": "/old"},
    )
    _fake_idinfo(
        monkeypatch,
        {"sub": "google-sub-next", "email": user.email, "email_verified": True},
    )

    response = client.post(
        "/api/auth/google",
        json={"token": "id.jwt.token", "next": "/ai-apps/connect?txn=txn-abc"},
    )

    assert response.status_code == 200
    assert response.json()["requires_welcome"] is True
    db.refresh(user)
    assert user.onboarding_checklist["signup_welcome_next"] == "/ai-apps/connect?txn=txn-abc"


# --------------------------------------------------------------------------- #
# link Google to an existing *unverified* password account (pre-hijacking)
# --------------------------------------------------------------------------- #
def test_google_link_discards_unverified_rows_password_and_profile(client, db, monkeypatch):
    """An unverified row is attacker-controlled: registration is open, so anyone can
    pre-register the victim's address. Linking Google auto-verifies the email, which
    would otherwise hand the attacker's chosen password a working login."""
    _configure(monkeypatch)
    _spy_welcome(monkeypatch)
    PW = "ValidPass1!"
    u = make_user(
        db,
        password=PW,
        name="Attacker Chosen",
        avatar_url="https://evil.example/a.png",
        is_email_verified=False,
        onboarding_checklist={
            "signup_welcome": "awaiting_verification",
            "signup_welcome_requires_connect": True,
        },
    )
    _fake_idinfo(
        monkeypatch,
        {
            "sub": "google-sub-link",
            "email": u.email,
            "email_verified": True,
            "name": "Real Owner",
            "picture": "https://lh3.googleusercontent.com/owner",
        },
    )

    r = _post(client)
    assert r.status_code == 200
    assert r.json()["is_new_user"] is False
    assert r.json()["requires_welcome"] is True
    db.refresh(u)
    assert u.google_id == "google-sub-link"
    assert u.is_email_verified is True
    assert u.email_verified_at is not None  # the unverified -> verified transition
    assert u.password_hash is None  # attacker's password dropped
    assert u.name == "Real Owner"  # attacker's display name overwritten
    assert u.avatar_url == "https://lh3.googleusercontent.com/owner"
    assert u.onboarding_checklist["signup_welcome"] == "pending"
    # and that password no longer opens the now-verified account
    assert client.post(
        "/api/auth/login", data={"username": u.email, "password": PW}
    ).status_code == 401


# --------------------------------------------------------------------------- #
# link Google to an existing *verified* password account
# --------------------------------------------------------------------------- #
def test_google_link_preserves_verified_accounts_password(client, db, monkeypatch):
    _configure(monkeypatch)
    _spy_welcome(monkeypatch)
    PW = "ValidPass1!"
    first_verified = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    u = make_user(
        db, password=PW, name="Owner Name", is_email_verified=True,
        email_verified_at=first_verified,
    )
    hash_before = u.password_hash
    _fake_idinfo(
        monkeypatch,
        {"sub": "google-sub-verified", "email": u.email, "email_verified": True, "name": "Owner G"},
    )

    r = _post(client)
    assert r.status_code == 200
    assert r.json()["is_new_user"] is False
    db.refresh(u)
    assert u.google_id == "google-sub-verified"
    assert u.password_hash == hash_before  # password preserved
    assert u.name == "Owner Name"  # own profile fields untouched, blanks only filled
    assert u.email_verified_at == first_verified  # first verification wins
    # the preserved password still logs in
    assert client.post(
        "/api/auth/login", data={"username": u.email, "password": PW}
    ).status_code == 200


def _spy_registration(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(
        auth_svc, "_track_registration", lambda user, method, source=None: calls.append(method)
    )
    return calls


def test_google_link_finishes_a_pending_email_registration_once(client, db, monkeypatch):
    """Google proving the mailbox is the moment an email registration becomes real,
    as a verification click is: user_registered and the welcome letter go out once,
    and the now-useless verification link is cleared."""
    _configure(monkeypatch)
    welcome = _spy_welcome(monkeypatch)
    registered = _spy_registration(monkeypatch)
    u = make_user(
        db,
        password="ValidPass1!",
        is_email_verified=False,
        registration_event_pending=True,
        email_verification_token="pending-link-token",
        email_verification_expires=datetime.now(timezone.utc) + timedelta(hours=20),
    )
    _fake_idinfo(
        monkeypatch,
        {"sub": "google-sub-pending-reg", "email": u.email, "email_verified": True},
    )

    assert _post(client).status_code == 200
    assert registered == ["google"]
    assert welcome == ["welcome"]
    db.refresh(u)
    assert u.registration_event_pending is False
    assert u.email_verification_token is None
    assert u.email_verification_expires is None

    # The next Google sign-in is a returning user: nothing fires again.
    assert _post(client).status_code == 200
    assert registered == ["google"]
    assert welcome == ["welcome"]


def test_google_link_of_a_verified_row_reports_no_registration(client, db, monkeypatch):
    _configure(monkeypatch)
    welcome = _spy_welcome(monkeypatch)
    registered = _spy_registration(monkeypatch)
    u = make_user(db, password="ValidPass1!", is_email_verified=True, registration_event_pending=True)
    _fake_idinfo(
        monkeypatch,
        {"sub": "google-sub-verified-pending", "email": u.email, "email_verified": True},
    )

    assert _post(client).status_code == 200
    assert registered == []
    assert welcome == []


# --------------------------------------------------------------------------- #
# registration closed + unknown email
# --------------------------------------------------------------------------- #
def test_google_unknown_email_blocked_when_registration_closed(client, db, monkeypatch):
    _configure(monkeypatch, registration=False)
    _fake_idinfo(
        monkeypatch,
        {"sub": "google-sub-closed", "email": f"closed-{uuid.uuid4().hex[:8]}@example.com"},
    )
    before = _count_users(db)
    r = _post(client)
    assert r.status_code == 403
    assert _count_users(db) == before


# --------------------------------------------------------------------------- #
# access token whose audience is a foreign client
# --------------------------------------------------------------------------- #
def test_google_access_token_audience_mismatch(client, db, monkeypatch, mock_http):
    _configure(monkeypatch)
    mock_http.get("https://oauth2.googleapis.com/tokeninfo").mock(
        return_value=httpx.Response(200, json={"aud": "some-other-app.apps.googleusercontent.com"})
    )
    userinfo = mock_http.get("https://www.googleapis.com/oauth2/v3/userinfo").mock(
        return_value=httpx.Response(200, json={"sub": "x", "email": "x@example.com"})
    )
    r = _post(client, token="ya29.forged-access-token")
    assert r.status_code == 401
    assert r.json()["detail"] == "Google token audience mismatch"
    assert userinfo.call_count == 0  # never trusted the identity behind the token


# --------------------------------------------------------------------------- #
# server not configured
# --------------------------------------------------------------------------- #
def test_google_unconfigured_client_id_is_500(client, db, monkeypatch):
    _configure(monkeypatch, client_id=None)
    r = _post(client)
    assert r.status_code == 500
    assert "not configured" in r.json()["detail"]


# --------------------------------------------------------------------------- #
# rate limit
# --------------------------------------------------------------------------- #
def test_google_is_rate_limited_at_ten_per_minute(client, db, monkeypatch, rate_limited):
    _configure(monkeypatch)

    def _raise(*a, **kw):
        raise ValueError("bad token")

    monkeypatch.setattr(auth_svc.id_token, "verify_oauth2_token", _raise)
    headers = {"X-Real-IP": f"ip-{uuid.uuid4().hex}"}
    codes = [
        client.post("/api/auth/google", json={"token": "id.jwt"}, headers=headers).status_code
        for _ in range(11)
    ]
    assert 429 not in codes[:10]
    assert codes[10] == 429


# --------------------------------------------------------------------------- #
# idinfo without `sub` must not authenticate an unrelated password user
# --------------------------------------------------------------------------- #
def test_google_missing_sub_must_not_authenticate_a_stranger(client, db, monkeypatch):
    _configure(monkeypatch)
    make_user(db, password="ValidPass1!")  # a password-only account, google_id NULL
    _fake_idinfo(monkeypatch, {"email": f"attacker-{uuid.uuid4().hex[:8]}@example.com"})  # no sub
    r = _post(client)
    assert r.status_code == 401


# --------------------------------------------------------------------------- #
# an unverified Google email must not link to someone's password account
# --------------------------------------------------------------------------- #
def test_google_unverified_email_must_not_take_over_password_account(client, db, monkeypatch):
    _configure(monkeypatch)
    victim = make_user(db, password="ValidPass1!", is_email_verified=True)
    _fake_idinfo(
        monkeypatch,
        {"sub": "attacker-sub", "email": victim.email, "email_verified": False},
    )
    r = _post(client)
    assert r.status_code == 401


# --------------------------------------------------------------------------- #
# The ID-token branch fetches Google's certificates before it reads the token
# --------------------------------------------------------------------------- #
def test_google_id_token_is_verified_off_the_event_loop(client, db, monkeypatch):
    _configure(monkeypatch)
    on_loop = []

    def verify(token, request, audience):
        try:
            asyncio.get_running_loop()
            on_loop.append(True)
        except RuntimeError:
            on_loop.append(False)
        assert (request.keywords, audience) == ({"timeout": 10}, CLIENT_ID)
        raise ValueError("Wrong number of segments")

    monkeypatch.setattr(auth_svc.id_token, "verify_oauth2_token", verify)
    assert _post(client, token="x").status_code == 401
    assert on_loop == [False]


def test_google_outage_on_the_id_token_branch_is_a_401_and_an_alarm(client, db, monkeypatch, caplog):
    _configure(monkeypatch)
    refused = []
    monkeypatch.setattr(auth_svc.signup_refusals, "google_login_refused", refused.append)

    def verify(*_a, **_kw):
        raise TransportError("Could not fetch certificates")

    monkeypatch.setattr(auth_svc.id_token, "verify_oauth2_token", verify)
    with caplog.at_level("ERROR"):
        assert _post(client).status_code == 401
    assert [getattr(r, "failure_kind", None) for r in caplog.records].count("google_tokeninfo_failed") == 1
    assert refused == []  # an outage of Google's is no bad token
