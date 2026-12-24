"""Auth routes over the real app + real DB session (`client`).

These pin the behaviour the enumerative §94 sweeps cannot express: the full
register→verify→login handshake, the deliberate design choices (a banned account still
gets a login token, a reset does not revoke a live session), the error strings the
frontend switches on, and the three auth rate limits actually firing. Outbound
email/Analytics are faked at the module boundary; the token that only ever leaves the
server by email is captured from the mocked sender.

`settings.registration_enabled` defaults to False in the test env, so every register /
google-signup path that must succeed flips it on explicitly — a test that forgets would
get a 403 and prove nothing.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest

from app.config import settings
from app.utils.security import create_access_token, emailed_token_digest
from tests.factories import auth_headers, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401 - registers the fixture

PW = "ValidPass1!"
NEW_PW = "NewValidPass2@"


def _open_registration(monkeypatch):
    monkeypatch.setattr(settings, "registration_enabled", True)


def _capture_token(monkeypatch, dotted):
    """Replace an async email sender with a spy that records (email, token)."""
    calls: list[tuple] = []

    async def _spy(email, token, *a, **kw):
        calls.append((email, token))

    monkeypatch.setattr(dotted, _spy)
    return calls


def _mute_welcome(monkeypatch):
    """The verify-email route queues the `welcome` letter."""
    monkeypatch.setattr("app.services.lifecycle_emails.welcome.queue_welcome_letter", lambda user: None)


def _user_count(db) -> int:
    from app.models.user import User

    return db.query(User).count()


# --------------------------------------------------------------------------- #
# registration status mirrors the setting
# --------------------------------------------------------------------------- #
def test_registration_status_mirrors_the_setting(client, monkeypatch):
    monkeypatch.setattr(settings, "registration_enabled", True)
    assert client.get("/api/auth/registration-status").json() == {
        "registration_enabled": True, "owner_code_required": False}
    monkeypatch.setattr(settings, "registration_enabled", False)
    assert client.get("/api/auth/registration-status").json() == {
        "registration_enabled": False, "owner_code_required": False}


# --------------------------------------------------------------------------- #
# Secure browser handoff — escape social-app WebViews without copying a JWT
# --------------------------------------------------------------------------- #
def test_browser_handoff_is_short_lived_single_use_and_restores_the_same_user(
    client, user, as_user, fake_redis
):
    created = client.post(
        "/api/auth/browser-handoff",
        headers=as_user,
        json={"surface": "accounts", "platform": "x"},
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["expires_in"] == 600
    assert body["destination"] == "/accounts?connect=x"
    assert body["handoff_token"]

    ticket_keys = list(fake_redis.scan_iter("auth:browser-handoff:*"))
    assert len(ticket_keys) == 1
    assert 0 < fake_redis.ttl(ticket_keys[0]) <= 600

    exchanged = client.post(
        "/api/auth/browser-handoff/exchange",
        json={"ticket": body["handoff_token"], "confirm_switch": True},
    )
    assert exchanged.status_code == 200, exchanged.text
    result = exchanged.json()
    assert result["destination"] == "/accounts?connect=x"
    me = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {result['access_token']}"},
    )
    assert me.status_code == 200
    assert me.json()["id"] == str(user.id)

    replay = client.post(
        "/api/auth/browser-handoff/exchange",
        json={"ticket": body["handoff_token"], "confirm_switch": True},
    )
    assert replay.status_code == 400
    assert replay.json()["detail"].startswith("This secure browser link is invalid")


@pytest.mark.parametrize("surface", ["welcome", "accounts"])
@pytest.mark.parametrize("platform", ["x", "threads", "bluesky", "linkedin", "instagram", "facebook", "youtube", "pinterest"])
def test_every_browser_handoff_issued_can_be_redeemed(client, as_user, fake_redis, surface, platform):
    """Every destination a ticket can be issued for can be redeemed."""
    created = client.post(
        "/api/auth/browser-handoff", headers=as_user, json={"surface": surface, "platform": platform}
    )
    assert created.status_code == 200, created.text
    exchanged = client.post(
        "/api/auth/browser-handoff/exchange",
        json={"ticket": created.json()["handoff_token"], "confirm_switch": True},
    )
    assert exchanged.status_code == 200, exchanged.text
    assert exchanged.json()["destination"] == f"/{surface}?connect={platform}"


def test_browser_handoff_rejects_revoked_session_and_non_allowlisted_destinations(
    client, db, user, as_user, fake_redis
):
    invalid = client.post(
        "/api/auth/browser-handoff",
        headers=as_user,
        json={"surface": "https://evil.example", "platform": "linkedin"},
    )
    assert invalid.status_code == 422

    created = client.post(
        "/api/auth/browser-handoff",
        headers=as_user,
        json={"surface": "welcome", "platform": "bluesky"},
    )
    assert created.status_code == 200, created.text
    user.token_version += 1
    db.commit()

    exchanged = client.post(
        "/api/auth/browser-handoff/exchange",
        json={"ticket": created.json()["handoff_token"], "confirm_switch": True},
    )
    assert exchanged.status_code == 400


def _handoff(client, headers):
    created = client.post(
        "/api/auth/browser-handoff", headers=headers, json={"surface": "accounts", "platform": "youtube"}
    )
    assert created.status_code == 200, created.text
    return created.json()["handoff_token"]


def test_another_users_live_session_is_asked_before_a_handoff_spends_the_link(
    client, db, user, as_user, fake_redis
):
    """A's link in B's browser must not swap B's session silently (login CSRF)."""
    other = auth_headers(make_user(db))
    ticket = _handoff(client, as_user)
    exchange = "/api/auth/browser-handoff/exchange"

    for _ in range(2):  # asking spends nothing
        asked = client.post(exchange, headers=other, json={"ticket": ticket})
        assert asked.status_code == 409
        assert asked.json()["code"] == "account_switch_required"
        assert asked.json()["email_masked"] == f"{user.email[0]}\u2022\u2022\u2022@{user.email.split('@')[1]}"
        assert "access_token" not in asked.json() and user.email not in asked.text

    switched = client.post(exchange, headers=other, json={"ticket": ticket, "confirm_switch": True})
    assert switched.status_code == 200, switched.text
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {switched.json()['access_token']}"})
    assert me.json()["id"] == str(user.id)
    # A spent link asks nothing: it is refused whatever the session.
    assert client.post(exchange, headers=other, json={"ticket": ticket}).status_code == 400


