"""`_validate_production_secrets` — the secrets half: JWT + token encryption.

Same model validator as `test_stripe_guards.py`, same boot, same accumulated `errors`
list, but a different failure mode. The payment guards protect revenue; these two
protect every account and every stored OAuth token, and both fail *silently* at
runtime:

* a deploy left on `_DEFAULT_JWT_SECRET` (a literal committed to this repo) verifies
  forged `is_admin` tokens perfectly — there is no runtime signal at all;
* with no / a malformed `TOKEN_ENCRYPTION_KEY`, `utils/crypto.py` falls back to
  storing values verbatim, so X and Threads access + refresh tokens land in the
  database in plaintext and nothing logs it.

Before this file these three branches had no test anywhere in `back/tests/` —
`tests/unit/config/` is the only place in the suite that constructs `Settings` at all.
"""

from __future__ import annotations

import pytest

from app.config import _DEFAULT_JWT_SECRET
from tests.factories.config_settings import (
    BLANK_LOCAL,
    NON_PRODUCTION_HARDENED,
    VALID_FERNET_KEY,
)
from tests.factories.config_settings import settings_from as _settings
from tests.factories.config_settings import validator_messages as _messages


# ─── JWT signing key ────────────────────────────────────────────────────────


def test_production_on_the_default_jwt_secret_refuses_to_boot():
    """The committed placeholder signs tokens that this API accepts as genuine, so a
    prod deploy that kept it hands out admin sessions to anyone who reads the repo.
    """
    with pytest.raises(ValueError) as exc:
        _settings(jwt_secret_key=_DEFAULT_JWT_SECRET)

    assert "JWT_SECRET_KEY is unset or still the insecure default" in _messages(exc)


def test_production_with_an_empty_jwt_secret_refuses_to_boot():
    """`JWT_SECRET_KEY=` in a .env reads as `""`, not as "absent" — the field default
    never applies, so the `== _DEFAULT_JWT_SECRET` half of the guard misses it
    entirely. The `or not self.jwt_secret_key` half is what catches it; without that
    clause HS256 would happily sign every token with the empty key.
    """
    with pytest.raises(ValueError) as exc:
        _settings(jwt_secret_key="")

    assert "JWT_SECRET_KEY is unset or still the insecure default" in _messages(exc)


def test_a_real_jwt_secret_is_accepted():
    """Negative control. The four raising cases here only assert that *something*
    raised; if the guard were tightened to reject everything, they would all still be
    green while no environment could boot.
    """
    settings = _settings(jwt_secret_key="a-genuinely-random-64-char-production-secret")

    assert settings.jwt_secret_key != _DEFAULT_JWT_SECRET


@pytest.mark.parametrize("secret", [_DEFAULT_JWT_SECRET, ""])
@pytest.mark.parametrize("frontend_url", ["http://localhost:5550", "https://posts.example.com"])
def test_the_default_jwt_secret_is_refused_in_debug_whatever_frontend_url_says(secret, frontend_url):
    """DEBUG is no proof of a laptop, nor a localhost FRONTEND_URL of a port only this machine
    reaches (a dev stack publishes on every interface): the published default would let anyone
    who reaches it forge a session. A debug build with its own secret still boots (BLANK_LOCAL)."""
    with pytest.raises(ValueError) as exc:
        _settings({**BLANK_LOCAL, "jwt_secret_key": secret, "frontend_url": frontend_url})

    assert "JWT_SECRET_KEY" in str(exc.value)


# ─── OAuth token encryption key ─────────────────────────────────────────────


def test_production_without_a_token_encryption_key_refuses_to_boot():
    """No key means `encrypt_value()` returns its input, so every stored X / Threads
    access and refresh token is plaintext in the database. Nothing at runtime says so
    — the columns still read back correctly, which is exactly why it survives.
    """
    with pytest.raises(ValueError) as exc:
        _settings(token_encryption_key=None)

    assert "TOKEN_ENCRYPTION_KEY is not set" in _messages(exc)


@pytest.mark.parametrize(
    "bad_key",
    [
        "not-a-fernet-key",  # not base64 at all
        "c2hvcnQ=",  # valid base64, wrong length (5 bytes, needs 32)
    ],
)
def test_production_with_a_malformed_token_encryption_key_refuses_to_boot(bad_key):
    """Presence is not enough — Fernet needs url-safe base64 of exactly 32 bytes. A
    truncated or hand-typed key is *present*, so a presence-only check would pass it
    and the failure would surface as the same plaintext fallback. The second case is
    the nastier one: it is legal base64, so only really constructing the cipher
    catches it.
    """
    with pytest.raises(ValueError) as exc:
        _settings(token_encryption_key=bad_key)

    assert "is not a valid Fernet key" in _messages(exc)


def test_a_valid_token_encryption_key_is_accepted():
    """Negative control for the Fernet construction: the guard must accept the exact
    shape `Fernet.generate_key()` produces, or no production deploy can boot.
    """
    settings = _settings()

    assert settings.token_encryption_key == VALID_FERNET_KEY


# ─── scope of the two guards ────────────────────────────────────────────────


def test_both_secret_guards_apply_to_a_non_production_deploy_without_debug():
    """Neither guard is gated on `is_production` — only on `not debug`. A staging box
    with `DEBUG=false` gets them too, which is deliberate: staging is where a missing
    encryption key is supposed to be caught. Both errors must appear together, since
    they accumulate into one message rather than short-circuiting.
    """
    with pytest.raises(ValueError) as exc:
        _settings(
            NON_PRODUCTION_HARDENED,
            jwt_secret_key=_DEFAULT_JWT_SECRET,
            token_encryption_key=None,
        )

    messages = _messages(exc)
    assert "JWT_SECRET_KEY is unset or still the insecure default" in messages
    assert "TOKEN_ENCRYPTION_KEY is not set" in messages
