"""Unit tests for the Telegram Bot API client (`app/services/telegram.py`).

Everything faked at the httpx boundary via the `fake_telegram` fixture (respx),
so the real client code — URL building, 4000-char truncation, the
SendOk/SendRateLimited/SendBlocked/SendError status mapping, and the inbound
`parse_update` parser — runs unmodified while nothing leaves the process.

The security stake here (spec invariants 7, 9, 10): a `<` that escapes escaping
silently kills a Telegram notification with a 400 and a blocked user must never
be retried five times. These tests pin those seams.
"""
from __future__ import annotations

import httpx
import pytest

from app.services import telegram as tg
from tests.support.fakes.telegram import (  # noqa: F401 - registers the fixture
    GET_ME,
    SEND_MESSAGE,
    SET_WEBHOOK,
    fake_telegram,
)


# --------------------------------------------------------------------------- #
# _api_url + html_escape
# --------------------------------------------------------------------------- #
def test_api_url_raises_without_token(monkeypatch):
    """No bot token ⇒ every Bot API call must fail loudly, not build a bad URL."""
    monkeypatch.setattr(tg.settings, "postory_telegram_bot_token", None)
    with pytest.raises(RuntimeError, match="POSTORY_TELEGRAM_BOT_TOKEN is not configured"):
        tg._api_url("sendMessage")


def test_api_url_builds_method_url(monkeypatch):
    """URL shape is the Bot API contract; a typo here breaks every call at once."""
    monkeypatch.setattr(tg.settings, "postory_telegram_bot_token", "123:ABC")
    assert tg._api_url("sendMessage") == "https://api.telegram.org/bot123:ABC/sendMessage"


@pytest.mark.parametrize(
    "raw,expected",
    [
        (None, ""),                       # Must not crash on None
        ("", ""),
        (
            '<b>a</b> & "q" \'x\'',        # <, >, & escaped; quotes are NOT (quote=False)
            '&lt;b&gt;a&lt;/b&gt; &amp; "q" \'x\'',
        ),
    ],
)
def test_html_escape(raw, expected):
    assert tg.html_escape(raw) == expected


# --------------------------------------------------------------------------- #
# send_message_sync — truncation + payload shape
# --------------------------------------------------------------------------- #
def test_send_sync_truncates_over_limit(fake_telegram):
    """>4000 chars ⇒ exactly 4000 code points ending in the ellipsis (Telegram caps at 4096)."""
    tg.send_message_sync(555, "x" * 5000)
    sent = fake_telegram.messages[-1].payload["text"]
    assert len(sent) == 4000
    assert sent.endswith("…")


def test_send_sync_does_not_truncate_at_boundary(fake_telegram):
    """Exactly 4000 chars is NOT truncated — the guard is `len > MAX_MESSAGE_LEN`."""
    text = "a" * 4000
    tg.send_message_sync(555, text)
    assert fake_telegram.messages[-1].payload["text"] == text


def test_send_sync_payload_shape(fake_telegram):
    """The fixed fields the Bot API needs: HTML mode, previews off, chat routed."""
    tg.send_message_sync(555, "hi")
    payload = fake_telegram.messages[-1].payload
    assert payload["parse_mode"] == "HTML"
    assert payload["link_preview_options"] == {"is_disabled": True}
    assert payload["disable_notification"] is False
    assert payload["chat_id"] == 555


