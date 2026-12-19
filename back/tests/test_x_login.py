"""Sign in / sign up with X — `POST /api/auth/x/callback` and `/complete-signup`.

Like Google sign-in, this is an account-creation surface driven by a third-party
credential, so the interesting cases are the ones where identity resolution can
go wrong: linking to the wrong row, creating a duplicate, or accepting a typed
address that belongs to someone else.

The X round trip is faked at `exchange_x_login_code` — the token POST and its
PKCE handling are already pinned by `test_x_oauth2_pkce.py`, and re-mocking them
here would test respx, not this module.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

import app.api.routes.auth_x as auth_x_routes
import app.services.x_login as x_login
from app.config import settings
from app.models.user import User
from app.utils.security import emailed_token_digest
from tests.factories import auth_headers, make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)


def _profile(**over) -> dict:
    return {
        "id": over.pop("id", "x-user-1"),
        "username": over.pop("username", "janet"),
        "name": over.pop("name", "Janet P"),
        "profile_image_url": over.pop(
            "profile_image_url", "https://pbs.twimg.com/pic_normal.jpg"
        ),
        "description": over.pop("description", "bio"),
        **over,
    }


def _exchanged(profile: dict, **over) -> dict:
    return {
        "access_token": "x-access",
        "refresh_token": "x-refresh",
        "expires_in": 7200,
        "profile": profile,
        "next": over.pop("next", None),
        "visitor_id": over.pop("visitor_id", None),
        "source": over.pop("source", None),
        **over,
    }


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    """Keep every test off the network and off the connector write path.

    `attach_x_connection` is stubbed on the ROUTE module, not on `x_login`: the
    route does `from ... import attach_x_connection`, so its global is a separate
    binding and patching the service module would silently do nothing — letting
    the real connector run, X reads and all, inside an auth test.
    """
    monkeypatch.setattr(settings, "registration_enabled", True)
    monkeypatch.setattr(
        "app.api.routes.auth_x.attach_x_connection", lambda *a, **kw: None
    )

    async def _noop_verification(db, user, token):
        return None

    monkeypatch.setattr(
        "app.services.lifecycle_emails.welcome.queue_welcome_letter", lambda user: None
    )
    monkeypatch.setattr(x_login, "_send_x_verification_email", _noop_verification)


def _fake_exchange(monkeypatch, payload: dict):
    async def _exchange(code: str, state: str) -> dict:
        return payload

    monkeypatch.setattr(
        "app.api.routes.auth_x.exchange_x_login_code", _exchange
    )


def _callback(client):
    client.cookies.set(
        auth_x_routes._state_cookie_name("s"), "s", path="/api/auth/x"
    )
    return client.post("/api/auth/x/callback", json={"code": "c", "state": "s"})


# --------------------------------------------------------------------------- #
# New user, X supplied a confirmed email
# --------------------------------------------------------------------------- #
def test_confirmed_email_creates_a_verified_user_pending_the_wizard(
    client, db, monkeypatch, fake_redis
):
    email = f"xnew-{uuid.uuid4().hex[:8]}@example.com"
    _fake_exchange(
        monkeypatch,
        _exchanged(
            _profile(confirmed_email=email),
            source="audit",
            next="/profile-audit",
        ),
    )

    r = _callback(client)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "authenticated"
    assert body["is_new_user"] is True
    assert body["requires_welcome"] is True
    assert body["access_token"]

    row = db.query(User).filter(User.x_user_id == "x-user-1").first()
    assert row is not None
    assert row.email == email
    # X vouched for the address, so no verification round trip — same rule as Google.
    assert row.is_email_verified is True
    assert row.email_verified_at is not None  # Anchor, stamped in the insert
    assert row.registration_event_pending is False
    assert row.password_hash is None
    assert row.x_username == "janet"
    assert row.signup_source == "audit"
    # The wizard gate. Nothing else may set it.
    assert row.onboarding_checklist == {
        "signup_welcome": "pending",
        "signup_welcome_requires_connect": False,
        "signup_welcome_next": "/profile-audit",
    }

    from app.models.email_notification_preferences import EmailNotificationPreferences

    assert (
        db.query(EmailNotificationPreferences)
        .filter(EmailNotificationPreferences.user_id == row.id)
        .first()
        is not None
    )


def test_an_x_signup_before_a_plan_gets_no_channel_and_no_alarm(
    db, monkeypatch, caplog
):
    """Every new account is in view mode until its trial: not a warning, not a crash."""
    import logging

    from app.services.access import SubscriptionRequired
    from app.services.x_login_connection import attach_x_connection

    def _gated(*a, **kw):
        raise SubscriptionRequired()

    monkeypatch.setattr("app.services.x_connector.upsert_x_connection", _gated)

    user = make_user(db)
    with caplog.at_level(logging.WARNING, logger="app.services.x_login_connection"):
        assert attach_x_connection(db, user, {}, None) is None

    records = [r for r in caplog.records if r.name == "app.services.x_login_connection"]
    assert records == []


def test_healthy_connection_login_refreshes_tokens_without_restarting_analysis(
    db, monkeypatch
):
    """A healthy reconnect is tokens + profile, and nothing else, on EVERY path.

    There is no `analyze_healthy_existing` switch any more: sign-in and a manual
    reconnect both land here. `processing_status` must be left exactly where it
    was — flipping it to "processing" is what made the accounts card show
    "Learning your voice" for a plain sign-in — and no fetch and no run row
    may be created. The profile IS refreshed: the token
    exchange already paid for `GET /2/users/me`.
    """
    from fastapi import BackgroundTasks

    from app.models.social_connection import SocialConnection
    from app.services.x_connector import upsert_x_connection

    user = make_user(db, x_user_id="x-user-1")
    connection = SocialConnection(
        user_id=user.id,
        platform="x",
        platform_user_id="x-user-1",
        platform_username="janet",
        access_token="old-access",
        refresh_token="old-refresh",
        token_status="valid",
        auth_version="oauth2",
        processing_status="completed",
        posts_fetched_count=20,
    )
    db.add(connection)
    db.commit()
    background_tasks = BackgroundTasks()

    result = upsert_x_connection(
        db, user.id, _exchanged(_profile()), background_tasks
    )

    assert result.id == connection.id
    assert result.processing_status == "completed"
    assert result.processing_stage is None
    assert result.posts_fetched_count == 20
    # Only the sibling-grant probe; no ingestion.
    assert [t.func.__name__ for t in background_tasks.tasks] == ["probe_x_sibling_grants"]
    # Tokens and profile ARE refreshed — that is the whole point of the path.
    assert result.access_token == "x-access"
    assert result.profile_refreshed_at is not None


def test_failed_connection_login_restarts_its_analysis(db):
    from fastapi import BackgroundTasks

    from app.models.social_connection import SocialConnection
    from app.services.x_connector import upsert_x_connection

    user = make_user(db, x_user_id="x-user-1")
    connection = SocialConnection(
        user_id=user.id,
        platform="x",
        platform_user_id="x-user-1",
        platform_username="janet",
        access_token="old-access",
        refresh_token="old-refresh",
        token_status="valid",
        auth_version="oauth2",
        processing_status="error",
    )
    db.add(connection)
    db.commit()
    background_tasks = BackgroundTasks()

    result = upsert_x_connection(
        db, user.id, _exchanged(_profile()), background_tasks
    )

    assert result.processing_status == "processing"
    assert [t.func.__name__ for t in background_tasks.tasks] == [
        "run_connect_ingestion_task", "probe_x_sibling_grants",
    ]


# --------------------------------------------------------------------------- #
# Returning user
# --------------------------------------------------------------------------- #
def test_known_x_id_signs_in_without_a_second_account_or_wizard(
    client, db, monkeypatch, fake_redis
):
    old_login = datetime.now(timezone.utc) - timedelta(days=5)
    u = make_user(db, x_user_id="x-user-1", last_login_at=old_login)
    before = db.query(User).count()
    _fake_exchange(monkeypatch, _exchanged(_profile(confirmed_email=u.email)))

    r = _callback(client)
    assert r.status_code == 200
    assert r.json()["is_new_user"] is False
    assert db.query(User).count() == before

    db.refresh(u)
    assert u.last_login_at > old_login
    # A sign-in must never re-arm the post-signup wizard.
    assert (u.onboarding_checklist or {}).get("x_welcome") is None


@pytest.mark.parametrize("blocked_status", ["banned", "suspended"])
def test_blocked_user_sign_in_does_not_touch_the_x_connection(
    blocked_status, client, db, monkeypatch, fake_redis
):
    u = make_user(db, x_user_id="x-user-1", status=blocked_status)
    attached = False

    def _attach(*args, **kwargs):
        nonlocal attached
        attached = True

    monkeypatch.setattr(auth_x_routes, "attach_x_connection", _attach)
    _fake_exchange(monkeypatch, _exchanged(_profile(confirmed_email=u.email)))

    assert _callback(client).status_code == 200
    assert attached is False


def test_next_path_survives_the_round_trip(client, db, monkeypatch, fake_redis):
    make_user(db, x_user_id="x-user-1")
    _fake_exchange(
        monkeypatch, _exchanged(_profile(), next="/profile-audit")
    )

    assert _callback(client).json()["next"] == "/profile-audit"


def test_pending_welcome_sign_in_carries_its_next_to_the_welcome_exit(
    client, db, monkeypatch, fake_redis
):
    """Grok's connect signed an existing pending-welcome user in with X;
    /welcome then exited to the exit stored at signup and lost the connect."""
    u = make_user(
        db, x_user_id="x-user-1", onboarding_checklist={"signup_welcome": "pending"}
    )
    _fake_exchange(
        monkeypatch, _exchanged(_profile(), next="/ai-apps/connect?txn=txn-abc")
    )

    r = _callback(client)

    assert r.json()["requires_welcome"] is True
    db.refresh(u)
    assert u.onboarding_checklist["signup_welcome_next"] == "/ai-apps/connect?txn=txn-abc"


# --------------------------------------------------------------------------- #
# Linking by confirmed email
# --------------------------------------------------------------------------- #
def test_confirmed_email_links_a_verified_account_without_touching_its_password(
    client, db, monkeypatch, fake_redis
):
    first_verified = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    u = make_user(
        db, password="Str0ng!passw0rd", is_email_verified=True, name="Real Name",
        email_verified_at=first_verified,
    )
    original_hash = u.password_hash
    _fake_exchange(monkeypatch, _exchanged(_profile(confirmed_email=u.email)))

    r = _callback(client)
    assert r.status_code == 200
    assert r.json()["is_new_user"] is False

    db.refresh(u)
    assert u.x_user_id == "x-user-1"
    assert u.password_hash == original_hash
    # An owner-proven row keeps what its owner wrote.
    assert u.name == "Real Name"
    assert (u.onboarding_checklist or {}).get("x_welcome") is None
    assert u.email_verified_at == first_verified  # first verification wins


def test_linking_an_unverified_row_drops_its_attacker_controlled_password(
    client, db, monkeypatch, fake_redis
):
    """Pre-hijacking guard, mirroring `authenticate_google`.

    Registration is open, so anyone can register the victim's address, never
    verify it, and sit on a row carrying a password of their choosing. Linking
    flips is_email_verified to True, which is the only thing keeping that
    password out — so the row's contents must be treated as untrusted.
    """
    u = make_user(
        db,
        password="Attacker!123",
        is_email_verified=False,
        name="Attacker Chosen",
        email_verification_token="stale-token",
        email_verification_expires=datetime.now(timezone.utc) + timedelta(hours=1),
        registration_event_pending=True,
    )
    _fake_exchange(monkeypatch, _exchanged(_profile(confirmed_email=u.email)))

    assert _callback(client).status_code == 200

    db.refresh(u)
    assert u.password_hash is None
    assert u.is_email_verified is True
    assert u.email_verified_at is not None  # X proved the mailbox: the transition
    assert u.name == "Janet P"
    assert u.email_verification_token is None
    assert u.email_verification_expires is None
    assert u.registration_event_pending is False


def test_second_confirmed_x_identity_does_not_replace_the_primary_one(
    client, db, monkeypatch, fake_redis
):
    u = make_user(
        db,
        x_user_id="primary-x-id",
        x_username="primary",
        is_email_verified=True,
    )
    _fake_exchange(
        monkeypatch,
        _exchanged(_profile(id="secondary-x-id", confirmed_email=u.email)),
    )

    assert _callback(client).status_code == 200
    db.refresh(u)
    assert u.x_user_id == "primary-x-id"
    assert u.x_username == "primary"
    # A legacy verified row (NULL anchor) is not re-anchored by a later X login.
    assert u.email_verified_at is None


# --------------------------------------------------------------------------- #
# No email from X — the held signup
# --------------------------------------------------------------------------- #
def test_missing_email_creates_no_user_and_returns_a_ticket(
    client, db, monkeypatch, fake_redis
):
    before = db.query(User).count()
    _fake_exchange(monkeypatch, _exchanged(_profile()))

    r = _callback(client)
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "email_required"
    assert body["ticket"]
    assert body["x_username"] == "janet"
    assert body["access_token"] is None
    # The whole point of the ticket: nothing is written until we have an address.
    assert db.query(User).count() == before


def test_complete_signup_creates_an_unverified_user_and_signs_in(
    client, db, monkeypatch, fake_redis
):
    _fake_exchange(monkeypatch, _exchanged(_profile()))
    ticket = _callback(client).json()["ticket"]
    email = f"xticket-{uuid.uuid4().hex[:8]}@example.com"

    r = client.post(
        "/api/auth/x/complete-signup", json={"ticket": ticket, "email": email}
    )
    assert r.status_code == 200, r.text
    assert r.json()["is_new_user"] is True
    assert r.json()["access_token"]
    assert r.json()["requires_email_verification"] is True

    row = db.query(User).filter(User.email == email).first()
    assert row is not None
    assert row.x_user_id == "x-user-1"
    # Nobody vouched for this address, so it goes in unverified and the
    # user_registered event waits for the verification click.
    assert row.is_email_verified is False
    assert row.email_verified_at is None  # unverified X signup: no anchor yet
    assert row.registration_event_pending is True
    assert row.onboarding_checklist == {
        "signup_welcome": "awaiting_verification",
        "signup_welcome_requires_connect": False,
    }

    # The row keeps only the token's digest; the letter carries the raw one,
    # so the test sets a raw token it knows.
    assert row.email_verification_token
    row.email_verification_token = emailed_token_digest("x-signup-raw-token")
    db.commit()
    # The address was typed by whoever holds this X account, and may be someone else's: the letter's link
    # confirms it only where that X account is signed in, never for whoever opens it.
    refused = client.get("/api/auth/verify-email/x-signup-raw-token")
    assert (refused.status_code, refused.json()["code"]) == (403, "sign_in_to_confirm")
    db.refresh(row)
    assert row.is_email_verified is False and row.x_user_id == "x-user-1"
    verified = client.get(
        "/api/auth/verify-email/x-signup-raw-token", headers={"Authorization": f"Bearer {r.json()['access_token']}"},
    )
    assert verified.status_code == 200
    db.refresh(row)
    assert row.is_email_verified is True
    assert row.email_verified_at is not None  # the verification click anchors it
    assert row.onboarding_checklist == {
        "signup_welcome": "pending",
        "signup_welcome_requires_connect": False,
    }
    assert verified.json()["requires_welcome"] is True


def test_complete_signup_refuses_an_email_that_already_has_an_account(
    client, db, monkeypatch, fake_redis
):
    """Never link on a typed address — that would be the takeover."""
    victim = make_user(db, is_email_verified=True)
    _fake_exchange(monkeypatch, _exchanged(_profile()))
    ticket = _callback(client).json()["ticket"]

    r = client.post(
        "/api/auth/x/complete-signup", json={"ticket": ticket, "email": victim.email}
    )
    assert r.status_code == 409
    db.refresh(victim)
    assert victim.x_user_id is None

    # The refusal must not burn the ticket: the user corrects the address in
    # the same form, without restarting the whole X consent.
    retry_email = f"corrected-{uuid.uuid4().hex[:8]}@example.com"
    retry = client.post(
        "/api/auth/x/complete-signup",
        json={"ticket": ticket, "email": retry_email},
    )
    assert retry.status_code == 200, retry.text
    assert retry.json()["is_new_user"] is True


def test_signup_ticket_is_single_use(client, db, monkeypatch, fake_redis):
    _fake_exchange(monkeypatch, _exchanged(_profile()))
    ticket = _callback(client).json()["ticket"]
    payload = {"ticket": ticket, "email": f"once-{uuid.uuid4().hex[:8]}@example.com"}

    assert client.post("/api/auth/x/complete-signup", json=payload).status_code == 200
    second = client.post(
        "/api/auth/x/complete-signup",
        json={**payload, "email": f"twice-{uuid.uuid4().hex[:8]}@example.com"},
    )
    assert second.status_code == 400


# --------------------------------------------------------------------------- #
# Guards
# --------------------------------------------------------------------------- #
def test_registration_closed_blocks_new_users_but_not_sign_in(
    client, db, monkeypatch, fake_redis
):
    monkeypatch.setattr(settings, "registration_enabled", False)
    _fake_exchange(
        monkeypatch,
        _exchanged(_profile(confirmed_email=f"closed-{uuid.uuid4().hex[:8]}@example.com")),
    )
    assert _callback(client).status_code == 403

    existing = make_user(db, x_user_id="x-user-1")
    _fake_exchange(monkeypatch, _exchanged(_profile(confirmed_email=existing.email)))
    assert _callback(client).status_code == 200


def test_profile_without_an_id_is_refused(client, db, monkeypatch, fake_redis):
    """Without this guard the lookup becomes ``x_user_id IS NULL`` and matches
    the first account that has no X identity — a stranger's."""
    make_user(db)
    _fake_exchange(monkeypatch, _exchanged({"username": "janet", "name": "V"}))
    assert _callback(client).status_code == 400


