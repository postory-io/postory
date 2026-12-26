"""The one outbound layer for everything we send to a user-named MCP server.

Discovery, client registration, the token exchange (and A2's refresh), the
revoke, ``tools/list`` and ``tools/call`` all go through :func:`request`. It is
built on ``utils/url_safety`` (httpx + httpcore), not on the ``mcp`` SDK's
client: the pinned ``mcp`` 2.2.0 ``streamable_http_client`` takes an
``httpx2.AsyncClient`` — another HTTP stack our DNS pin does not reach — and
buffers every JSON answer whole (``response.aread()``), so neither the pin nor a
byte cap would hold through it. ``mcp_client.py`` speaks the few streamable-HTTP
messages we need over this layer instead (spike 12-02).

Every request:

* **https only, no userinfo** — on the URL and on every redirect target;
* **DNS pinned** — one :class:`~app.utils.url_safety.DnsPin` per request; every
  address of every host must be public (private, loopback, link-local, CGNAT,
  metadata refused) and the transport connects only to the address that passed;
* **one total deadline** over DNS, connect, head and body of every hop
  (``anyio.fail_after`` plus the per-socket clamp of the pinned transport);
* **a byte cap enforced while reading** — a declared ``Content-Length`` over it
  is refused before a byte is read, the raw stream and the decoded stream each
  stop at it, so an oversized answer is never buffered;
* **its own client** — no default headers, no cookies, no connection pool shared
  with another request; headers are given per request.

The credential boundary (plan review round 2). A request that carries a
credential or a body (an ``Authorization`` header, a token exchange, a JSON-RPC
message) follows a redirect only when it stays on the same origin, keeps its
method (307/308; a 301/302/303 on such a request is refused, never turned into a
GET) and names no userinfo. Only an unauthenticated GET (discovery) may follow a
redirect to another origin, and it carries nothing there. So a token or a body
never reaches a host the user did not name.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import urlencode, urlsplit

import anyio
import httpx

from app.config import settings
from app.utils import url_safety
from app.utils.url_safety.bounds import (
    bind_raw_stream,
    budget_source,
    fail_after,
    hop_timeout,
    reject_content_encoding,
    reject_declared_size,
)

logger = logging.getLogger(__name__)

USER_AGENT = f"Postory-Connectors/1 (+{settings.public_origin()})"
MAX_REDIRECTS = 5
#: A metadata document or a token answer; ``tools/list`` asks for more.
DEFAULT_MAX_BYTES = 256 * 1024
DEFAULT_DEADLINE_S = 20.0

# Why a request was refused or failed, in :class:`OutboundRefused.reason`.
NOT_HTTPS = "not_https"
UNSAFE_HOST = "unsafe_host"  # a private, loopback, link-local or metadata address
REDIRECT_REFUSED = "redirect_refused"
TOO_LARGE = "too_large"
TIMEOUT = "timeout"
UNREACHABLE = "unreachable"
ENCODED = "encoded_body"  # a gzip/br/... body: decoding it would allocate before the cap counts

_REDIRECTS = frozenset({301, 302, 303, 307, 308})
_METHOD_KEEPING = frozenset({307, 308})


class OutboundRefused(Exception):
    """A request we refused to send, or one that failed in transit.

    ``host`` is the only part of the URL it carries (no path, no query).
    """

    def __init__(self, reason: str, host: str | None) -> None:
        super().__init__(f"{reason}: {host or '?'}")
        self.reason = reason
        self.host = host

    @property
    def ssrf(self) -> bool:
        """A refusal by the address guard (a private target), not a failure."""
        return self.reason == UNSAFE_HOST


@dataclass(frozen=True)
class Response:
    status: int
    headers: httpx.Headers
    body: bytes
    url: str

    @property
    def content_type(self) -> str:
        return (self.headers.get("content-type") or "").split(";", 1)[0].strip().lower()

    def json(self) -> Any:
        """The body as JSON; ``ValueError`` when it is not."""
        return json.loads(self.body.decode("utf-8"))


def host_of(url: str) -> str | None:
    try:
        return urlsplit(url).hostname
    except ValueError:
        return None


def check_url(url: str) -> None:
    """The syntactic rules every URL and redirect target keeps (no DNS)."""
    try:
        parts = urlsplit(url)
        port = parts.port  # raises on a non-numeric or out-of-range port
    except ValueError:
        raise OutboundRefused(NOT_HTTPS, None) from None
    if parts.scheme != "https" or not parts.hostname or port == 0:
        raise OutboundRefused(NOT_HTTPS, parts.hostname)
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise OutboundRefused(NOT_HTTPS, parts.hostname)


def _origin(url: str) -> tuple[str, str, int]:
    parts = urlsplit(url)
    return parts.scheme, (parts.hostname or "").lower(), parts.port or 443


def _transport_for(pin: url_safety.DnsPin) -> httpx.AsyncBaseTransport:
    """The DNS-pinned transport. The one seam a test replaces (a fake server)."""
    return url_safety.pinned_transport(pin)


async def _assert_public(pin: url_safety.DnsPin, url: str) -> None:
    """Resolve once (off the loop) and refuse a non-public or unresolvable host."""
    try:
        await anyio.to_thread.run_sync(pin.assert_safe, url)
    except url_safety.UnsafeUrlError as exc:
        reason = UNSAFE_HOST if exc.private else UNREACHABLE
        raise OutboundRefused(reason, host_of(url)) from None


def _redirect_target(current: str, response: httpx.Response) -> str:
    """The absolute redirect target; refused when it is unreadable or names userinfo."""
    host = host_of(current)
    try:
        target = str(httpx.URL(current).join(response.headers["location"]))
    except (httpx.InvalidURL, ValueError, KeyError):
        raise OutboundRefused(REDIRECT_REFUSED, host) from None
    parts = urlsplit(target)
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise OutboundRefused(REDIRECT_REFUSED, host)
    return target


def _credential_rules(current: str, target: str, status: int) -> None:
    """A request with a credential or a body follows only a same-origin 307/308:
    never to another host, never turned into a GET (the SDK's boundary)."""
    if _origin(target) != _origin(current) or status not in _METHOD_KEEPING:
        raise OutboundRefused(REDIRECT_REFUSED, host_of(current))


async def request(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    json_body: Any = None,
    form: dict[str, str] | None = None,
    max_bytes: int = DEFAULT_MAX_BYTES,
    deadline_s: float = DEFAULT_DEADLINE_S,
    deadline_at: float | None = None,
    on_chunk: Callable[[bytes, str], bool] | None = None,
) -> Response:
    """Send one request under the guard and read its answer, bounded.

    ``deadline_at`` (a ``url_safety`` monotonic instant) shares one budget across
    several requests (an MCP initialize + list); else ``deadline_s`` starts one.
    ``on_chunk(chunk, content_type)`` sees each decoded chunk as it arrives and
    returns True to stop reading (an SSE stream that already carried the answer). Raises
    :class:`OutboundRefused`; any HTTP status is an answer, not an error.
    """
    method = method.upper()
    sent_headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "identity", **(headers or {})}
    content: bytes | None = None
    if json_body is not None:
        content = json.dumps(json_body, separators=(",", ":")).encode()
        sent_headers.setdefault("Content-Type", "application/json")
    elif form is not None:
        content = urlencode(form).encode()
        sent_headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
    credentialed = content is not None or any(k.lower() == "authorization" for k in sent_headers)
    if not credentialed and method not in ("GET", "HEAD"):
        credentialed = True  # a body-less write keeps the strict rules too

    deadline = deadline_at if deadline_at is not None else url_safety._deadline_from(deadline_s)
    pin = url_safety.DnsPin()
    current = url
    with url_safety.bind_deadline(budget_source(deadline)):
        async with httpx.AsyncClient(
            transport=_transport_for(pin), follow_redirects=False, trust_env=False,
            # The deadline bounds every phase (hop_timeout). A number here for reading would cut a longer ``deadline_at``.
            timeout=httpx.Timeout(None, connect=DEFAULT_DEADLINE_S),
        ) as client:
            for _hop in range(MAX_REDIRECTS + 1):
                check_url(current)
                with _mapped(current):
                    with fail_after(deadline):
                        await _assert_public(pin, current)
                        timeout = hop_timeout(client, deadline, current)
                        async with client.stream(
                            method, current, headers=sent_headers, content=content, timeout=timeout,
                        ) as response:
                            if response.status_code not in _REDIRECTS or not response.headers.get("location"):
                                return await _read(response, current, max_bytes, deadline, on_chunk)
                            target, hop_status = _redirect_target(current, response), response.status_code
                        # The target is judged before the credential rules, so a
                        # redirect into a private network is named an SSRF refusal
                        # (an event) whatever request it was; nothing connects to it.
                        check_url(target)
                        await _assert_public(pin, target)
                        if credentialed:
                            _credential_rules(current, target, hop_status)
                current = target
    raise OutboundRefused(REDIRECT_REFUSED, host_of(url))