@pytest.mark.parametrize("session", ["none", "garbage", "revoked"])
def test_a_signed_out_browser_is_asked_before_a_handoff_signs_it_in(
    client, db, user, as_user, fake_redis, session
):
    """A link someone made for their own account, opened in a signed-out browser,
    must not sign it in unasked and start a connect there (login CSRF)."""
    ticket = _handoff(client, as_user)
    headers = {}
    if session == "garbage":
        headers = {"Authorization": "Bearer not-a-token"}
    elif session == "revoked":
        gone = make_user(db)
        headers = auth_headers(gone)
        gone.token_version = (gone.token_version or 0) + 1
        db.commit()
    exchange = "/api/auth/browser-handoff/exchange"

    for _ in range(2):  # asking spends nothing
        asked = client.post(exchange, headers=headers, json={"ticket": ticket})
        assert asked.status_code == 409
        assert asked.json()["code"] == "account_switch_required"
        assert asked.json()["email_masked"] == f"{user.email[0]}\u2022\u2022\u2022@{user.email.split('@')[1]}"
        assert asked.json()["destination"] == "/accounts?connect=youtube"
        assert "access_token" not in asked.json() and user.email not in asked.text

    signed_in = client.post(exchange, headers=headers, json={"ticket": ticket, "confirm_switch": True})
    assert signed_in.status_code == 200, signed_in.text
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {signed_in.json()['access_token']}"})
    assert me.json()["id"] == str(user.id)
    assert client.post(exchange, headers=headers, json={"ticket": ticket, "confirm_switch": True}).status_code == 400


def test_a_handoff_asks_nothing_of_the_same_user(client, user, as_user, fake_redis):
    ticket = _handoff(client, as_user)
    body = {"ticket": ticket}
    assert client.post("/api/auth/browser-handoff/exchange", headers=as_user, json=body).status_code == 200
    assert client.post("/api/auth/browser-handoff/exchange", headers=as_user, json=body).status_code == 400


def test_browser_handoff_creation_requires_an_active_session(client, fake_redis):
    response = client.post(
        "/api/auth/browser-handoff",
        json={"surface": "accounts", "platform": "threads"},
    )
    assert response.status_code == 401


# --------------------------------------------------------------------------- #
# register → verify → login, the whole happy path
# --------------------------------------------------------------------------- #
def test_register_then_verify_then_login(client, db, monkeypatch):
    _open_registration(monkeypatch)
    tokens = _capture_token(monkeypatch, "app.services.auth.send_verification_email")
    _mute_welcome(monkeypatch)
    email = f"happy-{uuid.uuid4().hex[:8]}@example.com"

    r = client.post("/api/auth/register", json={"email": email, "password": PW})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["has_password"] is True
    assert body["is_email_verified"] is False
    assert "password_hash" not in body

    (sent_to, verify_token), = tokens
    assert sent_to == email

    vr = client.get(f"/api/auth/verify-email/{verify_token}")
    assert vr.status_code == 200
    assert vr.json()["access_token"]
    assert vr.json()["requires_welcome"] is True
    assert vr.json()["needs_password"] is False  # the registering browser keeps the password

    lr = client.post("/api/auth/login", data={"username": email, "password": PW})
    assert lr.status_code == 200
    assert lr.json()["access_token"]
    # Closing the browser before connecting cannot bypass onboarding: every
    # later login reads the durable marker and returns to the wizard again.
    assert lr.json()["requires_welcome"] is True


