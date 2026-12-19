"""Threads post extraction: Exa's ``/contents`` read of the post page (``page_reader.read_with_exa``).

Exa's text of a post page leads with the post, then the page's own sections as
headings: the lead block is the post, else the page title. Without Exa (no key,
no cloud link, a local subscription run) the post is not read and the user is
asked to paste it.
"""

import logging
import re

from app.agents.tools.link_tools.page_reader import read_with_exa
from app.agents.tools.link_tools.shared import HOST_PREFIX, normalize_unicode

logger = logging.getLogger(__name__)

# Matches Threads post URLs:
#   threads.net/@username/post/CODE
#   threads.net/t/CODE
# Both .net and .com domains
THREADS_POST_RE = re.compile(
    HOST_PREFIX + r"threads\.(?:net|com)/"
    r"(?:"
    r"@[\w.]+/post/[\w]+"  # /@username/post/CODE
    r"|t/[\w]+"  # /t/CODE
    r")"
)

# Matches ANY threads.net or threads.com URL (for rejecting non-post links)
THREADS_ANY_RE = re.compile(HOST_PREFIX + r"threads\.(?:net|com)/")

# Threads posts are max 500 chars; if we get more than this, extraction is noisy
_MAX_THREADS_TEXT = 1000
# Exa's text of a post page: the post, then the page's own sections as headings.
_HEADING_RE = re.compile(r"^#{1,6} ", re.MULTILINE)


def _post_text(text: str | None) -> str | None:
    """Normalized post text, or None when empty or too long to be one post."""
    text = normalize_unicode((text or "").strip())
    if not text:
        return None
    if len(text) > _MAX_THREADS_TEXT:
        logger.warning(f"[THREADS] text too long ({len(text)} chars), skipping")
        return None
    return text


async def fetch_threads_post(url: str) -> str:
    """Threads post text, ready for post generation: Exa's text's lead block, else its title."""
    page = await read_with_exa(url, max_characters=4_000)
    text = None
    if page is not None:
        lead = _HEADING_RE.split(page.text, maxsplit=1)[0]
        text = _post_text(lead) or _post_text(page.title)
    if text:
        logger.info(f"[THREADS] Exa success ({len(text)} chars)")
        return f"Threads post:\n\n{text}"
    raise ValueError(
        "Could not extract Threads post content. "
        "The post may be private or deleted, or no page reader is configured."
    )
