"""`SERVICE_ROLE` scopes which secrets a container must hold (/ plan 1.4).

`agent-worker` runs chat turns that fetch URLs supplied by chat users. Had it
loaded the same `back/.env.production` as the API, its own environment would
carry `sk_live_`, the Fernet key that decrypts every user's OAuth tokens, the
superuser `DATABASE_URL` and the Telegram bot token.

Handing it a smaller env file was impossible while the validator demanded those
values from *every* production container: the worker simply crash-looped. These
tests pin the two halves of the fix — the demand really is narrower for that
role, and it is unchanged for everyone else.
"""

from __future__ import annotations

import pytest

from app import edition
from tests.factories.config_settings import LIVE_PRODUCTION, VALID_FERNET_KEY
from tests.factories.config_settings import settings_from as _settings
from tests.factories.config_settings import validator_messages as _messages

# What the chat-agent role legitimately needs. The models through OpenRouter
# (and, on the cloud, Claude through the official Anthropic API: test_service_role_scoping_cloud).
# R2 because the agent *deletes* media when it archives or rewrites a post.
AGENT_ESSENTIALS = {
    "openrouter_api_key": "sk-or-v1-something",
    "r2_account_id": "acct",
    "r2_access_key_id": "akid",
    "r2_secret_access_key": "secret",
}

# The secrets the agent worker must be able to boot WITHOUT — that is the whole
# reason the role exists.
STRIPPED = {
    "jwt_secret_key": "",
    "token_encryption_key": None,
    "stripe_secret_key": None,
    "stripe_webhook_secret": None,
    "stripe_starter_price_id": None,
    "stripe_growth_price_id": None,
    "stripe_studio_price_id": None,
    "stripe_agency_price_id": None,
}

#: What else an agent worker holds, and is left without, on the cloud.
CLOUD_UNSET: dict = {}
if edition.CLOUD:
    from tests.unit.config.test_service_role_scoping_cloud import CLOUD_ESSENTIALS, CLOUD_UNSET

    AGENT_ESSENTIALS.update(CLOUD_ESSENTIALS)


def _agent(**overrides):
    """A production agent-worker config, with the app-only secrets stripped out."""
    base = {
        **LIVE_PRODUCTION,
        **AGENT_ESSENTIALS,
        **STRIPPED,
        **CLOUD_UNSET,
        "r2_endpoint_url": None,
        "service_role": "agent-worker",
    }
    base.update(overrides)
    return _settings(**base)


# --------------------------------------------------------------------------- #
# The chat-agent worker
# --------------------------------------------------------------------------- #
def test_the_agent_worker_boots_without_jwt_fernet_or_stripe():
    """Chat fetches whatever URL a free user pastes. It ran on the default
    queue — inside celery-worker, holding every production secret and mounting
    30 days of database dumps — until this role existed."""
    settings = _agent()

    assert settings.is_agent_worker is True


# The model keys a worker must hold are the cloud's check (`config_edition.edition_worker_errors`).
# --------------------------------------------------------------------------- #
# Nothing else moves
# --------------------------------------------------------------------------- #
def test_the_default_role_is_unchanged_and_still_demands_everything():
    """`service_role` defaults to "api", so upgrading changes no deployment."""
    with pytest.raises(ValueError) as exc:
        _settings(**{**LIVE_PRODUCTION, "token_encryption_key": None})

    assert "TOKEN_ENCRYPTION_KEY is not set" in _messages(exc)


@pytest.mark.parametrize("typo", ["kbworker", "agentworker", "agent worker", "worker"])
def test_an_unrecognised_role_is_treated_as_the_api_role(typo):
    """Fail *safe* on a typo: `SERVICE_ROLE=agentworker` must not silently buy the
    relaxed contract. Anything that is not a known worker role keeps the full
    requirement, so a mistake costs a crash-loop, never a quiet downgrade."""
    with pytest.raises(ValueError) as exc:
        _settings(
            **{
                **LIVE_PRODUCTION,
                **AGENT_ESSENTIALS,
                "service_role": typo,
                "token_encryption_key": None,
            }
        )

    assert "TOKEN_ENCRYPTION_KEY is not set" in _messages(exc)


def test_the_api_role_is_not_flagged_as_the_agent_worker():
    assert _settings(**LIVE_PRODUCTION).is_agent_worker is False
    assert (
        _settings(**{**LIVE_PRODUCTION, "service_role": "celery-worker"}).is_agent_worker
        is False
    )


def test_the_role_name_is_matched_case_and_separator_insensitively():
    """`SERVICE_ROLE` is hand-written into an env file; `agent_worker` and
    `AGENT-Worker` are the same intent as `agent-worker`."""
    for spelling in ("AGENT-WORKER", "agent_worker", "  agent-worker  "):
        assert _agent(service_role=spelling).is_agent_worker is True, spelling


def test_a_debug_build_skips_the_role_checks_like_every_other_guard():
    """Local onboarding must not need R2 credentials."""
    settings = _settings(
        **{
            **LIVE_PRODUCTION,
            "environment": "development",
            "debug": True,
            "service_role": "agent-worker",
            "openrouter_api_key": None,
            "stripe_secret_key": None,
        }
    )

    assert settings.is_agent_worker is True