def test_a_link_opened_outside_the_registering_browser_keeps_no_sign_in_its_registrant_chose(client, db, monkeypatch):
    """Anyone can register an address that is not theirs; its owner may open the letter. The link proves the
    mailbox, not who chose the password: opened anywhere but the registering browser, the password and every
    session leave the account, and the one who opened it is signed in."""
    from app.models.user import User
    from app.services.auth import REGISTERING_BROWSER_COOKIE

    _open_registration(monkeypatch)
    tokens = _capture_token(monkeypatch, "app.services.auth.send_verification_email")
    _mute_welcome(monkeypatch)
    email = f"planted-{uuid.uuid4().hex[:8]}@example.com"

    assert client.post("/api/auth/register", json={"email": email, "password": PW}).status_code == 201
    assert client.cookies.get(REGISTERING_BROWSER_COOKIE)
    (_, verify_token), = tokens
    row = db.query(User).filter(User.email == email).one()
    version = row.token_version or 0

    # The mailbox's owner, in their own browser: no cookie, or one that is another registration's.
    client.cookies.clear()
    client.cookies.set(REGISTERING_BROWSER_COOKIE, "0" * 64)
    opened = client.get(f"/api/auth/verify-email/{verify_token}")
    assert opened.status_code == 200 and opened.json()["access_token"]

    db.refresh(row)
    assert row.is_email_verified is True and row.password_hash is None
    assert (row.token_version or 0) > version
    # The registrant's password opens nothing; the session the link gave is the only one.
    assert client.post("/api/auth/login", data={"username": email, "password": PW}).status_code != 200
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {opened.json()['access_token']}"})
    assert me.status_code == 200 and me.json()["has_password"] is False

    # The page asks for a new one, and it signs them in anywhere.
    assert opened.json()["needs_password"] is True
    fresh = "An0ther-Passw0rd!"
    put = client.put(
        "/api/auth/set-password", json={"new_password": fresh, "new_password_confirm": fresh},
        headers={"Authorization": f"Bearer {opened.json()['access_token']}"},
    )
    assert put.status_code == 200, put.text
    assert client.post("/api/auth/login", data={"username": email, "password": fresh}).status_code == 200


def test_registration_carries_checker_source_and_safe_post_verify_path(
    client, monkeypatch
):
    _open_registration(monkeypatch)
    calls = []

    async def _email(email, token, next_path=None, **_kwargs):
        calls.append((email, token, next_path))

    monkeypatch.setattr("app.services.auth.send_verification_email", _email)
    email = f"funnel-{uuid.uuid4().hex[:8]}@example.com"
    resp = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": PW,
            "source": "threads-hook-generator",
            "next": "/pricing-tour?plan=pro&platform=threads",
        },
    )

    assert resp.status_code == 201, resp.text
    assert calls[0][0] == email
    assert calls[0][2] == "/pricing-tour?plan=pro&platform=threads"


def test_registration_persists_normalized_promo_code(client, db, monkeypatch):
    """?promote= must survive the new-tab email-verification hop, so it is
    stored on the user row rather than trusted to browser storage."""
    from app.models.user import User

    _open_registration(monkeypatch)
    _capture_token(monkeypatch, "app.services.auth.send_verification_email")
    email = f"promo-{uuid.uuid4().hex[:8]}@example.com"

    r = client.post(
        "/api/auth/register",
        json={"email": email, "password": PW, "promo_code": " launch50 "},
    )
    assert r.status_code == 201, r.text
    user = db.query(User).filter(User.email == email).one()
    assert user.onboarding_checklist["signup_welcome_promo"] == "LAUNCH50"


def test_registration_without_promo_code_stores_nothing(client, db, monkeypatch):
    from app.models.user import User

    _open_registration(monkeypatch)
    _capture_token(monkeypatch, "app.services.auth.send_verification_email")
    email = f"nopromo-{uuid.uuid4().hex[:8]}@example.com"

    r = client.post("/api/auth/register", json={"email": email, "password": PW})
    assert r.status_code == 201, r.text
    user = db.query(User).filter(User.email == email).one()
    assert "signup_welcome_promo" not in user.onboarding_checklist


