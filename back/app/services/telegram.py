"""Thin Telegram Bot API client over httpx.

Only what we need: getMe, getWebhookInfo, setWebhook, sendMessage, and a minimal parser for
inbound updates (message + my_chat_member). Pulling in a full framework like
aiogram or python-telegram-bot would fight FastAPI for the event loop and
buy us nothing — we just want to POST JSON to api.telegram.org.

Docs: https://core.telegram.org/bots/api
"""
from __future__ import annotations

import asyncio
import html as _html
import logging
from dataclasses import dataclass
from typing import Any, Literal, Optional

import httpx

from app.config import settings


logger = logging.getLogger(__name__)


API_BASE = "https://api.telegram.org"
# sendMessage caps text at 4096; reserve a little headroom for the "…" suffix.
MAX_MESSAGE_LEN = 4000

# A route to api.telegram.org can drop SYNs in bursts (connects hang for the
# full timeout while DNS resolves in milliseconds).
# httpx's transport-level `retries` retries *only* connection establishment,
# before any request bytes go out — so it is safe on POST/sendMessage and
# can't duplicate a message. Response-level errors are untouched: a 429 or a
# 5xx still comes back to _classify_send_response as before.
CONNECT_RETRIES = 2

# A read timeout is a different failure from a connect timeout, and
# CONNECT_RETRIES above cannot cover it: by the time Telegram fails to send
# response headers the request bytes are already on the wire, so the
# transport-level retry is spent. The bursts that drop SYNs stall reads too
# (getMe and setWebhook can both time out at a worker boot), and one flake costs far more than itself: the bot-username
# cache is process-local, so that worker runs its whole life
# (--limit-max-requests 500) without it, and the setWebhook Redis claim in
# app/main.py is taken before the call and held for an hour unless released.
# (A failed setWebhook does not unregister the bot: Telegram keeps the previous
# registration, so the claim only matters when the URL or config changed.)
#
# So retry at the call level — but ONLY for calls that are safe to repeat.
# getMe and getWebhookInfo are reads; setWebhook is idempotent by Telegram's
# own contract. The
# sendMessage paths are deliberately excluded: a read timeout there can mean
# the message WAS delivered and we merely missed the "ok", so a retry would
# double-send. That is the same line CONNECT_RETRIES draws, one layer up.
READ_RETRIES = 2
RETRY_BACKOFF_SECONDS = 0.5

# A 429 is Telegram's flood control, not a crash (every worker of a deploy
# calling getMe at boot can hit it). It names its own wait
# in ``parameters.retry_after``; the repeat-safe calls honour it within the
# READ_RETRIES budget. A wait longer than this cap is not worth holding a
# startup task for — the call fails soft and the next boot tries again.
RATE_LIMIT_MAX_WAIT_SECONDS = 60

# The update types the bot subscribes to: what set_webhook registers and what
# webhook_registered() expects getWebhookInfo to report back.
WEBHOOK_ALLOWED_UPDATES: tuple[str, ...] = ("message", "my_chat_member")


def _transport() -> httpx.HTTPTransport:
    return httpx.HTTPTransport(retries=CONNECT_RETRIES)


def _async_transport() -> httpx.AsyncHTTPTransport:
    return httpx.AsyncHTTPTransport(retries=CONNECT_RETRIES)


def _api_url(method: str) -> str:
    token = settings.postory_telegram_bot_token
    if not token:
        raise RuntimeError("POSTORY_TELEGRAM_BOT_TOKEN is not configured")
    return f"{API_BASE}/bot{token}/{method}"


# Every Bot API URL carries the bot token, and httpx puts the URL into its
# exception messages (HTTPStatusError always). So nothing in this module logs
# a URL, an httpx exception's text unredacted, or ``exc_info`` of one: the
# traceback reaches the container log and any error tracker, and would carry
# the token there. Log the method, the status and
# Telegram's own ``description`` instead.
def _redact(text: str) -> str:
    """``text`` with the bot token cut out — a guard for third-party strings."""
    token = settings.postory_telegram_bot_token
    if token and token in text:
        text = text.replace(token, "<bot-token>")
    return text


def _describe_exc(exc: BaseException) -> str:
    return _redact(f"{type(exc).__name__}: {exc}")


def _description(r: httpx.Response) -> str:
    """Telegram's ``description`` of a refused call, else the body, redacted."""
    try:
        body = r.json()
    except Exception:
        body = None
    if isinstance(body, dict) and body.get("description"):
        return _redact(str(body["description"]))[:500]
    return _redact(r.text)[:500]