# --------------------------------------------------------------------------- #
# send_message_sync — status mapping
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "status,body,expected",
    [
        (200, {"ok": True}, tg.SendOk()),
        (
            200,
            {"ok": False, "description": "Bad Request: message is empty"},
            tg.SendError(status_code=200, description="Bad Request: message is empty"),
        ),
        (
            429,
            {"ok": False, "description": "x", "parameters": {"retry_after": 17}},
            tg.SendRateLimited(retry_after=17),
        ),
        (429, {"ok": False, "description": "x"}, tg.SendRateLimited(retry_after=30)),
        (
            429,
            {"ok": False, "description": "x", "parameters": None},                   # `(... or {})`
            tg.SendRateLimited(retry_after=30),
        ),
        (
            403,
            {"ok": False, "description": "Forbidden: bot was blocked by the user"},
            tg.SendBlocked(description="Forbidden: bot was blocked by the user"),
        ),
        (
            400,
            {"ok": False, "description": "Bad Request: chat not found"},             # A 400 like any other: its words are never read
            tg.SendError(status_code=400, description="Bad Request: chat not found"),
        ),
        (
            403,
            {"ok": False, "description": "Forbidden: user is deactivated"},
            tg.SendBlocked(description="Forbidden: user is deactivated"),
        ),
        (
            400,
            {"ok": False, "description": "Bad Request: user blocked something"},     # a 400 saying "blocked" is no unlink
            tg.SendError(status_code=400, description="Bad Request: user blocked something"),
        ),
        (
            500,
            {"ok": False, "description": "Internal Server Error"},                   # Retryable, not blocked
            tg.SendError(status_code=500, description="Internal Server Error"),
        ),
    ],
)
def test_send_sync_status_mapping(fake_telegram, status, body, expected):
    fake_telegram.queue_response(status_code=status, body=body)
    assert tg.send_message_sync(1, "hi") == expected


def test_send_sync_error_description_capped_at_500(fake_telegram):
    """`last_error` handling downstream expects ≤500 chars; a huge Telegram body must fit."""
    fake_telegram.fail(status_code=400, description="z" * 900)
    result = tg.send_message_sync(1, "hi")
    assert isinstance(result, tg.SendError)
    assert result.description == "z" * 500


def test_send_sync_network_error_never_propagates(fake_telegram):
    """A transport error becomes SendError(status_code=0) — the task must not crash."""
    fake_telegram.network_error(httpx.ConnectError("boom"))
    assert tg.send_message_sync(1, "hi") == tg.SendError(status_code=0, description="boom")


def test_send_sync_non_json_body_is_error(monkeypatch):
    """Pin the intended behaviour for a 200 that isn't JSON: SendError, not a crash."""
    monkeypatch.setattr(tg.settings, "postory_telegram_bot_token", "123:ABC")

    def _fake_post(self, url, **kwargs):
        return httpx.Response(
            200, headers={"content-type": "text/html"}, content=b"<html>nope</html>"
        )

    monkeypatch.setattr(httpx.Client, "post", _fake_post)
    assert tg.send_message_sync(1, "hi") == tg.SendError(
        status_code=200, description="<html>nope</html>"
    )


# --------------------------------------------------------------------------- #
# send_message_async — parity + a known asymmetry
# --------------------------------------------------------------------------- #
async def test_send_async_ok(fake_telegram):
    assert await tg.send_message_async(1, "hi") == tg.SendOk()


async def test_send_async_rate_limited(fake_telegram):
    fake_telegram.rate_limit(retry_after=9)
    assert await tg.send_message_async(1, "hi") == tg.SendRateLimited(retry_after=9)


async def test_send_async_blocked(fake_telegram):
    fake_telegram.block()
    assert await tg.send_message_async(1, "hi") == tg.SendBlocked(
        description="Forbidden: bot was blocked by the user"
    )


async def test_send_async_chat_not_found_is_an_error_not_a_block(fake_telegram):
    """Parity with the sync path: chat-not-found is a 400 like any other."""
    fake_telegram.queue_response(
        status_code=400, body={"ok": False, "description": "Bad Request: chat not found"}
    )
    result = await tg.send_message_async(1, "hi")
    assert result == tg.SendError(status_code=400, description="Bad Request: chat not found")


async def test_send_async_timeout_never_propagates(fake_telegram):
    fake_telegram.network_error(httpx.ReadTimeout("slow"))
    assert await tg.send_message_async(1, "hi") == tg.SendError(
        status_code=0, description="slow"
    )


# --------------------------------------------------------------------------- #
# get_me
# --------------------------------------------------------------------------- #
async def test_get_me_returns_result(fake_telegram):
    fake_telegram.queue_response(
        status_code=200,
        body={"ok": True, "result": {"username": "PostoryBot"}},
        method=GET_ME,
    )
    assert await tg.get_me() == {"username": "PostoryBot"}