def test_user_registered_waits_for_the_verification_click(client, db, monkeypatch):
    """A typed-wrong address must never count as a signup in Analytics."""
    _open_registration(monkeypatch)
    tokens = _capture_token(monkeypatch, "app.services.auth.send_verification_email")
    _mute_welcome(monkeypatch)
    tracked: list[tuple] = []
    monkeypatch.setattr(
        "app.services.auth._track_registration",
        lambda user, method, source=None: tracked.append((user.email, method, source)),
    )
    email = f"deferred-{uuid.uuid4().hex[:8]}@example.com"

    r = client.post(
        "/api/auth/register",
        json={"email": email, "password": PW, "source": "twitter-hook-generator"},
    )
    assert r.status_code == 201, r.text
    assert tracked == []

    (_, verify_token), = tokens
    assert client.get(f"/api/auth/verify-email/{verify_token}").status_code == 200
    assert tracked == [(email, "email", "twitter-hook-generator")]

    # Replaying the link cannot inflate the count a second time.
    assert client.get(f"/api/auth/verify-email/{verify_token}").status_code == 404
    assert len(tracked) == 1


# --------------------------------------------------------------------------- #
# register while registration is closed
# --------------------------------------------------------------------------- #
def test_register_rejected_when_registration_closed(client, db, monkeypatch):
    monkeypatch.setattr(settings, "registration_enabled", False)
    before = _user_count(db)
    r = client.post(
        "/api/auth/register",
        json={"email": f"closed-{uuid.uuid4().hex[:8]}@example.com", "password": PW},
    )
    assert r.status_code == 403
    assert r.json()["detail"] == "Registration is currently closed"
    assert _user_count(db) == before


# --------------------------------------------------------------------------- #
# duplicate email
# --------------------------------------------------------------------------- #
def test_register_duplicate_email_rejected(client, db, monkeypatch):
    _open_registration(monkeypatch)
    existing = make_user(db, email=f"dup-{uuid.uuid4().hex[:8]}@example.com")
    r = client.post("/api/auth/register", json={"email": existing.email, "password": PW})
    assert r.status_code == 400
    assert r.json()["detail"] == "Email already registered"


# --------------------------------------------------------------------------- #
# name derived from the email local part
# --------------------------------------------------------------------------- #
def test_register_derives_name_from_email(client, db, monkeypatch):
    _open_registration(monkeypatch)
    _capture_token(monkeypatch, "app.services.auth.send_verification_email")
    email = "john.doe_smith@example.com"
    r = client.post("/api/auth/register", json={"email": email, "password": PW})
    assert r.status_code == 201
    assert r.json()["name"] == "John Doe Smith"


def test_register_with_a_name_of_only_spaces_derives_it_from_email(client, db, monkeypatch):
    """Spaces are no name: the account gets the email's, never a blank."""
    _open_registration(monkeypatch)
    _capture_token(monkeypatch, "app.services.auth.send_verification_email")
    r = client.post(
        "/api/auth/register", json={"email": "jane.roe@example.com", "password": PW, "name": "   "}
    )
    assert r.status_code == 201
    assert r.json()["name"] == "Jane Roe"


def test_register_name_over_max_length_is_422(client, db, monkeypatch):
    """The bound runs in Pydantic, so nothing reaches the 255-char column."""
    from app.models.user import User

    _open_registration(monkeypatch)
    email = f"longname-{uuid.uuid4().hex[:8]}@example.com"
    r = client.post(
        "/api/auth/register",
        json={"email": email, "password": PW, "name": "X" * 256},
    )
    assert r.status_code == 422
    assert db.query(User).filter(User.email == email).first() is None


def test_register_accepts_name_at_max_length(client, db, monkeypatch):
    _open_registration(monkeypatch)
    _capture_token(monkeypatch, "app.services.auth.send_verification_email")
    email = f"maxname-{uuid.uuid4().hex[:8]}@example.com"
    r = client.post(
        "/api/auth/register",
        json={"email": email, "password": PW, "name": "X" * 255},
    )
    assert r.status_code == 201, r.text
    assert r.json()["name"] == "X" * 255


# --------------------------------------------------------------------------- #
# weak password: nothing written
# --------------------------------------------------------------------------- #
def test_register_weak_password_rejected(client, db, monkeypatch):
    _open_registration(monkeypatch)
    before = _user_count(db)
    r = client.post(
        "/api/auth/register",
        json={"email": f"weak-{uuid.uuid4().hex[:8]}@example.com", "password": "weak"},
    )
    assert r.status_code == 422
    assert _user_count(db) == before