def _retry_after(r: httpx.Response) -> int | None:
    """Telegram's ``parameters.retry_after`` on a 429, else None."""
    if r.status_code != 429:
        return None
    try:
        body = r.json()
    except Exception:
        return None
    if not isinstance(body, dict):
        return None
    value = (body.get("parameters") or {}).get("retry_after")
    return value if isinstance(value, int) and value >= 0 else None


def html_escape(s: str | None) -> str:
    """Escape the 3 chars Telegram HTML parse_mode reserves."""
    if not s:
        return ""
    return _html.escape(s, quote=False)


# ---------------------------------------------------------------------------
# Send result union — lets the Celery task react to rate limits / blocks
# without having to inspect raw response shapes.
# ---------------------------------------------------------------------------


@dataclass
class SendOk:
    kind: Literal["ok"] = "ok"


@dataclass
class SendRateLimited:
    retry_after: int
    kind: Literal["rate_limited"] = "rate_limited"


@dataclass
class SendBlocked:
    """User blocked the bot, deactivated their account, or chat doesn't exist."""

    description: str
    kind: Literal["blocked"] = "blocked"


@dataclass
class SendError:
    status_code: int
    description: str
    kind: Literal["error"] = "error"


SendResult = SendOk | SendRateLimited | SendBlocked | SendError


@dataclass
class WebhookInfoUnreachable:
    """getWebhookInfo got no usable answer: a timeout or transport error after
    its retries, a 429 past the retry budget, or a 5xx — Telegram-side states
    that say nothing about our registration. ``reason`` is redacted."""

    reason: str
    kind: Literal["unreachable"] = "unreachable"


@dataclass
class WebhookInfoRejected:
    """Telegram answered getWebhookInfo with a refusal (e.g. 401 for a revoked
    token): a real defect, already logged at ERROR by get_webhook_info."""

    status_code: int
    kind: Literal["rejected"] = "rejected"


WebhookInfoResult = dict[str, Any] | WebhookInfoUnreachable | WebhookInfoRejected


# ---------------------------------------------------------------------------
# Bot API calls
# ---------------------------------------------------------------------------


async def _idempotent_request(
    method: Literal["GET", "POST"],
    url: str,
    *,
    json: dict[str, Any] | None = None,
    timeout: float,
    retries: int,
) -> httpx.Response:
    """Issue a repeat-safe Bot API request, retrying timeouts and 429s.

    A timeout is retried after a short backoff; a 429 after Telegram's own
    ``parameters.retry_after`` (up to RATE_LIMIT_MAX_WAIT_SECONDS). Both share
    the one ``retries`` budget, so ``retries=0`` — a request a user waits on —
    never waits. Re-raises the last timeout and returns the last 429 once the
    budget is spent, so each caller's existing fail-soft path keeps working.

    A retried attempt logs at WARNING, and ``app.services.telegram`` is not in
    ``AnalyticsErrorHandler.WARNING_WHITELIST`` — so a flake we recovered from
    stays in the container log instead of being reported as a crash, while a
    call that exhausts the budget still reaches product analytics via the caller's
    ``logger.error``. Only repeat-safe methods may be routed through here; see
    the READ_RETRIES comment for why sendMessage is not.
    """
    # The method name only — the full URL carries the bot token.
    name = url.rsplit("/", 1)[-1]
    for attempt in range(retries + 1):
        try:
            async with httpx.AsyncClient(
                timeout=timeout, transport=_async_transport()
            ) as client:
                r = await client.request(method, url, json=json)
        except httpx.TimeoutException:
            if attempt >= retries:
                raise
            logger.warning(
                "Telegram %s timed out (attempt %d/%d), retrying",
                name,
                attempt + 1,
                retries + 1,
            )
            await asyncio.sleep(RETRY_BACKOFF_SECONDS * (attempt + 1))
            continue
        wait = _retry_after(r)
        if (
            wait is None
            or attempt >= retries
            or wait > RATE_LIMIT_MAX_WAIT_SECONDS
        ):
            return r
        logger.warning(
            "Telegram %s rate-limited (429, retry_after=%ss, attempt %d/%d), "
            "retrying",
            name,
            wait,
            attempt + 1,
            retries + 1,
        )
        await asyncio.sleep(wait)
    raise AssertionError("unreachable: the loop above returns or raises")


