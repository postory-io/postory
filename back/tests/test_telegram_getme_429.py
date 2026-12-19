"""Telegram getMe at worker boot: shared username cache, 429 handling, no token in logs.

Prod 2026-10-30T01:11Z: a deploy's four uvicorn workers each called
getMe at boot, Telegram's flood control answered 429 to all four, each logged an
ERROR whose ``HTTPStatusError`` text carried the full Bot API URL — the bot token —
into the container log and product analytics, and each worker ran its whole life without
the bot username. These pin the three fixes:

* the username is shared across workers through Redis, so getMe runs on a miss only;
* a 429 on the repeat-safe calls waits Telegram's ``retry_after`` within the retry
  budget, and a request-path call (``retries=0``) never waits;
* no log line from the client carries the token.
"""
from __future__ import annotations

import logging

import httpx
import pytest

from app.services import telegram as tg
from app.services import telegram_link
from tests.support.fakes.redis import fake_redis  # noqa: F401 - registers the fixture
from tests.support.fakes.telegram import (  # noqa: F401 - registers the fixture
    BOT_TOKEN,
    BOT_USERNAME,
    GET_ME,
    SET_WEBHOOK,
    fake_telegram,
)

CACHE_KEY = f"telegram:bot_username:{BOT_TOKEN.split(':', 1)[0]}"


@pytest.fixture(autouse=True)
def _no_process_cache(monkeypatch):
    """Each test starts as a freshly booted worker: no username in this process."""
    monkeypatch.setattr(telegram_link, "_BOT_USERNAME", None)


@pytest.fixture()
def sleeps(monkeypatch):
    """Record the waits instead of taking them."""
    taken: list[float] = []

    async def _sleep(seconds):
        taken.append(seconds)

    monkeypatch.setattr(tg.asyncio, "sleep", _sleep)
    return taken


# --------------------------------------------------------------------------- #
# Shared username cache
# --------------------------------------------------------------------------- #
async def test_shared_cache_hit_skips_get_me(fake_telegram, fake_redis):
    fake_redis.set(CACHE_KEY, "shared_bot")
    assert await telegram_link.resolve_bot_username() == "shared_bot"
    assert fake_telegram.calls_for(GET_ME) == []
    assert telegram_link.get_bot_username() == "shared_bot"


async def test_miss_calls_get_me_and_writes_the_cache(fake_telegram, fake_redis):
    assert await telegram_link.resolve_bot_username() == BOT_USERNAME
    assert len(fake_telegram.calls_for(GET_ME)) == 1
    assert fake_redis.get(CACHE_KEY) == BOT_USERNAME
    ttl = fake_redis.ttl(CACHE_KEY)
    assert 0 < ttl <= telegram_link.BOT_USERNAME_CACHE_SECONDS


async def test_process_cache_hit_needs_neither(fake_telegram, fake_redis, monkeypatch):
    monkeypatch.setattr(telegram_link, "_BOT_USERNAME", "local_bot")
    assert await telegram_link.resolve_bot_username() == "local_bot"
    assert fake_telegram.calls_for(GET_ME) == []


async def test_redis_down_falls_back_to_get_me(fake_telegram, monkeypatch):
    """Fail soft: a Redis outage never costs a worker its username."""
    import app.services.task_redis as task_redis

    def _boom():
        raise ConnectionError("redis down")

    monkeypatch.setattr(task_redis, "get_redis", _boom)
    assert await telegram_link.resolve_bot_username() == BOT_USERNAME
    assert len(fake_telegram.calls_for(GET_ME)) == 1


async def test_get_me_failure_writes_nothing(fake_telegram, fake_redis):
    fake_telegram.fail(status_code=401, description="Unauthorized", method=GET_ME)
    assert await telegram_link.resolve_bot_username(retries=0) is None
    assert fake_redis.get(CACHE_KEY) is None
    assert telegram_link.get_bot_username() is None


# --------------------------------------------------------------------------- #
# 429 retry_after
# --------------------------------------------------------------------------- #
async def test_429_is_retried_after_retry_after_on_the_startup_path(
    fake_telegram, sleeps, caplog
):
    fake_telegram.rate_limit(retry_after=3, method=GET_ME)
    with caplog.at_level(logging.WARNING, logger="app.services.telegram"):
        me = await tg.get_me()
    assert me is not None and me["username"] == BOT_USERNAME
    assert len(fake_telegram.calls_for(GET_ME)) == 2
    assert sleeps == [3]
    # Recovered: WARNING only (outside product analytics' WARNING_WHITELIST), no ERROR.
    levels = {r.levelno for r in caplog.records if r.name == "app.services.telegram"}
    assert levels == {logging.WARNING}


