"""Login/registration hygiene: L06 (email case), L07 (enumeration), M07 (throttle).

These are the cheap oracles an attacker uses *before* the expensive attack — the
membership list that makes credential stuffing and targeted phishing worth
running at all.
"""

from __future__ import annotations

import pytest

from app.services.auth import authenticate_user, get_user_by_email, normalize_email
from app.services import login_throttle
from tests.factories import make_user


@pytest.fixture()
def open_registration(monkeypatch):
    """Sign-up is open on this server (closed is the default: settings.registration_enabled)."""
    from app.config import settings

    monkeypatch.setattr(settings, "registration_enabled", True)

PW = "CorrectHorse1!"


# --------------------------------------------------------------------------- #
# one mailbox, one account
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "lookup",
    ["Bob@Example.com", "bob@example.com", "BOB@EXAMPLE.COM", "  bob@example.com  "],
)
async def test_a_user_is_found_whatever_the_case(db, lookup):
    user = make_user(db, email="Bob@Example.com")

    found = await get_user_by_email(db, lookup)

    assert found is not None and found.id == user.id


@pytest.mark.asyncio
async def test_registering_a_case_variant_is_rejected_as_a_duplicate(client, db, open_registration):
    """The whole point of L06: `Bob@` and `bob@` are one mailbox, so they must be
    one account — otherwise every per-account limit is farmable by shifting a
    letter's case."""
    make_user(db, email="taken@example.com")

    resp = client.post(
        "/api/auth/register",
        json={"email": "TAKEN@example.com", "password": PW, "password_confirm": PW},
    )

    assert resp.status_code == 400


def test_normalize_email_folds_case_and_trims():
    assert normalize_email("  Bob@Example.COM ") == "bob@example.com"
    assert normalize_email("") == ""


def test_the_stored_address_keeps_the_users_own_capitalisation(client, db, open_registration):
    """Uniqueness is enforced on lower(email); there is nothing to gain from
    flattening the local part, and it renders back wrong if we do.

    The *domain* does get lowercased, but not by us — Pydantic's ``EmailStr``
    normalises it, which is correct (domains genuinely are case-insensitive)
    and is why this asserts on the local part.
    """
    resp = client.post(
        "/api/auth/register",
        json={"email": " Bob.Smith@Example.com ", "password": PW, "password_confirm": PW},
    )
    assert resp.status_code == 201

    stored = resp.json()["email"]
    assert stored.startswith("Bob.Smith@"), stored
    assert stored == stored.strip()


# --------------------------------------------------------------------------- #
# the login timing oracle
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_login_hashes_a_password_even_when_the_account_does_not_exist(db, monkeypatch):
    """bcrypt used to run *only* on the existing-account path, so a >200 ms
    response meant "this person is a customer" and <30 ms meant they were not —
    no error-message difference needed."""
    calls: list[str] = []

    from app.services import auth as auth_service

    async def _spy(plain, hashed):
        calls.append(hashed)
        return False

    monkeypatch.setattr(auth_service, "verify_password_async", _spy)

    with pytest.raises(Exception):
        await authenticate_user(db, "nobody-at-all@example.com", "whatever")

    assert calls, "no bcrypt comparison happened for a missing account"
    assert calls[0] == auth_service._DUMMY_PASSWORD_HASH


@pytest.mark.asyncio
async def test_login_hashes_a_password_for_a_google_only_account(db, monkeypatch):
    """Same oracle, second branch: an account with password_hash NULL used to
    return 401 without ever reaching bcrypt."""
    user = make_user(db)
    user.password_hash = None
    db.commit()

    from app.services import auth as auth_service

    calls: list[str] = []

    async def _spy(plain, hashed):
        calls.append(hashed)
        return False

    monkeypatch.setattr(auth_service, "verify_password_async", _spy)

    with pytest.raises(Exception):
        await authenticate_user(db, user.email, "whatever")

    assert calls == [auth_service._DUMMY_PASSWORD_HASH]


# --------------------------------------------------------------------------- #
# a throttle, not a lockout
# --------------------------------------------------------------------------- #
def test_the_delay_only_starts_after_the_threshold_and_is_capped():
    assert login_throttle._delay_for(0) == 0.0
    assert login_throttle._delay_for(login_throttle.FAILURE_THRESHOLD) == 0.0
    assert login_throttle._delay_for(login_throttle.FAILURE_THRESHOLD + 1) == 1.0
    assert login_throttle._delay_for(login_throttle.FAILURE_THRESHOLD + 2) == 2.0
    # Unbounded growth would be an account-lockout DoS by another name.
    assert login_throttle._delay_for(login_throttle.FAILURE_THRESHOLD + 50) == 8.0


def test_the_throttle_keys_are_digests_not_addresses():
    """These live in the same Redis the Celery broker uses. "Which addresses have
    accounts" is exactly what this feature exists to keep secret."""
    key = login_throttle._fail_key("victim@example.com")

    assert "victim" not in key and "example.com" not in key


def test_case_variants_share_one_throttle_bucket():
    assert login_throttle._fail_key("Bob@Example.com") == login_throttle._fail_key(
        " bob@example.com "
    )


@pytest.mark.asyncio
async def test_the_throttle_fails_open_when_redis_is_down(monkeypatch):
    """A broken throttle must never become a login outage."""

    def _boom():
        raise RuntimeError("redis is gone")

    monkeypatch.setattr(login_throttle, "_redis", _boom)

    # Must return promptly and without raising.
    await login_throttle.throttle_login_attempt("someone@example.com", "1.2.3.4")
    login_throttle.record_login_failure("someone@example.com")
    login_throttle.record_login_success("someone@example.com", "1.2.3.4")
