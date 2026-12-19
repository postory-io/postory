""""Continue with X" on an X account that is only another
user's connection signs nobody in.

A Google/email user who connected X has ``users.x_user_id`` NULL, so the old
lookup missed them and created a second Postory account (or issued an email
ticket for one), which then hit 409 on Connect X. Now sign-in refuses with
``x_connected_elsewhere`` and a hint of how the owner signs in; only X vouching
for the owner's own address links, as before. The connect 409 carries the same
hint.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

import app.api.routes.auth_x as auth_x_routes
from app.config import settings
from app.models.user import User
from app.services import oauth_attempts
from app.services.social_account_ownership import claim_social_account
from tests.factories import make_connection, make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

X_ID = "x-owned-1"


def _profile(**over) -> dict:
    return {
        "id": X_ID,
        "username": "agencyhandle",
        "name": "Agency Handle",
        "profile_image_url": None,
        **over,
    }


def _exchanged(profile: dict) -> dict:
    return {
        "access_token": "x-access",
        "refresh_token": "x-refresh",
        "expires_in": 7200,
        "profile": profile,
        "next": None,
        "visitor_id": None,
        "source": None,
    }


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    monkeypatch.setattr(settings, "registration_enabled", True)
    monkeypatch.setattr(
        "app.api.routes.auth_x.attach_x_connection", lambda *a, **kw: None
    )

    async def _noop(*a, **kw):
        return None

    monkeypatch.setattr("app.services.lifecycle_emails.welcome.queue_welcome_letter", lambda user: None)
    monkeypatch.setattr("app.services.x_login._send_x_verification_email", _noop)


@pytest.fixture()
def events(monkeypatch):
    got: list[dict] = []
    monkeypatch.setattr(
        "app.services.oauth_attempts.analytics_capture", lambda **kw: got.append(kw)
    )
    return got


def _fake_exchange(monkeypatch, payload: dict):
    async def _exchange(code: str, state: str) -> dict:
        # What consume_state does for a real state: record the attempt.
        oauth_attempts.take_from_state({"attempt_id": "att-1", "flow": "login"})
        return payload

    monkeypatch.setattr("app.api.routes.auth_x.exchange_x_login_code", _exchange)


def _callback(client):
    client.cookies.set(auth_x_routes._state_cookie_name("s"), "s", path="/api/auth/x")
    return client.post("/api/auth/x/callback", json={"code": "c", "state": "s"})


def _owner(db, **over) -> User:
    owner = make_user(
        db,
        email=over.pop("email", f"janet-{uuid.uuid4().hex[:6]}@example.com"),
        is_test_user=False,
        **over,
    )
    make_connection(db, owner, platform="x", platform_user_id=X_ID)
    return owner


def _masked(email: str) -> str:
    return f"{email[0]}•••@{email.split('@')[1]}"


def test_other_confirmed_email_is_refused_with_the_owners_hint(
    client, db, monkeypatch, fake_redis
):
    owner = _owner(db, google_id="g-1")
    before = db.query(User).count()
    _fake_exchange(monkeypatch, _exchanged(_profile(confirmed_email="x@other.com")))

    r = _callback(client)

    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["code"] == "x_connected_elsewhere"
    assert detail["owner_hint"] == {"method": "google", "email_masked": _masked(owner.email)}
    assert db.query(User).count() == before
    db.refresh(owner)
    assert owner.x_user_id is None


def test_no_confirmed_email_issues_no_ticket(client, db, monkeypatch, fake_redis):
    owner = _owner(db)  # factory password: an email sign-in
    before = db.query(User).count()
    _fake_exchange(monkeypatch, _exchanged(_profile()))

    r = _callback(client)

    assert r.status_code == 409, r.text
    body = r.json()
    assert "ticket" not in body
    assert body["detail"]["owner_hint"] == {
        "method": "email",
        "email_masked": _masked(owner.email),
    }
    assert db.query(User).count() == before


def test_refusal_is_captured_as_connected_elsewhere(
    client, db, monkeypatch, fake_redis, events
):
    _owner(db, google_id="g-2")
    _fake_exchange(monkeypatch, _exchanged(_profile()))

    assert _callback(client).status_code == 409

    failed = [e for e in events if e["event"] == "oauth_attempt_failed"]
    assert len(failed) == 1
    assert failed[0]["distinct_id"] == "att-1"
    props = failed[0]["properties"]
    assert props["reason"] == "connected_elsewhere"
    assert props["platform"] == "x"
    assert props["flow"] == "login"
    assert props["attempt_id"] == "att-1"
    assert not [e for e in events if e["event"] == "oauth_attempt_completed"]


def test_owners_own_confirmed_email_links_as_before(client, db, monkeypatch, fake_redis):
    owner = _owner(db, email=f"Owner-{uuid.uuid4().hex[:6]}@example.com")
    before = db.query(User).count()
    _fake_exchange(
        monkeypatch, _exchanged(_profile(confirmed_email=owner.email.upper()))
    )

    r = _callback(client)

    assert r.status_code == 200, r.text
    assert r.json()["is_new_user"] is False
    assert db.query(User).count() == before
    db.refresh(owner)
    assert owner.x_user_id == X_ID


def test_unowned_x_account_still_signs_up(client, db, monkeypatch, fake_redis):
    _owner(db)  # owns X_ID, not this one
    email = f"fresh-{uuid.uuid4().hex[:6]}@example.com"
    _fake_exchange(
        monkeypatch, _exchanged(_profile(id="x-fresh-9", confirmed_email=email))
    )

    r = _callback(client)

    assert r.status_code == 200, r.text
    assert r.json()["is_new_user"] is True
    assert db.query(User).filter(User.x_user_id == "x-fresh-9").count() == 1


def test_an_exempt_owner_does_not_block_sign_up(client, db, monkeypatch, fake_redis):
    staff = make_user(db, is_test_user=True)  # Postory-owned: claims no ownership
    make_connection(db, staff, platform="x", platform_user_id=X_ID)
    email = f"real-{uuid.uuid4().hex[:6]}@example.com"
    _fake_exchange(monkeypatch, _exchanged(_profile(confirmed_email=email)))

    r = _callback(client)

    assert r.status_code == 200, r.text
    assert r.json()["is_new_user"] is True


def test_complete_signup_refuses_a_ticket_for_a_connected_elsewhere_x_id(
    client, db, monkeypatch, fake_redis
):
    # The ticket was issued before the X account was another user's connection
    # (or before this guard shipped).
    _fake_exchange(monkeypatch, _exchanged(_profile()))
    ticket = _callback(client).json()["ticket"]
    owner = _owner(db, google_id="g-3")
    before = db.query(User).count()

    r = client.post(
        "/api/auth/x/complete-signup",
        json={"ticket": ticket, "email": f"typed-{uuid.uuid4().hex[:6]}@example.com"},
    )

    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "x_connected_elsewhere"
    assert r.json()["detail"]["owner_hint"]["email_masked"] == _masked(owner.email)
    assert db.query(User).count() == before


def test_connect_conflict_carries_the_owner_hint(db):
    owner = _owner(db, google_id="g-4")
    other = make_user(db, is_test_user=False, email=f"o-{uuid.uuid4().hex[:6]}@example.com")
    db.commit()

    with pytest.raises(HTTPException) as exc:
        claim_social_account(db, user_id=other.id, platform="x", platform_user_id=X_ID)

    assert exc.value.status_code == 409
    assert exc.value.detail["code"] == "social_account_already_connected"
    assert exc.value.detail["owner_hint"] == {
        "method": "google",
        "email_masked": _masked(owner.email),
    }


# The owner made its account by Sign in with X with this very X
# account; "a different X account" was false for it.


def _x_login_owner(db, x_user_id: str) -> User:
    owner = _owner(db, x_user_id=x_user_id)
    owner.password_hash = None
    return owner


def _connect_conflict_hint(db) -> dict:
    other = make_user(db, is_test_user=False, email=f"o-{uuid.uuid4().hex[:6]}@example.com")
    db.commit()
    with pytest.raises(HTTPException) as exc:
        claim_social_account(db, user_id=other.id, platform="x", platform_user_id=X_ID)
    assert exc.value.detail["code"] == "social_account_already_connected"
    return exc.value.detail["owner_hint"]


def test_connect_conflict_names_an_owner_signing_in_with_this_same_x_account(db):
    owner = _x_login_owner(db, X_ID)

    assert _connect_conflict_hint(db) == {
        "method": "x_same",
        "email_masked": _masked(owner.email),
    }


def test_connect_conflict_keeps_x_for_an_owner_signing_in_with_another_x_account(db):
    owner = _x_login_owner(db, "x-other-login")

    assert _connect_conflict_hint(db) == {
        "method": "x",
        "email_masked": _masked(owner.email),
    }


def test_connect_conflict_keeps_google_before_the_same_x_account(db):
    _owner(db, x_user_id=X_ID, google_id="g-111")

    assert _connect_conflict_hint(db)["method"] == "google"


# A duplicate made before holds ``x_user_id`` = X_ID
# but no connection of its own, while another user owns the X connection.


def _duplicate(db, **over) -> User:
    return make_user(
        db,
        email=over.pop("email", f"dup-{uuid.uuid4().hex[:6]}@example.com"),
        is_test_user=False,
        x_user_id=X_ID,
        **over,
    )


def test_legacy_duplicate_without_connections_is_refused(
    client, db, monkeypatch, fake_redis, events
):
    owner = _owner(db, google_id="g-5")
    dup = _duplicate(db)
    db.commit()
    _fake_exchange(monkeypatch, _exchanged(_profile()))

    r = _callback(client)

    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["code"] == "x_connected_elsewhere"
    assert detail["owner_hint"] == {"method": "google", "email_masked": _masked(owner.email)}
    assert "access_token" not in r.cookies
    failed = [e for e in events if e["event"] == "oauth_attempt_failed"]
    assert [e["properties"]["reason"] for e in failed] == ["connected_elsewhere"]
    db.refresh(dup)
    assert dup.last_login_at is None


def test_user_with_its_own_connection_still_signs_in(client, db, monkeypatch, fake_redis):
    _owner(db, google_id="g-6")
    dup = _duplicate(db)
    make_connection(db, dup, platform="x", platform_user_id="x-own-2")
    db.commit()
    _fake_exchange(monkeypatch, _exchanged(_profile()))

    r = _callback(client)

    assert r.status_code == 200, r.text
    assert r.json()["is_new_user"] is False
    db.refresh(dup)
    assert dup.last_login_at is not None


def test_the_owner_itself_signs_in(client, db, monkeypatch, fake_redis):
    owner = _owner(db, x_user_id=X_ID)
    db.commit()
    _fake_exchange(monkeypatch, _exchanged(_profile()))

    r = _callback(client)

    assert r.status_code == 200, r.text
    assert r.json()["is_new_user"] is False
    db.refresh(owner)
    assert owner.last_login_at is not None


def test_duplicate_passes_when_x_vouches_for_the_owners_email(
    client, db, monkeypatch, fake_redis
):
    owner = _owner(db, google_id="g-7")
    dup = _duplicate(db)
    db.commit()
    _fake_exchange(
        monkeypatch, _exchanged(_profile(confirmed_email=owner.email.upper()))
    )

    r = _callback(client)

    assert r.status_code == 200, r.text
    db.refresh(dup)
    assert dup.last_login_at is not None
