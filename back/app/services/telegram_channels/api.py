"""The Bot API calls a connected channel or group needs.

The bot is Postory's own (``POSTORY_TELEGRAM_BOT_TOKEN``, the one that sends
notifications); its URL, redaction and transports are ``services/telegram``'s, so
nothing here logs a URL (it carries the token).

``call`` answers a ``Reply`` — Telegram's ``ok``/``result``, its ``error_code``,
``description`` and ``parameters`` (``retry_after``, ``migrate_to_chat_id``) — or
raises ``Unreachable``. ``Unreachable.maybe_sent`` tells a failure before any
request byte left (a refused or timed-out connect, a write that never finished:
Telegram acts only on a whole request) from one after it (a read timeout: the
message may be out). Only the second makes a send's outcome unknown.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.config import settings
from app.services import telegram as tg

logger = logging.getLogger(__name__)

#: A send's ceiling: a 50 MB video upload on a slow line still fits.
SEND_TIMEOUT = httpx.Timeout(connect=10.0, read=90.0, write=90.0, pool=10.0)
READ_TIMEOUT = 15.0
FILE_BASE = "https://api.telegram.org/file"


class Unreachable(Exception):
    """No answer from Telegram. ``maybe_sent``: the request may have been acted on."""

    def __init__(self, method: str, reason: str, *, maybe_sent: bool) -> None:
        super().__init__(f"Telegram {method} unreachable: {reason}")
        self.method = method
        self.maybe_sent = maybe_sent


@dataclass
class Reply:
    status: int
    ok: bool
    result: Any = None
    error_code: int | None = None
    description: str = ""
    parameters: dict = field(default_factory=dict)

    @property
    def retry_after(self) -> int | None:
        value = self.parameters.get("retry_after")
        return value if isinstance(value, int) else None

    @property
    def migrate_to_chat_id(self) -> int | None:
        value = self.parameters.get("migrate_to_chat_id")
        return value if isinstance(value, int) else None


def configured() -> bool:
    return bool(settings.postory_telegram_bot_token)


def bot_id() -> int | None:
    """The bot's own user id: the public part of its token, before ":"."""
    token = settings.postory_telegram_bot_token or ""
    head = token.split(":", 1)[0]
    return int(head) if head.isdigit() else None


def _reply(response: httpx.Response) -> Reply:
    try:
        body = response.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        body = {}
    return Reply(
        status=response.status_code,
        ok=bool(body.get("ok")) and response.status_code == 200,
        result=body.get("result"),
        error_code=body.get("error_code") if isinstance(body.get("error_code"), int) else None,
        description=tg._redact(str(body.get("description") or ""))[:500],
        parameters=body.get("parameters") if isinstance(body.get("parameters"), dict) else {},
    )


async def call(method: str, *, json: dict | None = None, data: dict | None = None,
               files: dict | None = None, timeout: Any = READ_TIMEOUT) -> Reply:
    """One Bot API call (a JSON body, or a multipart form with ``files``)."""
    try:
        async with httpx.AsyncClient(timeout=timeout, transport=tg._async_transport()) as client:
            if files:
                response = await client.post(tg._api_url(method), data=data, files=files)
            else:
                response = await client.post(tg._api_url(method), json=json or {})
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.WriteTimeout, httpx.WriteError, httpx.PoolTimeout) as exc:
        raise Unreachable(method, tg._describe_exc(exc), maybe_sent=False) from None
    except httpx.HTTPError as exc:
        raise Unreachable(method, tg._describe_exc(exc), maybe_sent=True) from None
    return _reply(response)


async def get_chat(chat_id: int) -> Reply:
    return await call("getChat", json={"chat_id": chat_id})


async def get_chat_member(chat_id: int, user_id: int) -> Reply:
    return await call("getChatMember", json={"chat_id": chat_id, "user_id": user_id})


async def member_count(chat_id: int) -> int | None:
    """``getChatMemberCount``: a channel's subscribers, a group's members; None when unread."""
    try:
        reply = await call("getChatMemberCount", json={"chat_id": chat_id})
    except Unreachable:
        return None
    return reply.result if reply.ok and isinstance(reply.result, int) else None


async def download_file(file_id: str, *, max_bytes: int = 5 * 1024 * 1024) -> bytes | None:
    """A file the bot can see (a chat's photo), or None. ``getFile`` names its
    path; the download URL carries the token, so it is never stored or logged."""
    try:
        reply = await call("getFile", json={"file_id": file_id})
    except Unreachable:
        return None
    path = (reply.result or {}).get("file_path") if reply.ok else None
    if not path:
        return None
    try:
        async with httpx.AsyncClient(timeout=READ_TIMEOUT, transport=tg._async_transport()) as client:
            response = await client.get(f"{FILE_BASE}/bot{settings.postory_telegram_bot_token}/{path}")
    except httpx.HTTPError as exc:
        logger.warning("Telegram file download failed: %s", tg._describe_exc(exc))
        return None
    if response.status_code != 200 or len(response.content) > max_bytes:
        return None
    return response.content


async def send_text(chat_id: int, text: str, **extra: Any) -> Reply:
    """A plain message (no ``parse_mode``) — the bot's own notes in a chat."""
    return await call("sendMessage", json={"chat_id": chat_id, "text": text, **extra})


async def delete_messages(chat_id: int, message_ids: list[int]) -> Reply:
    return await call("deleteMessages", json={"chat_id": chat_id, "message_ids": message_ids})


async def leave_chat(chat_id: int) -> Reply:
    return await call("leaveChat", json={"chat_id": chat_id})


def can_post(member: dict | None, chat_type: str | None) -> bool:
    """Whether the bot, as this ``ChatMember``, may post in the chat: a
    channel's admin with ``can_post_messages``; a group's admin or member, or a
    restricted member still allowed to send."""
    if not isinstance(member, dict):
        return False
    status = member.get("status")
    if chat_type == "channel":
        return status == "administrator" and bool(member.get("can_post_messages"))
    if status in ("administrator", "member", "creator"):
        return True
    return status == "restricted" and bool(member.get("is_member")) and bool(member.get("can_send_messages"))


def is_admin(member: dict | None) -> bool:
    return isinstance(member, dict) and member.get("status") in ("creator", "administrator")
