"""Baselines for constructing `app.config.Settings` directly in a test.

Shared by `tests/unit/config/test_stripe_guards.py` and
`tests/unit/config/test_production_secret_guards.py` — two halves of the same
`_validate_production_secrets` model validator.

WHY EVERY BASELINE IS A COMPLETE DICT
=====================================
`Settings` is a pydantic-settings model, so any field left out of the init kwargs is
filled from `os.environ`. This pytest process does not run with placeholder payment
values: `tests/conftest.py` uses `os.environ.setdefault`, and the `back` container
already exports the developer's real payment-provider **test** credentials from `.env.local`.
An omitted field therefore does not become `None` — it silently becomes a working
value, and a "missing secret" case constructs happily and passes for nothing.
"""

from __future__ import annotations

import logging

import pytest

from app.config import Settings

# Verified to construct a Fernet cipher (the key `tests/conftest.py` installs). The
# validator really instantiates `Fernet`, so a junk value here would append an
# unrelated error to every production case and let payment assertions pass for the
# wrong reason.
VALID_FERNET_KEY = "cG9zdG9yeS10ZXN0LWZlcm5ldC1rZXktMzJieXRlcyE="

# A production config that passes every check. Each test mutates exactly one thing,
# so a failure names the guard under test instead of a pile of unrelated errors.
LIVE_PRODUCTION = {
    "environment": "production",
    "debug": False,
    "jwt_secret_key": "0f3c9b1a-not-the-default-random-production-secret",
    "token_encryption_key": VALID_FERNET_KEY,
    "stripe_secret_key": "sk_live_51AbCdEf",
    "stripe_public_key": "pk_live_51AbCdEf",
    "stripe_webhook_secret": "whsec_liveEndpointSecret",
    "stripe_starter_price_id": "price_starter_live",
    "stripe_growth_price_id": "price_growth_live",
    "stripe_studio_price_id": "price_studio_live",
    "stripe_agency_price_id": "price_agency_live",
    "stripe_allow_test_in_prod": False,
    "owner_code": "setup-code",  # the open edition's own rule; the cloud one has no such setting
}

# A hardened NON-production deploy (staging): debug=False, so every presence check
# applies, but `is_production` is False so the live-mode rules do not. This is the
# only baseline that can tell "production-only" guards apart from global ones — under
# BLANK_LOCAL the debug short-circuit would hide the difference.
NON_PRODUCTION_HARDENED = {
    **LIVE_PRODUCTION,
    "environment": "staging",
    "stripe_secret_key": "sk_test_51AbCdEf",
    "stripe_public_key": "pk_test_51AbCdEf",
}

# A laptop with nothing configured: the local-onboarding path the validator promises
# to leave alone.
BLANK_LOCAL = {
    **LIVE_PRODUCTION,
    "environment": "development",
    "debug": True,
    "jwt_secret_key": "a-local-development-secret",
    "token_encryption_key": None,
    "stripe_secret_key": None,
    "stripe_public_key": None,
    "stripe_webhook_secret": None,
    "stripe_starter_price_id": None,
    "stripe_growth_price_id": None,
    "stripe_studio_price_id": None,
    "stripe_agency_price_id": None,
}

WARNING_MARKER = "STRIPE_ALLOW_TEST_IN_PROD=true"


def settings_from(base: dict = LIVE_PRODUCTION, **overrides) -> Settings:
    """Build Settings from explicit kwargs only — never from the ambient env."""
    return Settings(**{**base, **overrides})


def validator_messages(excinfo: pytest.ExceptionInfo) -> str:
    """The validator's own messages, without pydantic's `input_value=…` echo.

    `str(ValidationError)` embeds a repr of the whole input dict, so
    `"sk_live_" in str(exc.value)` would match the echoed *input* and pass even if
    the guard never fired. Read the structured messages instead.
    """
    return "\n".join(err["msg"] for err in excinfo.value.errors())


def money_warnings(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """The `STRIPE_ALLOW_TEST_IN_PROD=true` boot warning records, if any."""
    return [
        r
        for r in caplog.records
        if r.name == "uvicorn.error" and WARNING_MARKER in r.getMessage()
    ]