def test_register_reports_password_strength_failures(client, monkeypatch):
    """A password that clears min-length but fails complexity surfaces the strength rules."""
    _open_registration(monkeypatch)
    r = client.post(
        "/api/auth/register",
        json={"email": f"weak2-{uuid.uuid4().hex[:8]}@example.com", "password": "weakpass"},
    )
    assert r.status_code == 422
    assert "Password must contain" in r.text


# --------------------------------------------------------------------------- #
# @postory.io blocked at the schema layer
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# login before verifying
# --------------------------------------------------------------------------- #
def test_login_unverified_is_forbidden(client, db):
    u = make_user(db, password=PW, is_email_verified=False)
    r = client.post("/api/auth/login", data={"username": u.email, "password": PW})
    assert r.status_code == 403
    assert r.json()["detail"] == "Email not verified"
    assert r.json()["code"] == "email_not_verified"


# --------------------------------------------------------------------------- #
# a sign-in's own ?next is the exit of a still-pending welcome
# --------------------------------------------------------------------------- #
CONNECT_NEXT = "/ai-apps/connect?txn=txn-abc"


def _login_with_next(client, email, next_path):
    data = {"username": email, "password": PW}
    if next_path is not None:
        data["next"] = next_path
    return client.post("/api/auth/login", data=data)


def test_login_next_replaces_the_pending_welcome_exit(client, db):
    """Prod 2026-11-23: an AI-app connect signed in, went to /welcome and left
    it for the exit stored at signup — the consent page never rendered."""
    u = make_user(
        db,
        password=PW,
        onboarding_checklist={"signup_welcome": "pending", "signup_welcome_next": "/old"},
    )

    r = _login_with_next(client, u.email, CONNECT_NEXT)

    assert r.status_code == 200
    assert r.json()["requires_welcome"] is True
    db.refresh(u)
    assert u.onboarding_checklist["signup_welcome_next"] == CONNECT_NEXT
    assert u.onboarding_checklist["signup_welcome"] == "pending"


@pytest.mark.parametrize(
    "checklist, next_path",
    [
        ({"signup_welcome": "pending"}, "https://evil.example/x"),
        ({"signup_welcome": "pending"}, "//evil.example"),
        ({"signup_welcome": "pending"}, None),
        ({"signup_welcome": "done"}, CONNECT_NEXT),
    ],
)
def test_login_next_never_writes_unsafe_paths_or_finished_welcomes(
    client, db, checklist, next_path
):
    u = make_user(db, password=PW, onboarding_checklist=dict(checklist))

    assert _login_with_next(client, u.email, next_path).status_code == 200

    db.refresh(u)
    assert "signup_welcome_next" not in (u.onboarding_checklist or {})


def test_login_with_an_over_long_next_signs_in_and_stores_nothing(client, db):
    """A 512-char cap on the form field 422'd the whole sign-in."""
    u = make_user(db, password=PW, onboarding_checklist={"signup_welcome": "pending"})

    r = _login_with_next(client, u.email, "/app/" + "a" * 600)

    assert r.status_code == 200
    assert r.json()["access_token"]
    db.refresh(u)
    assert "signup_welcome_next" not in (u.onboarding_checklist or {})


# --------------------------------------------------------------------------- #
# wrong password and unknown email are indistinguishable
# --------------------------------------------------------------------------- #
def test_login_wrong_password_matches_unknown_email(client, db):
    u = make_user(db, password=PW)
    wrong = client.post("/api/auth/login", data={"username": u.email, "password": "Nope1234!"})
    unknown = client.post(
        "/api/auth/login", data={"username": "ghost@example.com", "password": "Nope1234!"}
    )
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["detail"] == unknown.json()["detail"] == "Invalid email or password"


# --------------------------------------------------------------------------- #
# a banned account still gets a token, then that token is refused
# --------------------------------------------------------------------------- #
def test_banned_user_logs_in_but_token_is_blocked(client, db):
    u = make_user(db, password=PW, status="banned")
    lr = client.post("/api/auth/login", data={"username": u.email, "password": PW})
    assert lr.status_code == 200
    token = lr.json()["access_token"]
    pr = client.get("/api/posts", headers={"Authorization": f"Bearer {token}"})
    assert pr.status_code == 403
    assert pr.json()["detail"]["type"] == "banned"


# --------------------------------------------------------------------------- #
# /me
# --------------------------------------------------------------------------- #
def test_me_without_a_header_is_401(client):
    assert client.get("/api/auth/me").status_code == 401


def test_me_reports_has_connectors(client, db):
    with_conn = make_user(db)
    make_x_connection(db, with_conn)
    r = client.get("/api/auth/me", headers=auth_headers(with_conn))
    assert r.status_code == 200 and r.json()["has_connectors"] is True

    without = make_user(db)
    r2 = client.get("/api/auth/me", headers=auth_headers(without))
    assert r2.json()["has_connectors"] is False