async def _read(response: httpx.Response, url: str, max_bytes: int, deadline: float | None,
                on_chunk: Callable[[bytes, str], bool] | None) -> Response:
    # Accept-Encoding: identity is only a preference; an encoded body is refused before
    # HTTPX builds a decoder (a small gzip can inflate to tens of MB before the cap counts).
    reject_content_encoding(response)
    reject_declared_size(response, url, max_bytes)
    content_type = (response.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    bind_raw_stream(response, url, max_bytes, False, deadline, is_async=True)
    chunks: list[bytes] = []
    total = 0
    async for chunk in response.aiter_bytes():
        total += len(chunk)
        if total > max_bytes:
            raise url_safety.ResponseTooLargeError(url, max_bytes)
        chunks.append(chunk)
        if on_chunk is not None and on_chunk(chunk, content_type):
            break
    return Response(status=response.status_code, headers=response.headers, body=b"".join(chunks), url=url)


class _mapped:
    """Turn the transport's failures into :class:`OutboundRefused` (host only)."""

    def __init__(self, url: str) -> None:
        self._host = host_of(url)

    def __enter__(self) -> None:
        return None

    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc is None or isinstance(exc, OutboundRefused):
            return False
        if isinstance(exc, url_safety.ResponseTooLargeError):
            raise OutboundRefused(TOO_LARGE, self._host) from None
        if isinstance(exc, url_safety.UnsupportedContentEncodingError):
            raise OutboundRefused(ENCODED, self._host) from None
        if isinstance(exc, url_safety.UnsafeUrlError):
            raise OutboundRefused(UNSAFE_HOST if exc.private else UNREACHABLE, self._host) from None
        if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
            raise OutboundRefused(TIMEOUT, self._host) from None
        if isinstance(exc, (httpx.HTTPError, OSError)):
            logger.info("Tool connector request to %s failed: %s", self._host, type(exc).__name__)
            raise OutboundRefused(UNREACHABLE, self._host) from None
        return False
