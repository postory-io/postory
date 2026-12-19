"""The one backend builder of a same-origin link to the posts list.

The posts list is the Calendar page's list mode (``/calendar?view=list``):
All (no ``status``, the default) · Drafts · Scheduled · Published, and the
Archive. It was ``/drafts`` until the
Drafts page merged into the Calendar; old ``/drafts…`` and
``/posts…`` links — notification rows store their CTA path — 308 to it with
their query kept (``front/redirects.ts``). Every notification CTA, Telegram
button, email and MCP link that opens the list is built here; the front twin is
``front/src/lib/postsListUrl.ts``.
"""

from __future__ import annotations

from typing import Optional
from urllib.parse import urlencode

POSTS_LIST_PATH = "/calendar"


def posts_list_path(**params: Optional[object]) -> str:
    """``/calendar?view=list&…`` with the given params (None and empty dropped)."""
    query = {"view": "list"}
    for key, value in params.items():
        if value is None or value == "":
            continue
        query[key] = str(value)
    return f"{POSTS_LIST_PATH}?{urlencode(query)}"


def posts_list_post_path(post_id: object) -> str:
    """The list opened on one post; the page resolves its tab from the id."""
    return posts_list_path(focus=post_id)
