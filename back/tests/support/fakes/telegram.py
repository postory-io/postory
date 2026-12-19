"""respx-backed fake for the Telegram Bot API.

`app/services/telegram.py` is a hand-rolled httpx client: it POSTs/GETs to
``https://api.telegram.org/bot<token>/<method>`` and maps the response onto
``SendOk | SendRateLimited | SendBlocked | SendError``. This fake intercepts that
boundary so the real client code — URL building, truncation, status mapping, the
update parser's callers — runs unmodified while nothing leaves the process.

Three things it guarantees:

* **No test can reach api.telegram.org.** Besides the named routes it registers a
  catch-all on the whole host, so a Bot API method nobody anticipated (``sendPhoto``,
  ``deleteWebhook``, …) is still intercepted and recorded rather than dialled.
* **A bot token exists.** `tests/conftest.py` deliberately unsets
  ``POSTORY_TELEGRAM_BOT_TOKEN``, which makes ``_api_url()`` raise before any request is
  built. The fixture patches the settings singleton so the send paths are reachable.
* **Every call is recorded** as ``(method, payload)``, so a test asserts on *what was
  sent to which chat* instead of on mock call objects.

Usage::

    def test_notification_reaches_the_chat(fake_telegram, ...):
        send_telegram_notification(str(notification.id))
        call = fake_telegram.assert_sent_to(chat_id, contains="published")
        assert call.payload["parse_mode"] == "HTML"

    def test_rate_limit_is_retried(fake_telegram, ...):
        fake_telegram.rate_limit(retry_after=7)      # next sendMessage only
        assert send_message_sync(123, "hi") == SendRateLimited(retry_after=7)

Failure modes are scripted per Bot API method: `queue_*`/`rate_limit`/`block`/`fail`/
`network_error` affect the next call by default, or every call with ``sticky=True``.
"""

from __future__ import annotations

import json
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterator, Optional

import httpx
import pytest
import respx

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

TELEGRAM_API_HOST = "api.telegram.org"
#: Structurally valid, obviously fake. Patched onto the settings singleton by the fixture.
BOT_TOKEN = "424242424:AAH-postory-test-bot-token-not-real"
BOT_ID = 424242424
BOT_USERNAME = "postory_test_bot"

#: Fixed `date` on synthesised message results — a fake must not depend on the clock.
_MESSAGE_DATE = int(datetime(2026, 7, 15, 10, 30, tzinfo=timezone.utc).timestamp())

SEND_MESSAGE = "sendMessage"
GET_ME = "getMe"
SET_WEBHOOK = "setWebhook"
#: Methods that get a purpose-built success body; anything else falls back to `ok: true`.
KNOWN_METHODS: tuple[str, ...] = (GET_ME, SET_WEBHOOK, SEND_MESSAGE)


# ---------------------------------------------------------------------------
# Recorded calls
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TelegramCall:
    """One outbound Bot API request: the method name and the JSON payload we sent."""

    method: str
    payload: dict[str, Any]
    url: str

    @property
    def chat_id(self) -> Optional[Any]:
        return self.payload.get("chat_id")

    @property
    def text(self) -> str:
        return str(self.payload.get("text", ""))

    def is_for_chat(self, chat_id: Any) -> bool:
        """Telegram accepts chat ids as int or str; compare on the string form."""
        return self.chat_id is not None and str(self.chat_id) == str(chat_id)


@dataclass
class _Scripted:
    """A response to hand back instead of the default success."""

    status_code: int = 200
    body: dict[str, Any] = field(default_factory=dict)
    error: Optional[Exception] = None


# ---------------------------------------------------------------------------
# The fake
# ---------------------------------------------------------------------------


