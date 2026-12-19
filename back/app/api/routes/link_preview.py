"""Link preview endpoint for fetching OpenGraph metadata from URLs."""

import html as html_lib
import logging
import re
from typing import Annotated, Optional
from urllib.parse import urlparse

import anyio.to_thread
import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from app.agents.tools.link_tools import html_parse
from app.agents.tools.link_tools.shared import REDDIT_ANY_RE
from app.api.deps import get_current_active_user
from app.middleware.rate_limit import limiter
from app.models.user import User
from app.utils.url_safety import (
    DnsPin,
    ResponseTooLargeError,
    YouTubePageError,
    pinned_transport,
    safe_fetch,
)
from app.utils.youtube_url import is_youtube_url

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/link-preview", tags=["Link Preview"])

_TIMEOUT = 8.0
# OG tags live in <head>. 200KB used to be read here purely to be generous, and
# it was the size that made the old backtracking regexes cost 109s of CPU. The
# fetch itself now stops at this many bytes (truncate=True), so a hostile server
# cannot make us buffer more than this either.
_MAX_BODY = 32_000
_MAX_DESCRIPTION = 200  # Max characters for description
_MAX_REDIRECTS = 5
_URL_PATTERN = re.compile(r"https?://\S+")

# Browser-like headers so sites serve full HTML
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

# Sites that support oEmbed — we use their API instead of scraping HTML
_OEMBED_ENDPOINTS: dict[str, str] = {
    "youtube.com": "https://www.youtube.com/oembed",
    "vimeo.com": "https://vimeo.com/api/oembed.json",
    "twitter.com": "https://publish.x.com/oembed",
    "x.com": "https://publish.x.com/oembed",
    "reddit.com": "https://www.reddit.com/oembed",
}


class LinkPreviewResponse(BaseModel):
    """OpenGraph metadata extracted from a URL."""

    url: str
    title: Optional[str] = None
    description: Optional[str] = None
    image: Optional[str] = None
    site_name: Optional[str] = None
    favicon: Optional[str] = None