@pytest.mark.parametrize(
    "script",
    [
        lambda f: f.queue_response(status_code=200, body={"ok": False}, method=GET_ME),
        lambda f: f.fail(status_code=401, description="Unauthorized", method=GET_ME),
        lambda f: f.network_error(method=GET_ME),
    ],
)
async def test_get_me_failure_modes_return_none(fake_telegram, script):
    """ok:false, an HTTP error, and a transport error all return None and never raise."""
    script(fake_telegram)
    assert await tg.get_me() is None


# --------------------------------------------------------------------------- #
# Read-timeout retry on the repeat-safe calls
#
# CONNECT_RETRIES cannot cover a read timeout — the request bytes are already
# out — so getMe/setWebhook retry at the call level. sendMessage must NOT:
# a read timeout there can mean the message was delivered and only the "ok"
# was lost, so a retry would double-send. These pin both halves.
# --------------------------------------------------------------------------- #
@pytest.fixture()
def _no_retry_backoff(monkeypatch):
    """Keep the retry tests instant — the sleep is not what they assert."""
    monkeypatch.setattr(tg, "RETRY_BACKOFF_SECONDS", 0)


async def test_get_me_retries_a_read_timeout(fake_telegram, _no_retry_backoff):
    """One flake at a worker boot must not cost that worker its username cache."""
    fake_telegram.network_error(httpx.ReadTimeout("slow"), method=GET_ME)
    me = await tg.get_me()
    assert me is not None and me["username"]
    assert len(fake_telegram.calls_for(GET_ME)) == 2


async def test_get_me_gives_up_after_the_budget(fake_telegram, _no_retry_backoff):
    """A genuinely unreachable Telegram still fails soft — and still reports."""
    fake_telegram.network_error(httpx.ReadTimeout("slow"), method=GET_ME, sticky=True)
    assert await tg.get_me() is None
    assert len(fake_telegram.calls_for(GET_ME)) == tg.READ_RETRIES + 1


async def test_get_me_retries_zero_is_single_shot(fake_telegram, _no_retry_backoff):
    """POST /telegram/link passes retries=0 — a waiting user gets its 503 fast."""
    fake_telegram.network_error(httpx.ReadTimeout("slow"), method=GET_ME)
    assert await tg.get_me(retries=0) is None
    assert len(fake_telegram.calls_for(GET_ME)) == 1


async def test_send_message_is_never_retried_on_timeout(fake_telegram):
    """The double-send guard: a timed-out sendMessage is attempted exactly once."""
    fake_telegram.network_error(httpx.ReadTimeout("slow"))
    await tg.send_message_async(1, "hi")
    assert len(fake_telegram.calls_for(SEND_MESSAGE)) == 1


# --------------------------------------------------------------------------- #
# set_webhook
# --------------------------------------------------------------------------- #
async def test_set_webhook_happy_path(fake_telegram):
    ok = await tg.set_webhook("https://api.postory.io/hook", secret_token="s3cr3t")
    assert ok is True
    payload = fake_telegram.payloads(SET_WEBHOOK)[-1]
    assert payload["allowed_updates"] == ["message", "my_chat_member"]
    assert payload["secret_token"] == "s3cr3t"
    assert payload["drop_pending_updates"] is False
    assert payload["max_connections"] == 40


@pytest.mark.parametrize(
    "script",
    [
        lambda f: f.fail(status_code=400, description="Bad webhook", method=SET_WEBHOOK),
        lambda f: f.network_error(method=SET_WEBHOOK),
    ],
)
async def test_set_webhook_failure_returns_false(fake_telegram, script):
    script(fake_telegram)
    assert await tg.set_webhook("https://x", secret_token="s") is False


async def test_set_webhook_retries_a_read_timeout(fake_telegram, _no_retry_backoff):
    """The Redis claim is spent before the call, so this one has to land."""
    fake_telegram.network_error(httpx.ReadTimeout("slow"), method=SET_WEBHOOK)
    assert await tg.set_webhook("https://x", secret_token="s") is True
    assert len(fake_telegram.calls_for(SET_WEBHOOK)) == 2