def test_me_serves_a_banned_account_with_status(client, db):
    u = make_user(db, status="banned", status_reason="spam")
    r = client.get("/api/auth/me", headers=auth_headers(u))
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "banned"
    assert body["status_reason"] == "spam"


# --------------------------------------------------------------------------- #
# forgot / reset
# --------------------------------------------------------------------------- #
def test_forgot_password_unknown_email_is_silent(client, db, monkeypatch):
    sent = _capture_token(monkeypatch, "app.services.auth.send_password_reset_email")
    r = client.post("/api/auth/forgot-password", json={"email": "nobody@example.com"})
    assert r.status_code == 200
    assert sent == []


def test_forgot_then_reset_then_login_with_new_password(client, db, monkeypatch):
    sent = _capture_token(monkeypatch, "app.services.auth.send_password_reset_email")
    u = make_user(db, password=PW)

    assert client.post("/api/auth/forgot-password", json={"email": u.email}).status_code == 200
    (_, reset_token), = sent

    rr = client.post(
        "/api/auth/reset-password",
        json={"token": reset_token, "password": NEW_PW, "password_confirm": NEW_PW},
    )
    assert rr.status_code == 200
    assert client.post(
        "/api/auth/login", data={"username": u.email, "password": NEW_PW}
    ).status_code == 200
    assert client.post(
        "/api/auth/login", data={"username": u.email, "password": PW}
    ).status_code == 401


# --------------------------------------------------------------------------- #
# reset failure modes
# --------------------------------------------------------------------------- #
def test_reset_mismatched_confirm_is_422(client, db):
    u = make_user(db, password=PW)
    u.password_reset_token = emailed_token_digest("tok-mismatch")
    db.flush()
    r = client.post(
        "/api/auth/reset-password",
        json={"token": "tok-mismatch", "password": NEW_PW, "password_confirm": "OtherPass9!"},
    )
    assert r.status_code == 422
    assert "Passwords do not match" in r.text


def test_reset_with_expired_token_is_404_and_leaves_password(client, db):
    u = make_user(db, password=PW)
    u.password_reset_token = emailed_token_digest("tok-expired")
    u.password_reset_expires = datetime.now(timezone.utc).replace(microsecond=0)
    db.flush()
    # push it into the past
    from datetime import timedelta

    u.password_reset_expires = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.flush()
    r = client.post(
        "/api/auth/reset-password",
        json={"token": "tok-expired", "password": NEW_PW, "password_confirm": NEW_PW},
    )
    assert r.status_code == 404
    assert client.post(
        "/api/auth/login", data={"username": u.email, "password": PW}
    ).status_code == 200


def test_reset_token_cannot_be_replayed(client, db):
    u = make_user(db, password=PW)
    u.password_reset_token = emailed_token_digest("tok-replay")
    db.flush()
    ok = client.post(
        "/api/auth/reset-password",
        json={"token": "tok-replay", "password": NEW_PW, "password_confirm": NEW_PW},
    )
    assert ok.status_code == 200
    again = client.post(
        "/api/auth/reset-password",
        json={"token": "tok-replay", "password": "ThirdPass1!", "password_confirm": "ThirdPass1!"},
    )
    assert again.status_code == 404


def test_reset_and_verify_links_are_stored_only_as_digests(client, db, monkeypatch):
    """A read of the users table gives no working link: the row holds the
    S of what the letter carried, and the digest itself opens nothing."""
    resets = _capture_token(monkeypatch, "app.services.auth.send_password_reset_email")
    verifies = _capture_token(monkeypatch, "app.services.auth.send_verification_email")
    u = make_user(db, password=PW)
    pending = make_user(db, is_email_verified=False, email_verification_token=emailed_token_digest("old"))
    client.post("/api/auth/forgot-password", json={"email": u.email})
    client.post("/api/auth/resend-verification", json={"email": pending.email})
    (_, reset_raw), = resets
    (_, verify_raw), = verifies
    db.refresh(u)
    db.refresh(pending)
    assert u.password_reset_token == emailed_token_digest(reset_raw) != reset_raw
    assert pending.email_verification_token == emailed_token_digest(verify_raw) != verify_raw
    assert client.get(f"/api/auth/verify-email/{pending.email_verification_token}").status_code == 404
    leaked = client.post(
        "/api/auth/reset-password",
        json={"token": u.password_reset_token, "password": NEW_PW, "password_confirm": NEW_PW},
    )
    assert leaked.status_code == 404


