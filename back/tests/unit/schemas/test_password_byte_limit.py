"""New passwords are bounded at bcrypt's real ceiling.

bcrypt hashes the first 72 BYTES and ignores the rest, so before this a
200-character passphrase authenticated on its prefix and two distinct passwords
sharing that prefix were interchangeable. Not exploitable on its own — it just
silently voided the extra entropy of the users who tried hardest.

The asymmetry below is the load-bearing part, and the reason this is a validator
on four fields rather than a `max_length` on all of them:

* **bytes, not characters** — 20 emoji are 20 characters and 80 bytes, which
  `Field(max_length=72)` would wave straight through into a truncating hash;
* **new passwords only** — an account created before this check may have a
  stored hash covering only the first 72 bytes of a longer password. Its client
  still sends the whole string at login, so a limit on `LoginRequest` would lock
  out precisely the users the finding is about.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas.auth import (
    PASSWORD_MAX_BYTES,
    ChangePasswordRequest,
    LoginRequest,
    ResetPasswordRequest,
    SetPasswordRequest,
    UserCreate,
)
from app.utils.security import _BCRYPT_MAX_BYTES

pytestmark = pytest.mark.unit

# 71 bytes, with every strength class present so length is the only thing under test.
OK_PASSWORD = "Aa1!" + "x" * 67
# 73 bytes — one over, same character classes.
TOO_LONG_ASCII = "Aa1!" + "x" * 69
# 24 characters, 84 bytes: passes any character-count cap, fails the byte cap.
TOO_LONG_MULTIBYTE = "Aa1!" + "🔑" * 20


def _build(field_owner: str, password: str):
    """Instantiate the schema that owns each of the four new-password fields."""
    if field_owner == "register":
        return UserCreate(email="a@example.com", password=password)
    if field_owner == "reset":
        return ResetPasswordRequest(
            token="t", password=password, password_confirm=password
        )
    if field_owner == "change":
        return ChangePasswordRequest(
            current_password="whatever",
            new_password=password,
            new_password_confirm=password,
        )
    if field_owner == "set":
        return SetPasswordRequest(
            new_password=password, new_password_confirm=password
        )
    raise AssertionError(f"unknown schema: {field_owner}")


NEW_PASSWORD_SCHEMAS = ["register", "reset", "change", "set"]


def test_the_cap_is_the_number_bcrypt_actually_stops_at():
    """Two constants in two modules; they must not drift apart.

    `utils/security.py` still truncates at its own copy for the legacy login
    path, so if these ever disagree the schema would accept a password the
    hasher then silently cuts — the exact bug this closes.
    """
    assert PASSWORD_MAX_BYTES == _BCRYPT_MAX_BYTES == 72


@pytest.mark.parametrize("schema", NEW_PASSWORD_SCHEMAS)
def test_a_password_inside_the_limit_is_accepted(schema):
    assert _build(schema, OK_PASSWORD) is not None


@pytest.mark.parametrize(
    "password", [TOO_LONG_ASCII, TOO_LONG_MULTIBYTE], ids=["ascii", "multibyte"]
)
@pytest.mark.parametrize("schema", NEW_PASSWORD_SCHEMAS)
def test_every_new_password_field_rejects_more_than_72_bytes(schema, password):
    with pytest.raises(ValidationError) as exc:
        _build(schema, password)

    # The user has to be told what is actually wrong, or "invalid password" on a
    # passphrase they just typed twice is unactionable.
    assert "bytes" in str(exc.value)


def test_the_multibyte_case_is_what_a_character_cap_would_have_missed():
    """24 characters, 84 bytes. A `max_length=72` would call this fine."""
    assert len(TOO_LONG_MULTIBYTE) < PASSWORD_MAX_BYTES
    assert len(TOO_LONG_MULTIBYTE.encode("utf-8")) > PASSWORD_MAX_BYTES


def test_login_still_accepts_a_password_longer_than_bcrypt_reads():
    """The blast-radius guard, and the reason this is not `Field(max_length=72)`.

    Users who registered before the cap have a hash covering only their first 72
    bytes. Their password manager still sends the full string; rejecting it here
    would be a lockout, not a hardening. Verification keeps truncating (see
    `utils/security._prepare`), so they authenticate exactly as before.
    """
    assert LoginRequest(email="a@example.com", password="a" * 200) is not None


def test_changing_a_password_does_not_reject_the_old_long_one():
    """Same argument, one step further in: `current_password` is a legacy value.

    A capped `current_password` would leave those accounts unable to *migrate*
    off the long password — the one action that gets them onto the new rule.
    """
    request = ChangePasswordRequest(
        current_password="a" * 200,
        new_password=OK_PASSWORD,
        new_password_confirm=OK_PASSWORD,
    )

    assert request.current_password == "a" * 200
