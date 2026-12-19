"""Email-verification tokens expire.

`verify_email` matched `users.email_verification_token` with no expiry check at
all, while its twin `reset_password` had enforced a one-hour window since the
beginning. A verification link sitting in a years-old inbox still verified the
address, auto-logged the account in and minted a fresh 30-day JWT — so the
mailbox stayed a permanent, non-revocable key to the account.

Three properties, and the third is the one a careless fix breaks:

* a fresh token works and clears both halves on success;
* a token past its 24 h window is refused, with the same 404 and the same
  message an unknown token gets (the pair must stay indistinguishable);
* a token with a **NULL** deadline still works. The column shipped without a
  backfill, so every link already in a user's inbox has no deadline to compare
  against — and neither do the tokens written by the admin panel or the e2e
  seeding router, which do not set one. Rejecting those would strand real users
  mid-verification for no security gain. `password_reset_expires` reads NULL the
  same way.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from app.config import settings
from app.models.user import User
from app.services.auth import EMAIL_VERIFICATION_TTL, verify_email
from app.utils.security import emailed_token_digest
from tests.factories import make_user

pytestmark = pytest.mark.db


def _pending(db, *, expires):
    """An unverified user holding a verification token with the given deadline;
    ``link_token`` is the raw token its letter carried (the row keeps its digest)."""
    token = f"tok-{uuid.uuid4().hex}"
    user = make_user(
        db,
        is_email_verified=False,
        email_verification_token=emailed_token_digest(token),
        email_verification_expires=expires,
    )
    user.link_token = token
    return user


async def test_a_fresh_token_verifies_and_clears_both_halves(db):
    user = _pending(db, expires=datetime.now(timezone.utc) + timedelta(hours=1))
    token = user.link_token

    verified = await verify_email(db, token)

    assert verified.is_email_verified is True
    # The verified-registration anchor is stamped in the same commit.
    assert verified.email_verified_at is not None
    assert verified.email_verification_token is None
    # Leaving a stale deadline on a consumed token is harmless but misleading;
    # the reset path clears both, so this one does too.
    assert verified.email_verification_expires is None


async def test_an_expired_token_is_refused(db):
    user = _pending(db, expires=datetime.now(timezone.utc) - timedelta(seconds=1))

    with pytest.raises(HTTPException) as exc:
        await verify_email(db, user.link_token)

    assert exc.value.status_code == 404
    db.refresh(user)
    assert user.is_email_verified is False


async def test_an_expired_token_is_indistinguishable_from_an_unknown_one(db):
    """Same status, same detail. A different message would be an oracle.

    It would tell a stranger holding a leaked link whether the address is a real
    account that merely ran out of time.
    """
    user = _pending(db, expires=datetime.now(timezone.utc) - timedelta(days=400))

    with pytest.raises(HTTPException) as expired:
        await verify_email(db, user.link_token)
    with pytest.raises(HTTPException) as unknown:
        await verify_email(db, f"no-such-token-{uuid.uuid4().hex}")

    assert (expired.value.status_code, expired.value.detail) == (
        unknown.value.status_code,
        unknown.value.detail,
    )


async def test_an_expired_token_is_left_in_place_so_a_resend_can_rotate_it(db):
    """Deliberate: clearing it on a failed attempt would strand the account.

    The way back is "resend verification email", which rewrites the token and
    the deadline together. Wiping the column here would leave the user with no
    token, and the resend path with nothing to rotate.
    """
    user = _pending(db, expires=datetime.now(timezone.utc) - timedelta(hours=48))
    stored = user.email_verification_token

    with pytest.raises(HTTPException):
        await verify_email(db, user.link_token)

    db.refresh(user)
    assert user.email_verification_token == stored


async def test_a_token_with_no_recorded_deadline_still_works(db):
    """The grandfather clause — the reason this needed no backfill.

    Rows predating the column, plus everything an admin or the e2e seeding
    router writes, carry NULL here.
    """
    user = _pending(db, expires=None)

    verified = await verify_email(db, user.link_token)

    assert verified.is_email_verified is True


async def test_a_second_verification_keeps_the_first_anchor(db):
    """First verification wins: `email_verified_at` is never overwritten.

    The admin panel resets `is_email_verified` on an email swap, so a row can be
    verified twice; the activation cohort anchor must stay the first moment.
    """
    first = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    user = _pending(db, expires=None)
    user.email_verified_at = first
    db.commit()

    verified = await verify_email(db, user.link_token)

    assert verified.is_email_verified is True
    assert verified.email_verified_at == first


def test_the_window_is_a_day_not_the_reset_path_s_hour():
    """Not a copy-paste of `reset_password`, and not an accident.

    Verification is the first thing a new user does, not an "I lost control of
    this account" path — people sign up at night and read the mail the next
    morning. An hour here would be a signup-funnel bug wearing a security hat.
    """
    assert EMAIL_VERIFICATION_TTL == timedelta(hours=24)
    assert EMAIL_VERIFICATION_TTL > timedelta(hours=1)
    # ...and still far short of the session the link mints on the way through.
    assert EMAIL_VERIFICATION_TTL < timedelta(days=settings.access_token_expire_days)


def test_the_column_is_mapped():
    """A model-only column would pass every test above and 500 in production.

    Migration/model parity is the schema-drift suite's job; this is the cheap
    local half, so a rename in one place fails here first.
    """
    assert "email_verification_expires" in User.__table__.columns
