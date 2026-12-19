"""One web page as text, with no browser in the backend.

``read_page`` asks Exa's ``/contents`` first: Exa fetches and renders the page on
its own servers (JS sites, PDFs, consent walls) and answers clean text, so no
user-pasted URL is ever opened by a browser of ours (security). Exa
is pay-as-you-go (~$0.001 a page); ``costDollars.total`` is logged per call.

When Exa has no key, answers an error status (a page it could not crawl), an
HTTP 402 / 429 / 5xx, times out, or returns no text, the page is fetched once by
plain HTTP under the full SSRF guard — every hop re-validated, the address that
passed pinned for the connect (``DnsPin`` + ``pinned_transport``), the body and
the whole fetch bounded — and its text taken by lxml off the event loop
(``html_parse.page_text``).

The exa-py SDK is not used here: it is synchronous and has no timeout.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

import anyio.to_thread
import httpx

from app.agents.tools.link_tools import html_parse
from app.agents.tools.link_tools.shared import MAX_PAGE_LENGTH
from app.services import ai_access
from app.utils.url_safety import DnsPin, YouTubePageError, assert_safe_url, pinned_transport, safe_fetch
from app.utils.youtube_url import is_youtube_url

logger = logging.getLogger(__name__)

# Exa's own live crawl gives up at this (ms); the whole call at EXA_TIMEOUT_S.
EXA_LIVECRAWL_TIMEOUT_MS = 15_000
EXA_TIMEOUT_S = 25.0

# The plain-HTTP fallback: one bounded fetch (every hop, head and body inside it).
HTTP_DEADLINE_S = 12.0
HTTP_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
# Bytes of a page read; past it the fetch stops reading (``truncate``), never fails.
HTTP_MAX_BYTES = 2_000_000

# Browser-like headers so sites serve their full HTML (link_preview.py's set).
BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
_HTML_TYPES = ("text/html", "application/xhtml")


@dataclass(frozen=True)
class PageText:
    title: Optional[str]
    text: str
    final_url: str
    source: str  # "exa" | "http"


async def read_with_exa(url: str, *, max_characters: int = MAX_PAGE_LENGTH) -> Optional[PageText]:
    """The page as Exa read it, or None when the caller should fall back (no key,
    an error status, a refused or failed call, no text). Never raises. A local run on a subscription
    reads no page through Exa (``local_ai``): the caller's own fetch reads it."""
    access = ai_access.exa()
    if access is None:
        return None
    from app.services.llm import local_ai

    if local_ai.uses_subscription():
        return None
    body = {
        "urls": [url],
        "text": {"maxCharacters": max_characters},
        "livecrawlTimeout": EXA_LIVECRAWL_TIMEOUT_MS,
    }
    try:
        async with httpx.AsyncClient(timeout=EXA_TIMEOUT_S) as client:
            response = await client.post(f"{access.url}/contents", json=body, headers={"x-api-key": access.key})
    except httpx.HTTPError as exc:
        logger.warning("[PAGE] Exa call failed for %s (%s)", url, type(exc).__name__)
        return None
    if response.status_code != 200:
        logger.warning("[PAGE] Exa answered HTTP %s for %s", response.status_code, url)
        return None
    try:
        data = response.json()
    except ValueError:
        logger.warning("[PAGE] Exa answered a body that is not JSON for %s", url)
        return None
    cost = (data.get("costDollars") or {}).get("total")
    status = next(iter(data.get("statuses") or []), None) or {}
    if status.get("status") == "error":
        error = status.get("error") or {}
        logger.info(
            "[PAGE] Exa could not read %s (%s, http %s, cost $%s)",
            url, error.get("tag"), error.get("httpStatusCode"), cost,
        )
        return None
    result = next(iter(data.get("results") or []), None) or {}
    text = (result.get("text") or "").strip()
    if not text:
        logger.info("[PAGE] Exa returned no text for %s (cost $%s)", url, cost)
        return None
    logger.info("[PAGE] Exa read %s: %d chars (%s, cost $%s)", url, len(text), status.get("source"), cost)
    return PageText(
        title=(result.get("title") or "").strip() or None,
        text=text,
        final_url=result.get("url") or url,
        source="exa",
    )


async def fetch_html(
    url: str,
    *,
    headers: Optional[dict] = None,
    max_bytes: int = HTTP_MAX_BYTES,
    deadline_s: float = HTTP_DEADLINE_S,
) -> httpx.Response:
    """One GET under the full SSRF guard (link_preview.py's shape): one ``DnsPin`` for
    the whole walk, every redirect hop re-validated and connected to at the address
    that passed, the body cut at ``max_bytes`` and the whole fetch at ``deadline_s``.
    A hop to a private or local address raises ``UnsafeUrlError`` (private=True)."""
    pin = DnsPin()
    await anyio.to_thread.run_sync(pin.assert_safe, url)  # a blocking DNS lookup: off the loop
    async with httpx.AsyncClient(
        timeout=HTTP_TIMEOUT,
        follow_redirects=False,
        headers=headers or BROWSER_HEADERS,
        transport=pinned_transport(pin),
    ) as client:
        return await safe_fetch(
            client, url, pin=pin, max_bytes=max_bytes, truncate=True, deadline_s=deadline_s,
        )


def _parse_page(html: str) -> tuple[Optional[str], str]:
    doc = html_parse.parse_document(html)
    title = html_parse.og(html_parse.meta_index(doc), "title") or html_parse.document_title(doc)
    return title, html_parse.page_text(doc)


async def read_with_http(url: str) -> PageText:
    """The page by one guarded plain-HTTP fetch, its text taken by lxml off the loop.
    Raises ``UnsafeUrlError`` for a private hop, ``ValueError`` for no readable text."""
    response = await fetch_html(url)
    response.raise_for_status()
    content_type = response.headers.get("content-type", "").lower()
    if not any(kind in content_type for kind in _HTML_TYPES):
        raise ValueError(f"Not an HTML page ({content_type.split(';')[0] or 'no type'}): {url}")
    title, text = await anyio.to_thread.run_sync(_parse_page, response.text)
    if not text:
        raise ValueError(f"No readable text on {url}")
    final_url = str(response.request.url)
    logger.info("[PAGE] HTTP read %s: %d chars", final_url, len(text))
    return PageText(title=title, text=text, final_url=final_url, source="http")


async def read_page(url: str) -> PageText:
    """``url`` as text: Exa first, plain safe HTTP when Exa cannot. A private or local
    address raises ``UnsafeUrlError`` before anything is asked or fetched, a YouTube one
    ``YouTubePageError`` (``safe_fetch`` refuses such a hop before it is requested; of Exa's
    read, only the page it ended on is known, and its text is dropped)."""
    if is_youtube_url(url):
        raise YouTubePageError(url)
    await anyio.to_thread.run_sync(assert_safe_url, url)  # a blocking DNS lookup: off the loop
    page = await read_with_exa(url)
    if page is not None:
        if is_youtube_url(page.final_url):
            raise YouTubePageError(page.final_url)
        return page
    return await read_with_http(url)
