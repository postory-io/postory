"""The Discord REST calls a connected server needs (docs.discord.com/developers, API v10).

The bot is Postory's own (``DISCORD_BOT_TOKEN``). ``call`` answers a ``Reply`` —
the HTTP status, the body and Discord's numeric error ``code`` — or raises
``Unreachable``; ``maybe_sent`` tells a failure before the request left from one
after it (a read timeout: the message may be out). A refusal is read by its
status and code, never its message.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from app.config import settings

BASE = "https://discord.com/api/v10"
#: Discord refuses a client that does not name itself this way (reference → User Agent).
USER_AGENT = "DiscordBot (https://postory.io, 1.0)"
READ_TIMEOUT = 15.0
SEND_TIMEOUT = httpx.Timeout(connect=10.0, read=90.0, write=90.0, pool=10.0)

# Discord's JSON error codes this code acts on.
UNKNOWN_CHANNEL = 10003
UNKNOWN_GUILD = 10004
UNKNOWN_MESSAGE = 10008
MISSING_ACCESS = 50001
MISSING_PERMISSIONS = 50013
TOO_LARGE = 40005


class Unreachable(Exception):
    """No answer from Discord. ``maybe_sent``: the request may have been acted on."""

    def __init__(self, what: str, *, maybe_sent: bool) -> None:
        super().__init__(f"Discord unreachable: {what}")
        self.maybe_sent = maybe_sent


@dataclass
class Reply:
    status: int
    body: Any = None

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    @property
    def code(self) -> int | None:
        value = self.body.get("code") if isinstance(self.body, dict) else None
        return value if isinstance(value, int) else None

    @property
    def retry_after(self) -> float | None:
        value = self.body.get("retry_after") if isinstance(self.body, dict) else None
        return float(value) if isinstance(value, (int, float)) else None


def configured() -> bool:
    return bool(settings.discord_client_id and settings.discord_client_secret and settings.discord_bot_token)


def bot_headers() -> dict[str, str]:
    return {"Authorization": f"Bot {settings.discord_bot_token}", "User-Agent": USER_AGENT}


def transport() -> httpx.AsyncBaseTransport | None:
    """The transport of every async call (None: httpx's own); tests replace it."""
    return None


def reply_of(response: httpx.Response) -> Reply:
    try:
        return Reply(response.status_code, response.json())
    except ValueError:
        return Reply(response.status_code)


async def call(method: str, path: str, *, timeout: Any = READ_TIMEOUT, **request: Any) -> Reply:
    """One REST call as the bot (``json``, ``params``, or ``data`` with ``files``)."""
    what = f"{method} {path}"
    try:
        async with httpx.AsyncClient(timeout=timeout, transport=transport()) as client:
            return reply_of(await client.request(method, f"{BASE}{path}", headers=bot_headers(), **request))
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.WriteTimeout, httpx.WriteError, httpx.PoolTimeout) as exc:
        raise Unreachable(f"{what}: {type(exc).__name__}", maybe_sent=False) from None
    except httpx.HTTPError as exc:
        raise Unreachable(f"{what}: {type(exc).__name__}", maybe_sent=True) from None