# --------------------------------------------------------------------------- #
# a live session does NOT survive a password reset
# --------------------------------------------------------------------------- #
def test_session_does_not_survive_password_reset(client, db, monkeypatch):
    """Inverted 2026-07-28, on its own instruction.

    This test used to assert 200 and was named ``test_session_survives_password_reset``
    — it existed to pin the absence of revocation and said "flip this to 401 the
    day revocation lands". ``users.token_version`` landed, so a reset
    now kills every session opened with the old password, which is the entire
    point of resetting it.
    """
    u = make_user(db, password=PW)
    token_a = auth_headers(u)
    u.password_reset_token = emailed_token_digest("tok-live")
    db.flush()
    notices = []

    async def _notice(*args, **kwargs):
        notices.append((args, kwargs))
        return True

    monkeypatch.setattr("app.services.auth.send_security_notice", _notice)
    assert client.post(
        "/api/auth/reset-password",
        json={"token": "tok-live", "password": NEW_PW, "password_confirm": NEW_PW},
    ).status_code == 200
    assert client.get("/api/auth/me", headers=token_a).status_code == 401
    assert notices[0][0][2] == "security_password_changed"


# --------------------------------------------------------------------------- #
# resend verification
# --------------------------------------------------------------------------- #
def test_resend_verification_unknown_email_is_silent(client, db, monkeypatch):
    sent = _capture_token(monkeypatch, "app.services.auth.send_verification_email")
    r = client.post("/api/auth/resend-verification", json={"email": "nobody@example.com"})
    assert r.status_code == 200 and sent == []


def test_resend_verification_verified_user_is_a_noop(client, db, monkeypatch):
    sent = _capture_token(monkeypatch, "app.services.auth.send_verification_email")
    u = make_user(db, is_email_verified=True, email_verification_token="stable-tok")
    r = client.post("/api/auth/resend-verification", json={"email": u.email})
    assert r.status_code == 200
    assert sent == []
    db.refresh(u)
    assert u.email_verification_token == "stable-tok"


def test_resend_verification_rotates_token_and_invalidates_old(client, db, monkeypatch):
    sent = _capture_token(monkeypatch, "app.services.auth.send_verification_email")
    _mute_welcome(monkeypatch)
    u = make_user(db, is_email_verified=False, email_verification_token=emailed_token_digest("old-tok"))
    r = client.post("/api/auth/resend-verification", json={"email": u.email})
    assert r.status_code == 200
    (_, new_tok), = sent
    assert new_tok != "old-tok"
    db.refresh(u)
    assert u.email_verification_token == emailed_token_digest(new_tok)
    assert client.get("/api/auth/verify-email/old-tok").status_code == 404


def test_resend_verification_says_a_bounced_address_cannot_get_mail(client, db, monkeypatch):
    from app.models.email_suppression import REASON_HARD_BOUNCE, suppress_email

    sent = _capture_token(monkeypatch, "app.services.auth.send_verification_email")
    u = make_user(db, is_email_verified=False, email_verification_token="kept-tok")
    suppress_email(db, u.email, reason=REASON_HARD_BOUNCE)
    db.commit()
    r = client.post("/api/auth/resend-verification", json={"email": u.email})
    assert r.status_code == 400
    assert r.json()["detail"] == "Mail to that address bounces. Check the spelling."
    assert sent == []


# --------------------------------------------------------------------------- #
# change password
# --------------------------------------------------------------------------- #
def test_change_password_swaps_the_credential(client, db, monkeypatch):
    u = make_user(db, password=PW)
    notices = []

    async def _notice(*args, **kwargs):
        notices.append((args, kwargs))
        return True

    monkeypatch.setattr("app.services.auth.send_security_notice", _notice)
    r = client.put(
        "/api/auth/change-password",
        json={"current_password": PW, "new_password": NEW_PW, "new_password_confirm": NEW_PW},
        headers=auth_headers(u),
    )
    assert r.status_code == 200
    assert client.post(
        "/api/auth/login", data={"username": u.email, "password": NEW_PW}
    ).status_code == 200
    assert client.post(
        "/api/auth/login", data={"username": u.email, "password": PW}
    ).status_code == 401
    assert notices[0][0][2] == "security_password_changed"


def test_change_password_wrong_current_is_rejected(client, db):
    u = make_user(db, password=PW)
    before = u.password_hash
    r = client.put(
        "/api/auth/change-password",
        json={"current_password": "Wrong123!", "new_password": NEW_PW, "new_password_confirm": NEW_PW},
        headers=auth_headers(u),
    )
    assert r.status_code == 400
    db.refresh(u)
    assert u.password_hash == before