async def get_me(*, retries: int = READ_RETRIES) -> dict[str, Any] | None:
    """Return the bot's own profile dict (id, username, first_name, ...).

    ``retries`` defaults to the full budget, which is what the startup path
    wants: it runs as a fire-and-forget task (app/main.py lifespan), nothing
    waits on it, and a failure there costs the worker its whole life. A
    request handler that has to answer promptly passes ``retries=0`` and keeps
    today's single-shot behaviour (no timeout retry, no 429 wait).
    """
    try:
        r = await _idempotent_request(
            "GET", _api_url("getMe"), timeout=10.0, retries=retries
        )
    except Exception as exc:
        logger.error("Telegram getMe failed: %s", _describe_exc(exc))
        return None
    try:
        data = r.json()
    except Exception:
        data = None
    if r.status_code == 200 and isinstance(data, dict) and data.get("ok"):
        return data.get("result")
    logger.error(
        "Telegram getMe rejected: status=%s description=%s",
        r.status_code,
        _description(r),
    )
    return None


async def get_webhook_info() -> WebhookInfoResult:
    """Telegram's current webhook registration (its ``WebhookInfo`` dict).

    A repeat-safe read with the full READ_RETRIES budget, used at worker boot
    to skip a setWebhook that would change nothing. Returns
    WebhookInfoUnreachable when Telegram gives no usable answer — the caller
    logs that, at WARNING — and WebhookInfoRejected on a refusal, logged here
    at ERROR like getMe's. Never logs the webhook URL (it carries the secret
    path) nor the Bot API URL (it carries the token).
    """
    try:
        r = await _idempotent_request(
            "GET", _api_url("getWebhookInfo"), timeout=10.0, retries=READ_RETRIES
        )
    except httpx.TransportError as exc:
        return WebhookInfoUnreachable(reason=_describe_exc(exc))
    except Exception as exc:
        logger.error("Telegram getWebhookInfo failed: %s", _describe_exc(exc))
        return WebhookInfoRejected(status_code=0)
    if r.status_code == 429 or r.status_code >= 500:
        return WebhookInfoUnreachable(
            reason=f"status={r.status_code} description={_description(r)}"
        )
    try:
        data = r.json()
    except Exception:
        data = None
    if (
        r.status_code == 200
        and isinstance(data, dict)
        and data.get("ok")
        and isinstance(data.get("result"), dict)
    ):
        return data["result"]
    logger.error(
        "Telegram getWebhookInfo rejected: status=%s description=%s",
        r.status_code,
        _description(r),
    )
    return WebhookInfoRejected(status_code=r.status_code)


def webhook_registered(info: dict[str, Any], url: str) -> bool:
    """Whether ``info`` (getWebhookInfo's result) already points at ``url``
    with our WEBHOOK_ALLOWED_UPDATES. Telegram does not report the secret
    token; app/main.py covers that with its registration digest."""
    allowed = info.get("allowed_updates")
    return (
        info.get("url") == url
        and isinstance(allowed, list)
        and set(allowed) == set(WEBHOOK_ALLOWED_UPDATES)
    )


async def set_webhook(url: str, *, secret_token: str) -> bool:
    """Register the webhook with Telegram. Idempotent — Telegram dedups."""
    payload = {
        "url": url,
        "secret_token": secret_token,
        "allowed_updates": list(WEBHOOK_ALLOWED_UPDATES),
        "drop_pending_updates": False,
        "max_connections": 40,
    }
    try:
        r = await _idempotent_request(
            "POST",
            _api_url("setWebhook"),
            json=payload,
            timeout=15.0,
            retries=READ_RETRIES,
        )
    except Exception as exc:
        logger.error("Telegram setWebhook failed: %s", _describe_exc(exc))
        return False
    try:
        data = r.json()
    except Exception:
        data = None
    if r.status_code == 200 and isinstance(data, dict) and data.get("ok"):
        # Not the URL: its path is the webhook secret.
        logger.info("Telegram webhook set")
        return True
    logger.error(
        "Telegram setWebhook rejected: status=%s description=%s",
        r.status_code,
        _description(r),
    )
    return False