def _clean_description(text: Optional[str]) -> Optional[str]:
    """Clean up description: strip URLs, collapse whitespace, truncate."""
    if not text:
        return text
    text = _URL_PATTERN.sub("", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > _MAX_DESCRIPTION:
        cut = text[:_MAX_DESCRIPTION]
        for sep in (". ", "! ", "? "):
            last = cut.rfind(sep)
            if last > _MAX_DESCRIPTION // 2:
                cut = cut[: last + 1]
                break
        else:
            last_space = cut.rfind(" ")
            if last_space > _MAX_DESCRIPTION // 2:
                cut = cut[:last_space]
            cut += "..."
        text = cut
    return text or None


def _get_oembed_domain(url: str) -> Optional[str]:
    """Return the oEmbed-capable domain if the URL matches, else None."""
    if is_youtube_url(url):
        return "youtube.com"  # music., m., youtu.be and the no-cookie host too
    if REDDIT_ANY_RE.search(url):
        return "reddit.com"  # old., np., m. and redd.it too
    parsed = urlparse(url)
    host = parsed.netloc.removeprefix("www.").removeprefix("m.")
    return host if host in _OEMBED_ENDPOINTS else None


def _favicon_url(netloc: str) -> str:
    return f"https://www.google.com/s2/favicons?domain={netloc}&sz=32"


async def _fetch_oembed(
    client: httpx.AsyncClient, url: str, domain: str,
) -> Optional[LinkPreviewResponse]:
    """Fetch link preview via oEmbed API."""
    endpoint = _OEMBED_ENDPOINTS[domain]
    try:
        resp = await client.get(
            endpoint,
            params={"url": url, "format": "json"},
        )
        resp.raise_for_status()
        data = resp.json()

        title = data.get("title")
        author = data.get("author_name")
        description = f"by {author}" if author else None
        image = data.get("thumbnail_url")
        site_name = data.get("provider_name")

        parsed = urlparse(url)
        return LinkPreviewResponse(
            url=url,
            title=title,
            description=description,
            image=image,
            site_name=site_name or parsed.netloc.removeprefix("www."),
            favicon=_favicon_url(parsed.netloc),
        )
    except Exception as e:
        logger.warning("oEmbed failed for %s: %s", url.replace('\n', '').replace('\r', ''), e)
        return None


def _extract_meta(html: str, url: str) -> LinkPreviewResponse:
    """Extract OpenGraph and fallback meta tags from HTML.

    CPU-bound and synchronous — call it through ``anyio.to_thread.run_sync`` from
    the route. lxml keeps it linear (the regexes it replaced were quadratic and
    took the worker down), and the input is clamped to ``_MAX_BODY`` here as well
    as at the fetch, so this function is bounded whoever calls it.
    """
    doc = html_parse.parse_document(html[:_MAX_BODY])
    index = html_parse.meta_index(doc)

    def get_og(prop: str) -> Optional[str]:
        return html_parse.og(index, prop)

    def get_meta(name: str) -> Optional[str]:
        return html_parse.named(index, name)

    def unescape(val: Optional[str]) -> Optional[str]:
        # lxml already decodes entities in attribute values; a double-encoded
        # source (&amp;amp;) still needs this pass, and unescape is idempotent
        # on anything already plain.
        return html_lib.unescape(val) if val else val

    title = unescape(get_og("title") or get_meta("title"))
    if not title:
        doc_title = html_parse.document_title(doc)
        if doc_title:
            title = html_lib.unescape(doc_title)

    description = unescape(get_og("description") or get_meta("description"))
    description = _clean_description(description)

    image = unescape(get_og("image") or get_meta("image"))
    site_name = unescape(get_og("site_name"))

    # Resolve relative image URLs
    if image and not image.startswith(("http://", "https://")):
        parsed = urlparse(url)
        if image.startswith("//"):
            image = f"{parsed.scheme}:{image}"
        elif image.startswith("/"):
            image = f"{parsed.scheme}://{parsed.netloc}{image}"
        else:
            image = f"{parsed.scheme}://{parsed.netloc}/{image}"

    parsed = urlparse(url)
    return LinkPreviewResponse(
        url=url,
        title=title,
        description=description,
        image=image,
        site_name=site_name or parsed.netloc.removeprefix("www."),
        favicon=_favicon_url(parsed.netloc),
    )


async def _safe_fetch(
    client: httpx.AsyncClient, url: str, pin: Optional[DnsPin] = None
) -> httpx.Response:
    """Wrap safe_fetch to translate SSRF ValueError into a 400 for this router.

    ``truncate=True``: we only ever read the first ``_MAX_BODY`` bytes, so the cap
    is "stop reading" rather than "fail" — a 5 MB page still gets a preview, and
    a 5 GB one still costs us 32 KB.
    """
    try:
        return await safe_fetch(
            client,
            url,
            max_redirects=_MAX_REDIRECTS,
            pin=pin,
            max_bytes=_MAX_BODY,
            truncate=True,
        )
    except YouTubePageError:
        raise  # a shortener that ends on YouTube: the route answers the bare preview
    except ResponseTooLargeError:
        # Cannot happen under truncate=True; if the flag is ever dropped, fall
        # through to the generic handler (empty preview) rather than a 400.
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


async def _preview(client: httpx.AsyncClient, url: str, pin: DnsPin) -> LinkPreviewResponse:
    """One preview through *client*: oEmbed where a site offers it, else OG tags."""
    # Use oEmbed for supported sites (YouTube, Vimeo, Twitter/X, Reddit)
    oembed_domain = _get_oembed_domain(url)
    if oembed_domain:
        result = await _fetch_oembed(client, url, oembed_domain)
        if result:
            return result
    if is_youtube_url(url) or REDDIT_ANY_RE.search(url):
        # YouTube's pages are never fetched, Reddit's are closed to apps:
        # no oEmbed, no preview.
        return LinkPreviewResponse(url=url)

    # Fallback: scrape HTML for OG meta tags (each hop validated + pinned)
    response = await _safe_fetch(client, url, pin)
    response.raise_for_status()

    content_type = response.headers.get("content-type", "")
    if "text/html" not in content_type and "application/xhtml" not in content_type:
        return LinkPreviewResponse(url=url)

    html = response.text[:_MAX_BODY]
    # Off the event loop: parsing is bounded now, but "bounded" is not
    # "free", and this route is reachable by any verified account.
    return await anyio.to_thread.run_sync(_extract_meta, html, url)


@router.get("", response_model=LinkPreviewResponse)
@limiter.limit("30/minute")
async def get_link_preview(
    request: Request,
    url: str = Query(..., description="URL to fetch preview for"),
    _current_user: Annotated[User, Depends(get_current_active_user)] = None,
):
    """Fetch OpenGraph metadata for a given URL."""
    # One pin per preview: the hostname is resolved once here, and that same
    # address is what the transport below connects to, so a record that flips to
    # a private address after the check is never looked up again. The lookup
    # blocks, so it runs in a worker thread, off the event loop.
    pin = DnsPin()
    if not await anyio.to_thread.run_sync(pin.is_safe, url):
        raise HTTPException(status_code=400, detail="Invalid or blocked URL")

    # The pinned transport is built outside the try: a wiring failure (httpx
    # upgrade) must surface as a 500 we get paged about, not silently fall
    # back to an unpinned fetch.
    transport = pinned_transport(pin)

    try:
        async with httpx.AsyncClient(
            timeout=_TIMEOUT, follow_redirects=False, headers=_HEADERS, transport=transport,
        ) as client:
            return await _preview(client, url, pin)

    except HTTPException:
        raise
    except Exception as e:
        logger.warning("Failed to fetch link preview for %s: %s", url.replace('\n', '').replace('\r', ''), e)
        return LinkPreviewResponse(url=url)
