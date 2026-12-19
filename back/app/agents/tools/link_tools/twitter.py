"""X post extraction: X's official oEmbed endpoint (publish.x.com, no key) for the post's text,
else Exa's ``/contents`` read of the post page (``page_reader.read_with_exa``).

oEmbed goes first: Exa answers an x.com post with an error status (``SOURCE_NOT_AVAILABLE``,
HTTP 403), so its read is only the second try. Only the post text is read — video attached
to a post is not transcribed, and an X Article's oEmbed text is its link alone.
"""

import logging
import re

import anyio.to_thread
import httpx

from app.agents.tools.link_tools import html_parse
from app.agents.tools.link_tools.page_reader import read_with_exa
from app.agents.tools.link_tools.shared import HOST_PREFIX, MAX_SOCIAL_POST_LENGTH, normalize_unicode

logger = logging.getLogger(__name__)

# Regex that matches Twitter/X status URLs and captures (screen_name, tweet_id)
_TWITTER_STATUS_RE = re.compile(
    HOST_PREFIX + r"(?:twitter\.com|x\.com)/(\w+)/status/(\d+)"
)

# Regex that matches ANY twitter.com or x.com URL (for rejecting non-post links)
TWITTER_ANY_RE = re.compile(HOST_PREFIX + r"(?:twitter\.com|x\.com)/")

OEMBED_URL = "https://publish.x.com/oembed"
_OEMBED_TIMEOUT = httpx.Timeout(10.0, connect=5.0)


def extract_twitter_ids(url: str) -> tuple[str, str] | None:
    """Return (screen_name, tweet_id) if *url* is a Twitter/X status link, else None."""
    m = _TWITTER_STATUS_RE.search(url)
    return (m.group(1), m.group(2)) if m else None


async def _from_exa(url: str) -> str | None:
    # One character past the extractor's cap, so a post over it is refused, never cut.
    page = await read_with_exa(url, max_characters=MAX_SOCIAL_POST_LENGTH + 1)
    if page is None:
        return None
    return normalize_unicode(page.text).strip() or None


def _oembed_text(markup: str) -> str:
    """The post's text in oEmbed's ``<blockquote><p>…</p>&mdash; author</blockquote>``."""
    doc = html_parse.parse_document(markup)
    para = next(doc.iter("p"), None) if doc is not None else None
    return html_parse.element_text(para)


async def _from_oembed(url: str) -> str | None:
    try:
        async with httpx.AsyncClient(timeout=_OEMBED_TIMEOUT) as client:
            response = await client.get(OEMBED_URL, params={"url": url, "omit_script": "1", "dnt": "true"})
        response.raise_for_status()
        markup = response.json().get("html") or ""
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        logger.warning("[TWITTER] oEmbed could not read %s (%s)", url, type(exc).__name__)
        return None
    text = await anyio.to_thread.run_sync(_oembed_text, markup)
    return normalize_unicode(text).strip() or None


async def fetch_tweet(screen_name: str, tweet_id: str) -> str:
    """The post's text, ready for post generation: X's oEmbed first, Exa when it gives nothing."""
    url = f"https://x.com/{screen_name}/status/{tweet_id}"
    text = await _from_oembed(url)
    source = "oEmbed"
    if not text:
        text, source = await _from_exa(url), "Exa"
    if text:
        logger.info(f"[TWITTER] {source} read post {tweet_id} ({len(text)} chars)")
        return f"Tweet:\n\n{text}"
    raise ValueError(
        f"Could not fetch tweet {tweet_id}. "
        "The tweet may be deleted or from a private account."
    )