class FakeTelegram:
    """Intercepts api.telegram.org on a respx router and records every call."""

    def __init__(self, router: respx.Router) -> None:
        self._router = router
        self.calls: list[TelegramCall] = []
        self._queued: dict[str, deque[_Scripted]] = defaultdict(deque)
        self._sticky: dict[str, _Scripted] = {}
        self._message_id = 1000
        self._register(router)

    # -- wiring ------------------------------------------------------------
    def _register(self, router: respx.Router) -> None:
        for method in KNOWN_METHODS:
            router.route(
                host=TELEGRAM_API_HOST,
                path__regex=rf"^/bot[^/]+/{method}$",
                name=f"telegram_{method}",
            ).mock(side_effect=self._handle)
        # Registration order is match order in respx: this catch-all only sees methods
        # the named routes did not claim, and exists so nothing can escape to the network.
        router.route(host=TELEGRAM_API_HOST, name="telegram_catch_all").mock(
            side_effect=self._handle
        )

    def _handle(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        payload = _read_payload(request)
        self.calls.append(
            TelegramCall(method=method, payload=payload, url=str(request.url))
        )

        scripted = self._next_scripted(method)
        if scripted is None:
            return httpx.Response(
                200, json=self._success_body(method, payload), request=request
            )
        if scripted.error is not None:
            raise scripted.error
        return httpx.Response(
            scripted.status_code, json=scripted.body, request=request
        )

    def _next_scripted(self, method: str) -> Optional[_Scripted]:
        queue = self._queued.get(method)
        if queue:
            return queue.popleft()
        return self._sticky.get(method)

    def _success_body(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        if method == GET_ME:
            return {
                "ok": True,
                "result": {
                    "id": BOT_ID,
                    "is_bot": True,
                    "first_name": "Postory",
                    "username": BOT_USERNAME,
                    "can_join_groups": False,
                    "can_read_all_group_messages": False,
                    "supports_inline_queries": False,
                },
            }
        if method == SET_WEBHOOK:
            return {"ok": True, "result": True, "description": "Webhook was set"}
        if method == SEND_MESSAGE:
            self._message_id += 1
            return {
                "ok": True,
                "result": {
                    "message_id": self._message_id,
                    "date": _MESSAGE_DATE,
                    "chat": {"id": payload.get("chat_id"), "type": "private"},
                    "from": {"id": BOT_ID, "is_bot": True, "username": BOT_USERNAME},
                    "text": payload.get("text", ""),
                },
            }
        return {"ok": True, "result": True}

    # -- scripting failures ------------------------------------------------
    def queue_response(
        self,
        *,
        status_code: int,
        body: dict[str, Any],
        method: str = SEND_MESSAGE,
        sticky: bool = False,
    ) -> None:
        """Answer the next call to `method` (or every call, when ``sticky``) with this."""
        scripted = _Scripted(status_code=status_code, body=body)
        if sticky:
            self._sticky[method] = scripted
        else:
            self._queued[method].append(scripted)

    def rate_limit(
        self, retry_after: int = 7, *, method: str = SEND_MESSAGE, sticky: bool = False
    ) -> None:
        """429 with `parameters.retry_after` → the client maps to `SendRateLimited`."""
        self.queue_response(
            status_code=429,
            body={
                "ok": False,
                "error_code": 429,
                "description": f"Too Many Requests: retry after {retry_after}",
                "parameters": {"retry_after": retry_after},
            },
            method=method,
            sticky=sticky,
        )

    def block(
        self,
        description: str = "Forbidden: bot was blocked by the user",
        *,
        method: str = SEND_MESSAGE,
        sticky: bool = False,
    ) -> None:
        """403 → `SendBlocked`, whatever its description."""
        self.queue_response(
            status_code=403,
            body={"ok": False, "error_code": 403, "description": description},
            method=method,
            sticky=sticky,
        )

    def fail(
        self,
        status_code: int = 500,
        description: str = "Internal Server Error",
        *,
        method: str = SEND_MESSAGE,
        sticky: bool = False,
    ) -> None:
        """Any other non-2xx → `SendError(status_code, description)`."""
        self.queue_response(
            status_code=status_code,
            body={"ok": False, "error_code": status_code, "description": description},
            method=method,
            sticky=sticky,
        )

    def network_error(
        self,
        exc: Optional[Exception] = None,
        *,
        method: str = SEND_MESSAGE,
        sticky: bool = False,
    ) -> None:
        """Raise a transport error instead of responding → `SendError(status_code=0)`."""
        error = exc or httpx.ConnectError("fake telegram: connection refused")
        scripted = _Scripted(error=error)
        if sticky:
            self._sticky[method] = scripted
        else:
            self._queued[method].append(scripted)

    def reset_responses(self) -> None:
        """Drop all scripted failures; every method goes back to succeeding."""
        self._queued.clear()
        self._sticky.clear()

    def clear(self) -> None:
        """Forget recorded calls (scripted responses are left alone)."""
        self.calls.clear()

    # -- queries -----------------------------------------------------------
    @property
    def methods(self) -> list[str]:
        return [call.method for call in self.calls]

    def payloads(self, method: Optional[str] = None) -> list[dict[str, Any]]:
        return [c.payload for c in self.calls if method is None or c.method == method]

    def calls_for(self, method: str) -> list[TelegramCall]:
        return [c for c in self.calls if c.method == method]

    @property
    def messages(self) -> list[TelegramCall]:
        return self.calls_for(SEND_MESSAGE)

    def messages_to(self, chat_id: Any) -> list[TelegramCall]:
        return [c for c in self.messages if c.is_for_chat(chat_id)]

    def texts_to(self, chat_id: Any) -> list[str]:
        return [c.text for c in self.messages_to(chat_id)]

    def sent_to(self, chat_id: Any) -> bool:
        return bool(self.messages_to(chat_id))

    @property
    def last_message(self) -> Optional[TelegramCall]:
        messages = self.messages
        return messages[-1] if messages else None

    # -- assertions --------------------------------------------------------
    def assert_sent_to(
        self, chat_id: Any, *, contains: Optional[str] = None
    ) -> TelegramCall:
        """Assert one sendMessage reached `chat_id`; return the most recent match."""
        matches = self.messages_to(chat_id)
        assert matches, (
            f"No Telegram message was sent to chat {chat_id!r}. Sent: {self._summary()}"
        )
        if contains is not None:
            hit = [c for c in matches if contains in c.text]
            assert hit, (
                f"No message to chat {chat_id!r} contains {contains!r}. "
                f"Texts: {[c.text for c in matches]!r}"
            )
            return hit[-1]
        return matches[-1]

    def assert_not_sent_to(self, chat_id: Any) -> None:
        matches = self.messages_to(chat_id)
        assert not matches, (
            f"Expected no Telegram message to chat {chat_id!r}, "
            f"got {[c.text for c in matches]!r}"
        )

    def assert_nothing_sent(self) -> None:
        assert not self.messages, (
            f"Expected no Telegram messages, got {self._summary()}"
        )

    def _summary(self) -> list[tuple[Any, str]]:
        return [(c.chat_id, c.text[:80]) for c in self.messages]


def _read_payload(request: httpx.Request) -> dict[str, Any]:
    """The JSON body we POSTed, or the query params for GETs like getMe."""
    body = request.content
    if body:
        try:
            decoded = json.loads(body)
        except (ValueError, UnicodeDecodeError):
            return {"_raw": body.decode("utf-8", "replace")}
        return decoded if isinstance(decoded, dict) else {"_body": decoded}
    return dict(request.url.params)


# ---------------------------------------------------------------------------
# Fixture
# ---------------------------------------------------------------------------


@pytest.fixture()
def fake_telegram(
    mock_http: respx.Router, monkeypatch: pytest.MonkeyPatch
) -> Iterator[FakeTelegram]:
    """Intercept the Telegram Bot API and record every (method, payload).

    Depends on `mock_http` (the respx router with ``assert_all_mocked=True``), so any
    Telegram call this fake does *not* cover would already be a loud failure rather
    than a real request — and this fake covers the whole host anyway.
    """
    from app.services import telegram as telegram_service

    monkeypatch.setattr(
        telegram_service.settings, "postory_telegram_bot_token", BOT_TOKEN
    )
    yield FakeTelegram(mock_http)