# --------------------------------------------------------------------------- #
# parse_update — my_chat_member
# --------------------------------------------------------------------------- #
def test_parse_my_chat_member():
    update = {
        "my_chat_member": {
            "chat": {"id": -100},
            "new_chat_member": {"status": "kicked"},
        }
    }
    assert tg.parse_update(update) == tg.MyChatMemberUpdate(chat_id=-100, new_status="kicked")


@pytest.mark.parametrize(
    "update",
    [
        {"my_chat_member": {"new_chat_member": {"status": "kicked"}}},          # chat.id missing
        {"my_chat_member": {"chat": {"id": -100}, "new_chat_member": {"status": ""}}},  # empty status
        {"my_chat_member": {"chat": {"id": "123"}, "new_chat_member": {"status": "kicked"}}},  # str id
    ],
)
def test_parse_my_chat_member_rejected(update):
    assert tg.parse_update(update) is None


# --------------------------------------------------------------------------- #
# parse_update — /start
# --------------------------------------------------------------------------- #
def _cmd(text: str, length: int | None = None) -> dict:
    """A message as Telegram sends a command: text plus its bot_command entity."""
    return {
        "text": text,
        "entities": [{"type": "bot_command", "offset": 0, "length": length or len(text.split()[0])}],
    }


def test_parse_start_with_token():
    update = {
        "message": {
            **_cmd("/start abc123"),
            "chat": {"id": 5},
            "from": {"id": 5, "first_name": "V", "username": "v"},
        }
    }
    assert tg.parse_update(update) == tg.StartUpdate(
        chat_id=5, from_user=tg.TgUser(id=5, first_name="V", username="v"), token="abc123"
    )


@pytest.mark.parametrize("text", ["/start", "/start  ", "/start@PostoryBot"])
def test_parse_start_without_token(text):
    """Bare /start (padded, or addressed to the bot) ⇒ token None."""
    update = {"message": {**_cmd(text), "chat": {"id": 5}, "from": {"id": 5}}}
    result = tg.parse_update(update)
    assert isinstance(result, tg.StartUpdate)
    assert result.token is None


def test_parse_start_token_preserves_internal_spaces():
    """A token is trimmed at the edges but never mangled inside."""
    update = {"message": {**_cmd("/start  tok  extra"), "chat": {"id": 5}, "from": {"id": 5}}}
    assert tg.parse_update(update).token == "tok  extra"


@pytest.mark.parametrize(
    "message",
    [_cmd("/stop"), _cmd("/help"), _cmd("/startx"), {"text": "hello"}, {"text": "/start tok"}, {"text": ""}],
)
def test_parse_ignores_non_start_text(message):
    """/stop is deliberately unhandled here — the route handles it inline. Text
    that only looks like a command (no bot_command entity) is no command."""
    update = {"message": {**message, "chat": {"id": 5}, "from": {"id": 5}}}
    assert tg.parse_update(update) is None


def test_parse_start_from_edited_message():
    update = {
        "edited_message": {
            **_cmd("/start tok"),
            "chat": {"id": 7},
            "from": {"id": 7, "first_name": "V", "username": "v"},
        }
    }
    result = tg.parse_update(update)
    assert isinstance(result, tg.StartUpdate)
    assert result.token == "tok"


@pytest.mark.parametrize(
    "update",
    [
        {"message": {**_cmd("/start x"), "chat": {"id": 5}}},                    # from missing
        {"message": {**_cmd("/start x"), "chat": {"id": 5}, "from": {"id": "5"}}},  # from.id str
        {"message": {**_cmd("/start x"), "chat": {"id": "5"}, "from": {"id": 5}}},  # chat.id str
    ],
)
def test_parse_start_rejected(update):
    assert tg.parse_update(update) is None


@pytest.mark.parametrize(
    "update",
    [{}, {"channel_post": {"text": "hi"}}, {"callback_query": {"id": "1"}}],
)
def test_parse_ignores_unknown_shapes(update):
    assert tg.parse_update(update) is None


# --------------------------------------------------------------------------- #
# send task — a 4xx refusal is terminal, never an unlink
# --------------------------------------------------------------------------- #
