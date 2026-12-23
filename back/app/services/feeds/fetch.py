"""One guarded, conditional GET of a feed URL.

Every fetch goes through ``utils/url_safety``: the name is resolved once and
pinned, every redirect hop is re-checked, the body is capped at
:data:`MAX_BYTES` and the whole fetch at :data:`DEADLINE_S`. ``If-None-Match``
/ ``If-Modified-Since`` carry the validators the last answer gave, so an
unchanged feed answers 304 with no body.

``settings.feeds_allow_private_targets`` (False in production; a local stack's
override for a feed served on the host) skips the address verdict and the pin,
and keeps the caps.

A failure is a :class:`FeedFetchError` with a fixed ``code`` — the poll stores
it, the web shows its words for it; nothing reads the message.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlparse

import httpx

from app.config import settings
from app.utils import url_safety

#: Feeds are text; 2 MB is far past any real one (the plan's cap).
MAX_BYTES = 2 * 1024 * 1024
#: Per socket operation, and for the whole fetch with its redirects.
TIMEOUT_S = 10.0
DEADLINE_S = 20.0
MAX_URL_LENGTH = 2000

_HEADERS = {
    "User-Agent": f"PostoryFeeds/1 (+{settings.public_origin()})",
    "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, text/xml;q=0.8, */*;q=0.5",
}

#: Every ``FeedFetchError.code``.
FETCH_ERROR_CODES = (
    "invalid_url", "private_address", "unsafe_url", "timeout", "connect", "too_large", "http_status",
)


class FeedFetchError(Exception):
    """The feed could not be fetched. ``code`` is one of :data:`FETCH_ERROR_CODES`;
    ``status`` the HTTP status for ``http_status``."""

    def __init__(self, code: str, *, status: Optional[int] = None) -> None:
        super().__init__(code if status is None else f"{code} {status}")
        self.code = code
        self.status = status


@dataclass(frozen=True)
class FetchResult:
    #: False on a 304: nothing changed since the validators were stored.
    modified: bool
    body: bytes = b""
    etag: Optional[str] = None
    last_modified: Optional[str] = None


def check_url(url: str) -> str:
    """The URL a feed may have: http(s), a host, no user info. Raises ``invalid_url``, or ``unsafe_url``
    for one that starts right and is mistyped further on (its words: check the address)."""
    value = (url or "").strip()
    try:
        parsed = urlparse(value)
        parsed.port  # raises on a port that is no number, or out of range
    except ValueError as exc:  # an unclosed "[" in the host too
        raise FeedFetchError("unsafe_url") from exc
    if (
        not value
        or len(value) > MAX_URL_LENGTH
        or parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username
        or parsed.password
    ):
        raise FeedFetchError("invalid_url")
    return value


def _get_private(url: str, headers: dict[str, str]) -> httpx.Response:
    """The local-stack fetch: no pin, same caps (``feeds_allow_private_targets``)."""
    with httpx.Client(timeout=TIMEOUT_S, follow_redirects=True, max_redirects=5) as client:
        with client.stream("GET", url, headers=headers) as response:
            chunks: list[bytes] = []
            total = 0
            for chunk in response.iter_bytes():
                total += len(chunk)
                if total > MAX_BYTES:
                    raise url_safety.ResponseTooLargeError(url, MAX_BYTES)
                chunks.append(chunk)
            response._content = b"".join(chunks)
            return response


def fetch_feed(
    url: str, *, etag: Optional[str] = None, last_modified: Optional[str] = None
) -> FetchResult:
    """GET ``url`` under the guard, conditionally. Raises :class:`FeedFetchError`."""
    url = check_url(url)
    headers = dict(_HEADERS)
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    try:
        if settings.feeds_allow_private_targets:
            response = _get_private(url, headers)
        else:
            response = url_safety.safe_get_sync(
                url, timeout=TIMEOUT_S, max_bytes=MAX_BYTES, headers=headers, deadline_s=DEADLINE_S,
            )
    except url_safety.UnsafeUrlError as exc:
        raise FeedFetchError("private_address" if exc.private else "unsafe_url") from exc
    except url_safety.ResponseTooLargeError as exc:
        raise FeedFetchError("too_large") from exc
    except httpx.TimeoutException as exc:
        raise FeedFetchError("timeout") from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise FeedFetchError("connect") from exc

    if response.status_code == 304:
        return FetchResult(modified=False, etag=etag, last_modified=last_modified)
    if response.status_code != 200:
        raise FeedFetchError("http_status", status=response.status_code)
    return FetchResult(
        modified=True,
        body=response.content,
        etag=(response.headers.get("etag") or None),
        last_modified=(response.headers.get("last-modified") or None),
    )
