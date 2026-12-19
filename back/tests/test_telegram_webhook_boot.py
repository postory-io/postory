"""Telegram webhook at worker boot: read getWebhookInfo before any setWebhook.

Prod 2026-11-14T01:14Z: a worker boot re-sent setWebhook for a URL
Telegram already had, a ~47 s Telegram-side stall outlasted its retries, and the
ERROR paged INFRA though the webhook was correct throughout. Every boot after the
hourly claim expired did that (~8-10 calls a day). These pin the boot path
(`app.main._init_telegram_bot`):

* registration already matches → no setWebhook, the claim is kept, no ERROR;
* it differs (url, allowed_updates, or our secret's digest) → setWebhook, whose
  failure stays an ERROR and releases the claim;
* getWebhookInfo unreachable → a WARNING only, claim released, no setWebhook;
* getWebhookInfo refused → ERROR, claim released;
* no log record carries the bot token or the webhook's secret path.
"""
from __future__ import annotations

import logging

import httpx
import pytest

from app import main
from app.services import telegram as tg
from app.services import telegram_link
from tests.support.fakes.redis import fake_redis  # noqa: F401 - registers the fixture
from tests.support.fakes.telegram import (  # noqa: F401 - registers the fixture
    BOT_TOKEN,
    SET_WEBHOOK,
    fake_telegram,
)

GET_WEBHOOK_INFO = "getWebhookInfo"
BASE_URL = "https://api.postory.test"
SECRET_PATH = "hook-path-0f9e8d7c6b5a"
SECRET_TOKEN = "s3cr3t-header-token"
WEBHOOK_URL = f"{BASE_URL}/api/telegram/webhook/{SECRET_PATH}"
CLAIM = main._TELEGRAM_WEBHOOK_CLAIM_KEY
DIGEST = main._TELEGRAM_WEBHOOK_DIGEST_KEY


def _info(url=WEBHOOK_URL, allowed=("message", "my_chat_member"), **extra):
    result = {"url": url, "has_custom_certificate": False, "pending_update_count": 0}
    if allowed is not None:
        result["allowed_updates"] = list(allowed)
    result.update(extra)
    return {"ok": True, "result": result}


@pytest.fixture(autouse=True)
def _boot(monkeypatch, fake_telegram, fake_redis, caplog):
    """A freshly booted worker with the webhook configured and no waits taken."""
    monkeypatch.setattr(main.settings, "api_public_base_url", BASE_URL)
    monkeypatch.setattr(main.settings, "postory_telegram_webhook_path", SECRET_PATH)
    monkeypatch.setattr(main.settings, "postory_telegram_webhook_secret", SECRET_TOKEN)
    monkeypatch.setattr(telegram_link, "_BOT_USERNAME", None)

    async def _no_sleep(_seconds):
        return None

    monkeypatch.setattr(tg.asyncio, "sleep", _no_sleep)
    caplog.set_level(logging.INFO)
    yield
    # No log line, at any level, carries the token or the webhook's secret path.
    for record in caplog.records:
        text = record.getMessage()
        assert BOT_TOKEN not in text, text
        assert SECRET_PATH not in text, text


def _errors(caplog):
    return [r for r in caplog.records if r.levelno >= logging.ERROR]


def _store_current_digest(fake_redis):
    fake_redis.set(DIGEST, main._telegram_webhook_digest(WEBHOOK_URL, SECRET_TOKEN))


async def test_matching_registration_skips_set_webhook(fake_telegram, fake_redis, caplog):
    _store_current_digest(fake_redis)
    fake_telegram.queue_response(status_code=200, body=_info(), method=GET_WEBHOOK_INFO)

    await main._init_telegram_bot()

    assert fake_telegram.calls_for(SET_WEBHOOK) == []
    assert fake_redis.get(CLAIM) == "1"
    assert _errors(caplog) == []
    assert any(
        r.getMessage() == "Telegram webhook already registered" for r in caplog.records
    )


async def test_allowed_updates_compare_as_a_set(fake_telegram, fake_redis, caplog):
    _store_current_digest(fake_redis)
    fake_telegram.queue_response(
        status_code=200,
        body=_info(allowed=("my_chat_member", "message")),
        method=GET_WEBHOOK_INFO,
    )
    await main._init_telegram_bot()
    assert fake_telegram.calls_for(SET_WEBHOOK) == []


@pytest.mark.parametrize(
    "body",
    [
        _info(url="https://old.postory.test/api/telegram/webhook/old"),
        _info(url=""),
        _info(allowed=("message",)),
        _info(allowed=None),
    ],
    ids=["other-url", "no-webhook", "other-allowed-updates", "default-allowed-updates"],
)
async def test_differing_registration_sets_the_webhook(
    fake_telegram, fake_redis, caplog, body
):
    _store_current_digest(fake_redis)
    fake_telegram.queue_response(status_code=200, body=body, method=GET_WEBHOOK_INFO)

    await main._init_telegram_bot()

    payloads = fake_telegram.payloads(SET_WEBHOOK)
    assert len(payloads) == 1
    assert payloads[0]["url"] == WEBHOOK_URL
    assert payloads[0]["secret_token"] == SECRET_TOKEN
    assert fake_redis.get(CLAIM) == "1"
    assert _errors(caplog) == []


