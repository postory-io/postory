"""Article content extraction: any web page, read by ``page_reader`` (no browser)."""

import hashlib
import logging

from app.agents.tools.link_tools.page_reader import read_page

logger = logging.getLogger(__name__)


def content_fingerprint(text: str) -> str:
    """Short stable digest of crawled text, for logs.

    Crawled page bodies are third-party content *and* a record of exactly what a
    user pasted into chat, and container logs are retained. A length plus a
    fingerprint answers every question the old 2000-character dumps were there
    for ("did we get the same page twice?", "did the extractor change?") without
    putting the content in the log. The body itself stays available at DEBUG.
    """
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:12]


async def process_article(url: str) -> tuple[str, str]:
    """Read *url* and return (raw_text, cleaned_text).

    Exa answers the page's main text already cleaned, and the plain-HTTP fallback
    keeps only the article's blocks (``html_parse.page_text``), so both are the
    same text. A private or local address raises ``UnsafeUrlError`` before any
    fetch (``read_page``); a page with no text raises ``ValueError``.
    """
    page = await read_page(url)
    text = page.text.strip()
    if not text:
        raise ValueError(f"Could not extract any content from {url}. The page may be empty or blocked.")
    logger.info(
        f"[ARTICLE] Read by {page.source} ({len(text)} chars, sha256:{content_fingerprint(text)})"
    )
    logger.debug(f"[ARTICLE] Page text body:\n{text[:2000]}")
    return text, text