def test_callback_requires_the_browser_that_started_the_flow(
    client, monkeypatch, fake_redis
):
    called = False

    async def _exchange(code: str, state: str) -> dict:
        nonlocal called
        called = True
        return _exchanged(_profile())

    monkeypatch.setattr(auth_x_routes, "exchange_x_login_code", _exchange)
    r = client.post("/api/auth/x/callback", json={"code": "c", "state": "unbound"})

    assert r.status_code == 400
    assert called is False


def test_auth_url_drops_unsafe_next_and_bounds_funnel_fields(
    client, monkeypatch, fake_redis
):
    captured = {}

    def _auth_url(**kwargs):
        captured.update(kwargs)
        return {"auth_url": "https://x.com/oauth", "state": "safe-state"}

    monkeypatch.setattr(auth_x_routes, "get_x_login_auth_url", _auth_url)
    r = client.get(
        "/api/auth/x/auth-url",
        params={"next": "javascript:alert(1)", "visitor_id": "v", "ref": "shield"},
    )

    assert r.status_code == 200
    assert captured["next_path"] is None
    assert auth_x_routes._state_cookie_name("safe-state") in r.headers["set-cookie"]

    too_long = client.get("/api/auth/x/auth-url", params={"ref": "x" * 65})
    assert too_long.status_code == 422


