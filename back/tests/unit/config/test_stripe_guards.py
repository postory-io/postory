"""`app.config.Settings._validate_production_secrets` — the boot-time production guards.

This validator stands between a deploy typo and a silent outage: `DEBUG=true` in
production skips the whole block, and the hosted edition's payment keys are checked
here too. None of those fail loudly at runtime — they only ever fail here, at import.

The same validator's secrets half (JWT secret, token encryption key) is covered by
`test_production_secret_guards.py`; baselines are shared via
`tests.factories.config_settings`, whose docstring explains why every baseline must be
a complete dict.
"""

from __future__ import annotations

import logging

import pytest

from app.config import Settings
from tests.factories.config_settings import (
    BLANK_LOCAL,
    LIVE_PRODUCTION,
    NON_PRODUCTION_HARDENED,
)
from tests.factories.config_settings import money_warnings as _test_key_warnings
from tests.factories.config_settings import settings_from as _settings
from tests.factories.config_settings import validator_messages as _messages


# ─── the premise every other test rests on ──────────────────────────────────


# ─── U92 — DEBUG in production ──────────────────────────────────────────────


def test_production_with_debug_true_refuses_to_boot():
    """`debug` short-circuits the validator four lines later, so a production deploy that
    inherited DEBUG=true from .env.example would skip every payment and secret check
    *and* expose /docs, localhost CORS and verbose 500 bodies. Must not boot.
    """
    with pytest.raises(ValueError) as exc:
        _settings(debug=True)

    assert "DEBUG must be false when ENVIRONMENT=production" in _messages(exc)


def test_production_debug_is_rejected_even_with_perfect_stripe_config():
    """The DEBUG guard is unconditional — it is not a fallback for "something else is
    also wrong". A fully live, fully valid config plus DEBUG=true still fails.
    """
    with pytest.raises(ValueError) as exc:
        _settings(debug=True, stripe_allow_test_in_prod=False)

    messages = _messages(exc)
    assert "DEBUG must be false" in messages
    assert "Insecure production configuration" not in messages


@pytest.mark.parametrize("environment", ["prod", "PRODUCTION", "  Production  "])
def test_production_is_matched_case_and_whitespace_insensitively(environment):
    """`ENVIRONMENT` is hand-typed into a .env on a server. "prod", "Production" and a
    stray trailing space must all count as production, or the guards quietly disarm.
    """
    with pytest.raises(ValueError) as exc:
        _settings(environment=environment, debug=True)

    assert "DEBUG must be false" in _messages(exc)


# ─── U93 — live keys outside production ─────────────────────────────────────


# ─── U94 — local onboarding ─────────────────────────────────────────────────


# ─── U95 — missing production secrets ───────────────────────────────────────


_PLAN_SETTINGS = [
    "stripe_starter_price_id", "stripe_growth_price_id", "stripe_studio_price_id",
    "stripe_agency_price_id", "subscription_sales_enabled",
]


def _plan_settings(monkeypatch, base: dict, **overrides) -> list:
    """The plan settings of an environment that names none of them."""
    for name in _PLAN_SETTINGS:
        monkeypatch.delenv(name.upper(), raising=False)
    bare = {k: v for k, v in base.items() if k not in _PLAN_SETTINGS}
    settings = Settings(_env_file=None, **{**bare, **overrides})
    return [getattr(settings, name) for name in _PLAN_SETTINGS]


# ─── U96 — test-mode keys in production ─────────────────────────────────────


# ─── U97 — the deliberate test-money escape hatch ───────────────────────────


# ─── the "prod" alias must arm the money block, not only the DEBUG guard ────


# ─── U99 — the happy path ───────────────────────────────────────────────────


def test_fully_live_production_config_constructs_without_warning(caplog):
    """The shape of a real production deploy. If this ever fails, the guards have
    become impossible to satisfy and nothing can boot — and the loud test-money
    warning must be absent, so it keeps its meaning when it does appear.
    """
    with caplog.at_level(logging.WARNING, logger="uvicorn.error"):
        _settings()

    # Not just "no test-money warning" — a clean production boot logs nothing at all
    # on uvicorn.error, so a future guard that degrades to a warning instead of a
    # raise still shows up here rather than passing unnoticed.
    assert [r.getMessage() for r in caplog.records if r.name == "uvicorn.error"] == []
