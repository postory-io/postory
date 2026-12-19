"""A Mastodon server: the host a user typed, a safe client to it, its limits.

The user names the server (``mastodon.social``, ``https://fosstodon.org/``, or
their address ``@me@hachyderm.io``), so every request goes to a host we do not
control: the client is pinned to the addresses that passed the SSRF guard
(``utils.url_safety``), https only, no redirects, at most 2 MB of answer.

Limits a post must keep come from the server itself — ``GET /api/v2/instance``
(``configuration.statuses``, ``configuration.media_attachments``), else the
older ``/api/v1/instance`` — and are stored on the connection
(``platform_auth_meta``) at connect; a reconnect reads them again.
"""

from __future__ import annotations

import logging
import re
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

import anyio
import httpx

from app.config import settings
from app.services.coded_http_error import CodedHTTPException

logger = logging.getLogger(__name__)

#: The server the connect box suggests.
DEFAULT_INSTANCE = "mastodon.social"
USER_AGENT = f"Postory (+{settings.public_origin()})"
TIMEOUT_SECONDS = 15.0

#: A DNS name: labels of letters, digits and inner hyphens, a dot between, a
#: last label of letters (or an IDNA ``xn--`` one).
_HOST = re.compile(
    r"^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})$"
)

INSTANCE_INVALID = "mastodon_instance_invalid"
INSTANCE_UNREACHABLE = "mastodon_instance_unreachable"


def instance_invalid(raw: str) -> CodedHTTPException:
    return CodedHTTPException(
        400, detail="Enter your Mastodon server, like mastodon.social.",
        code=INSTANCE_INVALID, fields={"instance": raw[:255]},
    )


def instance_unreachable(host: str) -> CodedHTTPException:
    return CodedHTTPException(
        400, detail="Postory couldn't reach a Mastodon server at this address. Check it and try again.",
        code=INSTANCE_UNREACHABLE, fields={"instance": host},
    )


def normalize_instance(raw: str | None) -> str:
    """The server's host from what the user typed: a host, a URL, or an address
    (``@user@host``). Lower-case and IDNA-encoded; 400 ``mastodon_instance_invalid``
    for anything that is not a public DNS name (no IP, port or path)."""
    text = (raw or "").strip() or DEFAULT_INSTANCE
    if "@" in text and "://" not in text:
        text = text.rsplit("@", 1)[1]
    text = re.sub(r"^[a-z][a-z0-9+.-]*://", "", text, flags=re.I)
    text = text.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].rstrip(".")
    try:
        host = text.encode("idna").decode("ascii").lower()
    except (UnicodeError, ValueError):
        raise instance_invalid(raw or "") from None
    if not _HOST.match(host):
        raise instance_invalid(raw or "")
    return host


async def _transport(host: str) -> httpx.AsyncBaseTransport:
    """A transport that connects only to the addresses ``host`` resolved to and
    the guard passed; 400 when it resolves to nothing or to a private address."""
    from app.utils.url_safety import DnsPin, UnsafeUrlError, pinned_transport

    pin = DnsPin()
    try:
        await anyio.to_thread.run_sync(pin.assert_safe, f"https://{host}/")
    except UnsafeUrlError:
        raise instance_unreachable(host) from None
    return pinned_transport(pin)


@asynccontextmanager
async def client(host: str, *, timeout: float = TIMEOUT_SECONDS) -> AsyncIterator[httpx.AsyncClient]:
    """An httpx client for ``https://<host>``, SSRF-pinned, no redirects, its answers bounded."""
    from app.utils.url_safety import BoundedAsyncClient

    transport = await _transport(host)
    async with BoundedAsyncClient(
        base_url=f"https://{host}", transport=transport, timeout=timeout,
        follow_redirects=False, headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    ) as http:
        yield http


def _int(value: Any) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def limits_from(body: dict) -> dict[str, int]:
    """The post limits an instance document names (v2, else v1's own keys)."""
    config = body.get("configuration") or {}
    statuses = config.get("statuses") or {}
    media = config.get("media_attachments") or {}
    out = {
        "max_characters": _int(statuses.get("max_characters") or body.get("max_toot_chars")),
        "max_media_attachments": _int(statuses.get("max_media_attachments")),
        "characters_reserved_per_url": _int(statuses.get("characters_reserved_per_url")),
        "image_size_limit": _int(media.get("image_size_limit")),
        "video_size_limit": _int(media.get("video_size_limit")),
    }
    return {key: value for key, value in out.items() if value is not None}


async def instance_facts(http: httpx.AsyncClient) -> dict[str, Any]:
    """``{"version", "limits"}`` from ``/api/v2/instance``, else ``/api/v1/instance``;
    ``instance_unreachable`` when neither answers as a Mastodon server."""
    host = http.base_url.host
    for path in ("/api/v2/instance", "/api/v1/instance"):
        try:
            response = await http.get(path)
            body = response.json() if response.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            body = None
        if isinstance(body, dict) and (body.get("version") or body.get("configuration")):
            return {"version": str(body.get("version") or ""), "limits": limits_from(body)}
    logger.info("Mastodon: %s answers no instance document", host)
    raise instance_unreachable(host)


async def oauth_metadata(http: httpx.AsyncClient) -> dict[str, Any]:
    """The server's OAuth metadata (RFC 8414, Mastodon 4.3+), or ``{}`` on an
    older server — which takes the classic endpoints and no PKCE."""
    try:
        response = await http.get("/.well-known/oauth-authorization-server")
        body = response.json() if response.status_code == 200 else {}
    except (httpx.HTTPError, ValueError):
        body = {}
    return body if isinstance(body, dict) else {}
