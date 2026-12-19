"""JWT revocation through ``users.token_version`` (/ M11 / M14 / L05).

Before this, a 30-day access token survived logout, password change, password
reset, ban and suspension — there was no denylist and no session record, so the
only way to kill one was to rotate the global signing key and sign out every
user at once.

Each test here captures a token, performs the action that is *supposed* to
invalidate it, and then re-uses the captured token. Re-deriving headers after
the action would prove nothing: the point is that the token the attacker already
copied out of ``localStorage`` stops working.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
import jwt

from app.config import settings
from app.utils.security import emailed_token_digest
from app.utils.security import create_access_token
from tests.factories import auth_headers, make_user

ME = "/api/auth/me"


def _password_user(db, password: str = "OldPassw0rd!"):
    return make_user(db, password=password, is_email_verified=True)


# --------------------------------------------------------------------------- #
# The claim itself
# --------------------------------------------------------------------------- #
def test_a_token_carrying_a_stale_version_is_rejected(client, db):
    """The core of the mechanism, independent of any route that bumps it."""
    user = make_user(db, is_email_verified=True)
    stale = create_access_token(str(user.id), token_version=user.token_version)

    user.token_version += 1
    db.commit()

    assert client.get(ME, headers={"Authorization": f"Bearer {stale}"}).status_code == 401


def test_a_token_with_no_version_claim_still_works_at_version_zero(client, db):
    """Rolling this out must not sign out the existing token population.

    Every live token predates the claim. They read as 0, which is where the
    column starts, so the deploy is silent — the Stage-2 ``JWT_SECRET_KEY``
    rotation is what actually retires them.
    """
    user = make_user(db, is_email_verified=True)
    assert user.token_version == 0

    legacy = jwt.encode(
        {
            "sub": str(user.id),
            "is_admin": user.is_admin,
            "status": user.status,
            "exp": datetime.now(timezone.utc) + timedelta(days=30),
            # deliberately no "ver"
        },
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )

    assert client.get(ME, headers={"Authorization": f"Bearer {legacy}"}).status_code == 200


@pytest.mark.parametrize("forged", ["0", True, None, 0.0, [0]])
def test_a_non_integer_version_claim_never_coerces_its_way_in(client, db, forged):
    """Every one of these is 0-ish to something in Python and none may pass.

    ``False == 0`` and ``True == 1`` are both True, so a bare ``bool`` sails
    through a naive ``isinstance(x, int)`` — ``bool`` *is* a subclass of ``int``.
    ``0.0 == 0`` likewise. A well-behaved client never emits any of these, so the
    only thing that produces one is someone editing the claim: fail closed.
    """
    user = make_user(db, is_email_verified=True)
    token = jwt.encode(
        {
            "sub": str(user.id),
            "ver": forged,
            "exp": datetime.now(timezone.utc) + timedelta(days=30),
        },
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )

    resp = client.get(ME, headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 401


# --------------------------------------------------------------------------- #
# password change / reset
# --------------------------------------------------------------------------- #
def test_changing_a_password_kills_every_other_session(client, db):
    user = _password_user(db)
    other_device = auth_headers(user)

    resp = client.put(
        "/api/auth/change-password",
        headers=auth_headers(user),
        json={
            "current_password": "OldPassw0rd!",
            "new_password": "BrandNewPassw0rd!",
            "new_password_confirm": "BrandNewPassw0rd!",
        },
    )
    assert resp.status_code == 200

    assert client.get(ME, headers=other_device).status_code == 401


def test_changing_a_password_hands_the_caller_a_working_replacement(client, db):
    """Otherwise changing your password logs you out of the tab you did it in."""
    user = _password_user(db)

    resp = client.put(
        "/api/auth/change-password",
        headers=auth_headers(user),
        json={
            "current_password": "OldPassw0rd!",
            "new_password": "BrandNewPassw0rd!",
            "new_password_confirm": "BrandNewPassw0rd!",
        },
    )
    assert resp.status_code == 200

    replacement = resp.json()["access_token"]
    assert client.get(ME, headers={"Authorization": f"Bearer {replacement}"}).status_code == 200


def test_resetting_a_password_kills_every_session(client, db):
    """No replacement token here on purpose — a reset is an unauthenticated
    flow, and auto-logging-in whoever opened the emailed link would hand a
    session to anyone who intercepted it."""
    user = _password_user(db)
    stolen = auth_headers(user)

    user.password_reset_token = emailed_token_digest("reset-token-for-the-test")
    user.password_reset_expires = datetime.now(timezone.utc) + timedelta(hours=1)
    db.commit()

    resp = client.post(
        "/api/auth/reset-password",
        json={
            "token": "reset-token-for-the-test",
            "password": "RecoveredPassw0rd!",
            "password_confirm": "RecoveredPassw0rd!",
        },
    )
    assert resp.status_code == 200
    assert "access_token" not in resp.json()

    assert client.get(ME, headers=stolen).status_code == 401


def test_setting_a_first_password_does_not_sign_the_user_out(client, db):
    """A social-only account has no prior password for anyone to be holding, and
    this is the documented recovery path for an account H02 nulled out."""
    user = make_user(db, is_email_verified=True)
    user.password_hash = None
    db.commit()
    headers = auth_headers(user)

    resp = client.put(
        "/api/auth/set-password",
        headers=headers,
        json={
            "new_password": "FirstPassw0rd!",
            "new_password_confirm": "FirstPassw0rd!",
        },
    )
    assert resp.status_code == 200

    assert client.get(ME, headers=headers).status_code == 200


# --------------------------------------------------------------------------- #
# logout-all
# --------------------------------------------------------------------------- #
def test_logout_all_ends_the_calling_session_too(client, db):
    user = make_user(db, is_email_verified=True)
    phone = auth_headers(user)
    laptop = auth_headers(user)

    assert client.post("/api/auth/logout-all", headers=laptop).status_code == 200

    assert client.get(ME, headers=laptop).status_code == 401
    assert client.get(ME, headers=phone).status_code == 401
