"""`PUT /api/auth/x/unverified-email` — a typed-address X sign-up fixes a typo.

The account is the X owner's, unverified, and nobody ever proved its mailbox.
Everyone else must be refused: changing a proven account's address would move
its ownership.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import update

from app.config import settings
from app.models.email_suppression import REASON_HARD_BOUNCE, suppress_email
from app.models.user import User
from app.utils.security import emailed_token_digest
from tests.factories import auth_headers, make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

URL = "/api/auth/x/unverified-email"


@pytest.fixture
def sent(monkeypatch):
    monkeypatch.setattr(settings, "registration_enabled", True)
    letters: list[tuple[str, str]] = []

    async def _send(email, token, next_path=None, **kw):
        letters.append((email, token))

    monkeypatch.setattr("app.services.unverified_email.send_verification_email", _send)
    return letters


def _address() -> str:
    return f"fix-{uuid.uuid4().hex[:10]}@example.com"


def _stuck(db, **over) -> User:
    fields = {
        "email": _address(),
        "is_email_verified": False,
        "x_user_id": f"x-{uuid.uuid4().hex[:10]}",
        "email_verification_token": "old-token",
        "password_reset_token": "reset-sent-to-the-wrong-inbox",
        "onboarding_checklist": {"signup_welcome": "awaiting_verification"},
    }
    fields.update(over)
    password_hash = fields.pop("password_hash", None)
    user = make_user(db, **fields)
    user.password_hash = password_hash  # the factory always writes one
    user.email_verified_at = over.get("email_verified_at")
    db.commit()
    return user


def test_moves_the_address_and_kills_the_old_links(client, db, sent, fake_redis):
    user = _stuck(db)
    suppress_email(db, user.email, reason=REASON_HARD_BOUNCE)
    db.commit()
    headers = auth_headers(user)

    me = client.get("/api/auth/me", headers=headers).json()
    assert me["can_change_email"] is True and me["email_bounced"] is True

    new = _address()
    response = client.put(URL, json={"email": new}, headers=headers)

    assert response.status_code == 200, response.text
    db.refresh(user)
    assert user.email == new and not user.is_email_verified
    assert user.email_verification_token not in (None, "old-token")
    assert user.password_reset_token is None
    ((to, emailed),) = sent
    assert to == new and user.email_verification_token == emailed_token_digest(emailed)
    assert client.get("/api/auth/me", headers=headers).json()["email_bounced"] is False


def test_refuses_a_taken_or_bounced_address(client, db, sent, fake_redis):
    user = _stuck(db)
    before = user.email
    taken = make_user(db, email=_address())
    dead = _address()
    suppress_email(db, dead, reason=REASON_HARD_BOUNCE)
    db.commit()
    headers = auth_headers(user)

    assert client.put(URL, json={"email": taken.email.upper()}, headers=headers).status_code == 409
    assert client.put(URL, json={"email": dead}, headers=headers).status_code == 400
    db.refresh(user)
    assert user.email == before and sent == []


@pytest.mark.parametrize(
    "over",
    [
        {"is_email_verified": True},
        {"password_hash": "x"},
        {"x_user_id": None},
        {"onboarding_checklist": {}},
        {"status": "banned"},
    ],
)
def test_refuses_every_other_account(client, db, sent, fake_redis, over):
    user = _stuck(db, **over)
    before = user.email

    response = client.put(URL, json={"email": _address()}, headers=auth_headers(user))

    assert response.status_code == 403, response.text
    db.refresh(user)
    assert user.email == before and sent == []


def test_one_account_cannot_mail_a_stream_of_inboxes(client, db, sent, fake_redis):
    user = _stuck(db)
    headers = auth_headers(user)

    assert client.put(URL, json={"email": _address()}, headers=headers).status_code == 200
    assert client.put(URL, json={"email": _address()}, headers=headers).status_code == 429
    assert len(sent) == 1


def test_a_click_on_the_old_link_during_the_change_wins(
    client, db, sent, fake_redis, monkeypatch
):
    user = _stuck(db)
    before = user.email

    def _verified_meanwhile(flow, key):
        db.execute(
            update(User).where(User.id == user.id).values(is_email_verified=True),
            execution_options={"synchronize_session": False},
        )
        db.commit()
        return True

    monkeypatch.setattr(
        "app.services.unverified_email.try_reserve_email_send", _verified_meanwhile
    )

    response = client.put(URL, json={"email": _address()}, headers=auth_headers(user))

    assert response.status_code == 403, response.text
    db.refresh(user)
    assert user.email == before and sent == []


def test_a_resend_for_the_old_address_sends_nothing_once_it_moved(
    client, db, monkeypatch, fake_redis
):
    user = _stuck(db)
    before = user.email
    letters: list = []

    async def _send(*args, **kwargs):
        letters.append(args)

    def _moved_meanwhile(flow, key):
        db.execute(
            update(User).where(User.id == user.id).values(email=_address()),
            execution_options={"synchronize_session": False},
        )
        db.commit()
        return True

    monkeypatch.setattr("app.services.auth.send_verification_email", _send)
    monkeypatch.setattr("app.services.auth.try_reserve_email_send", _moved_meanwhile)

    response = client.post("/api/auth/resend-verification", json={"email": before})

    assert response.status_code == 200, response.text
    db.refresh(user)
    assert letters == [] and user.email_verification_token == "old-token"


def test_signed_out_is_refused(client, sent):
    assert client.put(URL, json={"email": _address()}).status_code == 401
