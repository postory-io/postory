"""LinkedIn post extraction: Exa's ``/contents`` read of the post page (``page_reader.read_with_exa``).

Exa's text of a post page is its title, the author's lines, the post, then each comment
under its author's lines. The title is the post's start (cut with "…") ``| author | N
comments``: the post is the block that starts with it, up to the next block Exa indents
(a commenter's name). With no such block the whole text is the post.

Without Exa (no key, no cloud link, a local subscription run) the post is not read
and the user is asked to paste it.
"""

import logging
import re

from app.agents.tools.link_tools.page_reader import PageText, read_with_exa
from app.agents.tools.link_tools.shared import HOST_PREFIX, MAX_SOCIAL_POST_LENGTH, normalize_unicode

logger = logging.getLogger(__name__)

# Matches LinkedIn post URLs:
#   /posts/username_slug-activityid-hash
#   /feed/update/urn:li:activity:...
#   /feed/update/urn:li:ugcPost:...
LINKEDIN_POST_RE = re.compile(
    HOST_PREFIX + r"linkedin\.com/"
    r"(?:"
    r"posts/[^/]+"                          # /posts/username_slug-id-hash
    r"|feed/update/urn:li:(?:activity|ugcPost):\d+"  # /feed/update/urn:li:activity:123
    r")"
)

# Matches ANY linkedin.com URL (for rejecting non-post links)
LINKEDIN_ANY_RE = re.compile(HOST_PREFIX + r"linkedin\.com/")

# Characters of the title's lead that find the post's first block.
_LEAD_CHARS = 40


def _post_body(page: PageText) -> str:
    """The post out of Exa's text of its page (see the module's doc)."""
    blocks = page.text.split("\n\n")
    lead = (page.title or "").split(" | ", 1)[0].rstrip("…").strip()[:_LEAD_CHARS]
    if lead:
        for start in range(1, len(blocks)):
            if blocks[start].startswith(lead):
                end = next((i for i in range(start + 1, len(blocks)) if blocks[i][:1].isspace()), len(blocks))
                return "\n\n".join(blocks[start:end]).strip()
    return page.text.strip()


async def fetch_linkedin_post(url: str) -> str:
    """LinkedIn post text, ready for post generation."""
    # Room for the lines before the post and the post itself (LinkedIn caps one at 3,000 characters).
    page = await read_with_exa(url, max_characters=MAX_SOCIAL_POST_LENGTH)
    text = normalize_unicode(_post_body(page)).strip() if page is not None else ""
    if text:
        logger.info(f"[LINKEDIN] Exa success ({len(text)} chars)")
        return f"LinkedIn post:\n\n{text}"
    raise ValueError(
        "Could not extract LinkedIn post content. "
        "The post may be private or deleted, or no page reader is configured."
    )