async def test_unknown_secret_digest_sets_the_webhook_once(fake_telegram, fake_redis):
    """Telegram never reports the secret token: a rotated secret (or the first boot
    after this change) registers once, then later boots skip."""
    fake_redis.set(DIGEST, "digest-of-an-older-secret")
    fake_telegram.queue_response(status_code=200, body=_info(), method=GET_WEBHOOK_INFO)
    await main._init_telegram_bot()
    assert len(fake_telegram.calls_for(SET_WEBHOOK)) == 1
    assert fake_redis.get(DIGEST) == main._telegram_webhook_digest(
        WEBHOOK_URL, SECRET_TOKEN
    )

    fake_redis.delete(CLAIM)  # the hour passed
    fake_telegram.queue_response(status_code=200, body=_info(), method=GET_WEBHOOK_INFO)
    await main._init_telegram_bot()
    assert len(fake_telegram.calls_for(SET_WEBHOOK)) == 1


async def test_set_webhook_failure_is_an_error_and_releases_the_claim(
    fake_telegram, fake_redis, caplog
):
    fake_telegram.queue_response(
        status_code=200, body=_info(url=""), method=GET_WEBHOOK_INFO
    )
    fake_telegram.network_error(
        httpx.ReadTimeout(f"https://api.telegram.org/bot{BOT_TOKEN}/setWebhook"),
        method=SET_WEBHOOK,
        sticky=True,
    )

    await main._init_telegram_bot()

    assert len(fake_telegram.calls_for(SET_WEBHOOK)) == tg.READ_RETRIES + 1
    assert [r.getMessage().split(":")[0] for r in _errors(caplog)] == [
        "Telegram setWebhook failed"
    ]
    assert fake_redis.get(CLAIM) is None
    assert fake_redis.get(DIGEST) is None


@pytest.mark.parametrize(
    "script",
    [
        lambda f: f.network_error(
            httpx.ReadTimeout(
                f"https://api.telegram.org/bot{BOT_TOKEN}/getWebhookInfo"
            ),
            method=GET_WEBHOOK_INFO,
            sticky=True,
        ),
        lambda f: f.network_error(method=GET_WEBHOOK_INFO, sticky=True),
        lambda f: f.fail(status_code=502, description="Bad Gateway",
                         method=GET_WEBHOOK_INFO, sticky=True),
        lambda f: f.rate_limit(retry_after=3, method=GET_WEBHOOK_INFO, sticky=True),
    ],
    ids=["read-timeout", "connect-error", "5xx", "429-past-budget"],
)
async def test_unreachable_info_warns_and_releases_the_claim(
    fake_telegram, fake_redis, caplog, script
):
    script(fake_telegram)

    await main._init_telegram_bot()

    assert fake_telegram.calls_for(SET_WEBHOOK) == []
    assert fake_redis.get(CLAIM) is None
    assert _errors(caplog) == []
    warnings = [
        r for r in caplog.records
        if r.levelno == logging.WARNING and r.name == "app.main"
    ]
    assert len(warnings) == 1
    assert "getWebhookInfo unreachable" in warnings[0].getMessage()


async def test_read_timeout_uses_the_full_retry_budget(fake_telegram, fake_redis):
    fake_telegram.network_error(
        httpx.ReadTimeout("slow"), method=GET_WEBHOOK_INFO, sticky=True
    )
    await main._init_telegram_bot()
    assert len(fake_telegram.calls_for(GET_WEBHOOK_INFO)) == tg.READ_RETRIES + 1


@pytest.mark.parametrize(
    "script",
    [
        lambda f: f.fail(status_code=401, description="Unauthorized",
                         method=GET_WEBHOOK_INFO),
        lambda f: f.queue_response(status_code=200, body={"ok": False},
                                   method=GET_WEBHOOK_INFO),
    ],
    ids=["401", "ok-false"],
)
async def test_rejected_info_is_an_error_and_releases_the_claim(
    fake_telegram, fake_redis, caplog, script
):
    script(fake_telegram)

    await main._init_telegram_bot()

    assert fake_telegram.calls_for(SET_WEBHOOK) == []
    assert fake_redis.get(CLAIM) is None
    assert [r.getMessage().split(":")[0] for r in _errors(caplog)] == [
        "Telegram getWebhookInfo rejected"
    ]


async def test_held_claim_skips_the_check(fake_telegram, fake_redis):
    fake_redis.set(CLAIM, "1")
    await main._init_telegram_bot()
    assert fake_telegram.calls_for(GET_WEBHOOK_INFO) == []
    assert fake_telegram.calls_for(SET_WEBHOOK) == []


async def test_a_plain_http_base_url_registers_nothing_and_logs_no_error(
    monkeypatch, fake_telegram, fake_redis, caplog
):
    # A dev or worktree stack (http://localhost): Telegram refuses a non-HTTPS
    # webhook, and that refusal used to log an ERROR at every boot.
    monkeypatch.setattr(main.settings, "api_public_base_url", "http://localhost:5551")
    await main._init_telegram_bot()
    assert fake_telegram.calls_for(GET_WEBHOOK_INFO) == []
    assert fake_telegram.calls_for(SET_WEBHOOK) == []
    assert fake_redis.get(CLAIM) is None
    assert _errors(caplog) == []


def test_the_webhook_subscribes_to_what_the_chat_flows_read():
    # The notification link and the channel/group connect read `message`
    # (private /start, a forwarded channel post, a group's /start and migration)
    # and `my_chat_member` (the bot made admin, removed, its rights changed).
    assert set(tg.WEBHOOK_ALLOWED_UPDATES) == {"message", "my_chat_member"}