# --------------------------------------------------------------------------- #
# Wizard gate
# --------------------------------------------------------------------------- #
def test_welcome_done_clears_the_gate_and_keeps_other_flags(db):
    from app.models.social_connection import SocialConnection

    u = make_user(
        db, onboarding_checklist={"x_welcome": "pending", "popover_shown": True}
    )
    db.add(SocialConnection(user_id=u.id, platform="x", platform_user_id="x-1"))
    db.flush()
    x_login.mark_x_welcome_done(db, u)
    db.refresh(u)
    assert u.onboarding_checklist == {
        "signup_welcome": "done",
        "x_welcome": "done",
        "popover_shown": True,
    }


def test_welcome_done_route_does_not_require_a_social_connection(client, db):
    """``signup_welcome_requires_connect`` arms the wizard's connect step; it is
    not an API gate. The wizard lets users skip connect straight to the plan
    step, so a writable account finishes with zero connections and connects
    later on /accounts. The subscription gate that *does* apply lives in
    ``test_signup_welcome_subscription_gate.py``."""
    user = make_user(
        db,
        onboarding_checklist={
            "signup_welcome": "pending",
            "signup_welcome_requires_connect": True,
        },
    )
    headers = auth_headers(user)

    completed = client.post("/api/auth/welcome-done", headers=headers)
    assert completed.status_code == 200
    db.refresh(user)
    assert user.onboarding_checklist["signup_welcome"] == "done"