async def test_429_is_not_retried_on_the_request_path(fake_telegram, sleeps):
    fake_telegram.rate_limit(retry_after=3, method=GET_ME)
    assert await tg.get_me(retries=0) is None
    assert len(fake_telegram.calls_for(GET_ME)) == 1
    assert sleeps == []


async def test_link_path_429_answers_without_waiting(fake_telegram, fake_redis, sleeps):
    """POST /telegram/link's lookup: one getMe, no wait, None → its 503."""
    fake_telegram.rate_limit(retry_after=3, method=GET_ME)
    assert await telegram_link.resolve_bot_username(retries=0) is None
    assert len(fake_telegram.calls_for(GET_ME)) == 1
    assert sleeps == []


async def test_429_beyond_the_cap_is_not_waited_for(fake_telegram, sleeps):
    fake_telegram.rate_limit(
        retry_after=tg.RATE_LIMIT_MAX_WAIT_SECONDS + 1, method=GET_ME
    )
    assert await tg.get_me() is None
    assert len(fake_telegram.calls_for(GET_ME)) == 1
    assert sleeps == []


async def test_429_exhausting_the_budget_logs_error(fake_telegram, sleeps, caplog):
    fake_telegram.rate_limit(retry_after=1, method=GET_ME, sticky=True)
    with caplog.at_level(logging.WARNING, logger="app.services.telegram"):
        assert await tg.get_me() is None
    assert len(fake_telegram.calls_for(GET_ME)) == tg.READ_RETRIES + 1
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1
    assert "status=429" in errors[0].getMessage()


async def test_set_webhook_429_is_retried(fake_telegram, sleeps):
    fake_telegram.rate_limit(retry_after=2, method=SET_WEBHOOK)
    assert await tg.set_webhook("https://x", secret_token="s") is True
    assert len(fake_telegram.calls_for(SET_WEBHOOK)) == 2
    assert sleeps == [2]


# --------------------------------------------------------------------------- #
# No token in any log line
# --------------------------------------------------------------------------- #
def _assert_no_token(caplog):
    """Our records only: httpx's own INFO request line names the URL, and is
    held at WARNING in production (app/main.py, app/celery_app.py)."""
    ours = [r for r in caplog.records if r.name.startswith("app.")]
    assert ours, "a failed call must still be reported"
    text = "".join(r.getMessage() for r in ours)
    assert BOT_TOKEN not in text
    assert all(r.exc_info is None for r in ours)


@pytest.mark.parametrize(
    "script",
    [
        lambda f: f.rate_limit(retry_after=1, method=GET_ME, sticky=True),
        lambda f: f.fail(status_code=401, description="Unauthorized", method=GET_ME),
        # A transport error whose text names the URL, as HTTPStatusError's does.
        lambda f: f.network_error(
            httpx.ConnectError(f"failed https://api.telegram.org/bot{BOT_TOKEN}/getMe"),
            method=GET_ME,
            sticky=True,
        ),
        lambda f: f.network_error(httpx.ReadTimeout("slow"), method=GET_ME, sticky=True),
    ],
)
async def test_get_me_failures_log_no_token(fake_telegram, sleeps, caplog, script):
    script(fake_telegram)
    with caplog.at_level(logging.DEBUG):
        assert await tg.get_me() is None
    _assert_no_token(caplog)


@pytest.mark.parametrize(
    "script",
    [
        lambda f: f.rate_limit(retry_after=1, method=SET_WEBHOOK, sticky=True),
        lambda f: f.fail(status_code=400, description="Bad webhook", method=SET_WEBHOOK),
        lambda f: f.network_error(
            httpx.ConnectError(f"failed https://api.telegram.org/bot{BOT_TOKEN}/setWebhook"),
            method=SET_WEBHOOK,
            sticky=True,
        ),
    ],
)
async def test_set_webhook_failures_log_no_token(fake_telegram, sleeps, caplog, script):
    script(fake_telegram)
    with caplog.at_level(logging.DEBUG):
        assert await tg.set_webhook("https://x", secret_token="s") is False
    _assert_no_token(caplog)


async def test_send_error_description_carries_no_token(fake_telegram):
    """SendError.description is logged by the Celery task and stored as last_error."""
    fake_telegram.network_error(
        httpx.ConnectError(f"failed https://api.telegram.org/bot{BOT_TOKEN}/sendMessage")
    )
    result = await tg.send_message_async(1, "hi")
    assert isinstance(result, tg.SendError) and result.status_code == 0
    assert BOT_TOKEN not in result.description