def _classify_send_response(r: httpx.Response) -> SendResult:
    """Turn a sendMessage HTTP response into a typed result.

    Shared by the sync and async senders so their taxonomy can't drift. Never
    raises: a non-JSON body (Telegram/proxy HTML error page) degrades to
    SendError instead of blowing up the caller with a JSONDecodeError.
    """
    try:
        body = r.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}

    if r.status_code == 200 and body.get("ok"):
        return SendOk()

    description = _redact(str(body.get("description", r.text)))[:500]

    if r.status_code == 429:
        retry_after = int((body.get("parameters") or {}).get("retry_after", 30))
        return SendRateLimited(retry_after=retry_after)

    # 403 is Telegram's code for "bot was blocked" / "user is deactivated".
    # Its description is never read: "chat not found" shares 400
    # with every bad request, so it is a SendError like them.
    if r.status_code == 403:
        return SendBlocked(description=description)

    return SendError(status_code=r.status_code, description=description)


def send_message_sync(
    chat_id: int,
    text: str,
    *,
    parse_mode: str = "HTML",
) -> SendResult:
    """Synchronous sendMessage — called from Celery tasks (which are sync).

    Returns a typed result so callers can branch on rate-limit / blocked /
    transient error without parsing dicts.
    """
    if len(text) > MAX_MESSAGE_LEN:
        text = text[: MAX_MESSAGE_LEN - 1] + "…"

    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": parse_mode,
        "link_preview_options": {"is_disabled": True},
        "disable_notification": False,
    }
    try:
        with httpx.Client(timeout=15.0, transport=_transport()) as client:
            r = client.post(_api_url("sendMessage"), json=payload)
    except httpx.HTTPError as exc:
        return SendError(status_code=0, description=_redact(str(exc)))

    return _classify_send_response(r)


async def send_message_async(
    chat_id: int,
    text: str,
    *,
    parse_mode: str = "HTML",
) -> SendResult:
    """Async sendMessage — used from FastAPI route handlers (welcome, goodbye)."""
    if len(text) > MAX_MESSAGE_LEN:
        text = text[: MAX_MESSAGE_LEN - 1] + "…"

    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": parse_mode,
        "link_preview_options": {"is_disabled": True},
    }
    try:
        async with httpx.AsyncClient(
            timeout=15.0, transport=_async_transport()
        ) as client:
            r = await client.post(_api_url("sendMessage"), json=payload)
    except httpx.HTTPError as exc:
        return SendError(status_code=0, description=_redact(str(exc)))

    return _classify_send_response(r)


# ---------------------------------------------------------------------------
# Minimal Update parser — only the fields we use.
# ---------------------------------------------------------------------------


@dataclass
class TgUser:
    id: int
    first_name: Optional[str]
    username: Optional[str]


@dataclass
class StartUpdate:
    """A `/start <token>` message — what we expect from a deep-link click."""

    chat_id: int
    from_user: TgUser
    token: Optional[str]  # None when /start was sent with no payload


@dataclass
class MyChatMemberUpdate:
    """User changed the bot's membership status (mainly: blocked / unblocked)."""

    chat_id: int
    new_status: str  # "member", "kicked", "left", ...


def bot_command(msg: dict[str, Any]) -> tuple[str, str] | None:
    """The message's leading command and the text after it, from Telegram's
    ``bot_command`` entity at offset 0 (never the text's first characters):
    ``("/start", "<payload>")``; a ``/start@bot`` suffix dropped."""
    text = msg.get("text") or ""
    for entity in msg.get("entities") or ():
        if entity.get("type") == "bot_command" and entity.get("offset") == 0:
            length = entity.get("length") or 0
            command = text[:length].split("@", 1)[0]
            return command, text[length:].strip()
    return None


def parse_update(update: dict[str, Any]) -> StartUpdate | MyChatMemberUpdate | None:
    """Return one of our known update shapes, or None to ignore."""
    if "my_chat_member" in update:
        mcm = update["my_chat_member"]
        chat = mcm.get("chat") or {}
        new_member = mcm.get("new_chat_member") or {}
        chat_id = chat.get("id")
        new_status = new_member.get("status") or ""
        if isinstance(chat_id, int) and new_status:
            return MyChatMemberUpdate(chat_id=chat_id, new_status=new_status)
        return None

    msg = update.get("message") or update.get("edited_message")
    if not msg:
        return None
    command = bot_command(msg)
    if command is None or command[0] != "/start":
        return None
    chat = msg.get("chat") or {}
    chat_id = chat.get("id")
    user = msg.get("from") or {}
    user_id = user.get("id")
    if not isinstance(chat_id, int) or not isinstance(user_id, int):
        return None

    payload = command[1] or None
    return StartUpdate(
        chat_id=chat_id,
        from_user=TgUser(
            id=user_id,
            first_name=user.get("first_name"),
            username=user.get("username"),
        ),
        token=payload,
    )