def test_change_password_unverified_is_401(client, db):
    u = make_user(db, password=PW, is_email_verified=False)
    r = client.put(
        "/api/auth/change-password",
        json={"current_password": PW, "new_password": NEW_PW, "new_password_confirm": NEW_PW},
        headers=auth_headers(u),
    )
    assert r.status_code == 401
    assert r.json()["detail"] == "Email not verified"


def test_change_password_suspended_is_403(client, db):
    u = make_user(db, password=PW, status="suspended")
    r = client.put(
        "/api/auth/change-password",
        json={"current_password": PW, "new_password": NEW_PW, "new_password_confirm": NEW_PW},
        headers=auth_headers(u),
    )
    assert r.status_code == 403
    assert r.json()["detail"]["type"] == "suspended"


# --------------------------------------------------------------------------- #
# set password on a social-only account
# --------------------------------------------------------------------------- #
def test_set_password_on_google_only_account(client, db):
    u = make_user(db)
    u.password_hash = None
    db.flush()
    r = client.put(
        "/api/auth/set-password",
        json={"new_password": NEW_PW, "new_password_confirm": NEW_PW},
        headers=auth_headers(u),
    )
    assert r.status_code == 200
    assert client.get("/api/auth/me", headers=auth_headers(u)).json()["has_password"] is True
    assert client.post(
        "/api/auth/login", data={"username": u.email, "password": NEW_PW}
    ).status_code == 200


def test_set_password_when_one_exists_is_rejected(client, db):
    u = make_user(db, password=PW)
    r = client.put(
        "/api/auth/set-password",
        json={"new_password": NEW_PW, "new_password_confirm": NEW_PW},
        headers=auth_headers(u),
    )
    assert r.status_code == 400
    assert "already set" in r.json()["detail"]


# --------------------------------------------------------------------------- #
# profile
# --------------------------------------------------------------------------- #
def test_profile_name_over_max_length_is_422(client, db):
    u = make_user(db)
    r = client.put("/api/auth/profile", json={"name": "X" * 256}, headers=auth_headers(u))
    assert r.status_code == 422


def test_profile_name_of_only_spaces_is_refused_and_a_name_is_trimmed(client, db):
    """A blank name saved and drew an empty avatar circle."""
    u = make_user(db, name="Before")
    r = client.put("/api/auth/profile", json={"name": "   "}, headers=auth_headers(u))
    assert r.status_code == 422
    db.refresh(u)
    assert u.name == "Before"
    r = client.put("/api/auth/profile", json={"name": "  Ann  "}, headers=auth_headers(u))
    assert r.status_code == 200
    assert r.json()["name"] == "Ann"


def test_profile_update_persists(client, db):
    u = make_user(db)
    r = client.put("/api/auth/profile", json={"name": "Renamed"}, headers=auth_headers(u))
    assert r.status_code == 200
    assert r.json()["name"] == "Renamed"
    db.refresh(u)
    assert u.name == "Renamed"


# --------------------------------------------------------------------------- #
# every route resolves strictly from the token, never a peer tenant
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# rate limits
# --------------------------------------------------------------------------- #
def _ip() -> dict:
    return {"X-Real-IP": f"ip-{uuid.uuid4().hex}"}


def test_login_is_rate_limited_at_ten_per_minute(client, db, rate_limited):
    headers = _ip()
    codes = [
        client.post(
            "/api/auth/login",
            data={"username": "ghost@example.com", "password": "Nope1234!"},
            headers=headers,
        ).status_code
        for _ in range(11)
    ]
    assert 429 not in codes[:10]
    assert codes[10] == 429
    # a different client is unaffected
    other = client.post(
        "/api/auth/login",
        data={"username": "ghost@example.com", "password": "Nope1234!"},
        headers=_ip(),
    )
    assert other.status_code != 429


def test_forgot_password_is_rate_limited_at_three_per_minute(client, db, rate_limited):
    headers = _ip()
    codes = [
        client.post(
            "/api/auth/forgot-password", json={"email": "nobody@example.com"}, headers=headers
        ).status_code
        for _ in range(4)
    ]
    assert codes[:3] == [200, 200, 200]
    assert codes[3] == 429


def test_rate_limiter_fails_open_when_storage_is_down(client, db, rate_limited, monkeypatch):
    """swallow_errors=True: a Redis outage must degrade to unlimited, never 500 login."""
    from app.middleware.rate_limit import limiter

    def _boom(*a, **kw):
        raise RuntimeError("redis unreachable")

    monkeypatch.setattr(limiter._limiter, "hit", _boom)
    r = client.post(
        "/api/auth/login",
        data={"username": "ghost@example.com", "password": "Nope1234!"},
        headers=_ip(),
    )
    assert r.status_code == 401


# --------------------------------------------------------------------------- #
# A reset on a never-verified account proves its mailbox
# --------------------------------------------------------------------------- #
