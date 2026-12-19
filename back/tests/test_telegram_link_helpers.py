"""Unit tests for the process-global bot-username cache and the deep-link / QR
builders in `app/services/telegram_link.py`. No DB.

`_BOT_USERNAME` is a module-level cache populated at FastAPI startup. The
security-relevant contract (invariant on `build_deep_link`): it
**raises rather than guessing** a fallback bot name — a wrong fallback would
mint QR codes and deep links resolving to a non-existent bot, silently breaking
every connect flow.

"""
from __future__ import annotations

from datetime import timedelta

import pytest

from app.services import telegram_link


@pytest.fixture(autouse=True)
def reset_bot_username():
    """Isolate the module global: start each test unset, restore the real value after.

    Restoring proves the cache never leaks across tests, and keeps whatever the
    running process (startup / another test) had put there intact for the rest
    of the suite.
    """
    saved = telegram_link.get_bot_username()
    telegram_link.set_bot_username(None)
    try:
        yield
    finally:
        telegram_link.set_bot_username(saved)


def test_build_deep_link_raises_when_username_unset():
    """P0: an empty cache must raise, never fabricate a bot name."""
    with pytest.raises(RuntimeError):
        telegram_link.build_deep_link("tok123")


def test_build_deep_link_uses_cached_username():
    telegram_link.set_bot_username("PostoryBot")
    assert telegram_link.build_deep_link("tok123") == "https://t.me/PostoryBot?start=tok123"


def test_bot_username_round_trips():
    telegram_link.set_bot_username("SomeBot")
    assert telegram_link.get_bot_username() == "SomeBot"


def test_build_qr_data_url_is_png_data_url():
    """The QR is an inline PNG data URL; decode it and confirm the PNG magic bytes."""
    import base64

    data_url = telegram_link.build_qr_data_url("https://t.me/PostoryBot?start=tok")
    assert data_url.startswith("data:image/png;base64,")
    raw = base64.b64decode(data_url.split(",", 1)[1])
    assert raw.startswith(b"\x89PNG")


def test_token_ttl_is_15_minutes():
    """POST /telegram/link derives its advertised expires_at from this constant; a
    silent change desyncs the UI countdown from the DB row."""
    assert telegram_link.TOKEN_TTL == timedelta(minutes=15)
