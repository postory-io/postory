"""A link to one of our posts, read in one place (the chat, MCP, the public API).

Two addresses name a post: the app's own (``/calendar?focus=<post id>``, with or without
``view=list``; the older ``/drafts`` and ``/posts`` redirect to it) and its public preview
(``/p/<token>``, ``services/post_share_links``). A language prefix (``/uk/calendar``) changes neither.

Only this deployment's own host counts (``settings.frontend_url``, with or without ``www.``): a post id in
anyone else's address is no link of ours. :func:`resolve` answers the caller's own post or None, so a
foreign, deleted or revoked link all read as one "no such post"; a preview token of another account's post
names nothing here, though the page itself is public.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Optional
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

from sqlalchemy.orm import Session

#: The app pages whose ``focus`` names a post.
_FOCUS_PAGES = frozenset({"calendar", "drafts", "posts"})
#: A token's most characters (``post_share_links.resolve``).
_TOKEN_CHARS = 64
#: Where one URL ends inside typed text.
_URL = re.compile(r"(?:https?://)?[^\s<>\"'`]+", re.IGNORECASE)
_TRAILING = ".,;:!?)]}»”’"


@dataclass(frozen=True)
class PostLink:
    """What a link names: ``post_id``, or the ``token`` of a public preview."""

    url: str
    post_id: Optional[UUID] = None
    token: Optional[str] = None


def _own_host(parts: Any) -> bool:
    from app.config import settings

    ours = urlsplit(settings.frontend_url)
    bare = lambda host: (host or "").lower().removeprefix("www.")  # noqa: E731
    try:
        return bool(ours.hostname) and bare(parts.hostname) == bare(ours.hostname) and parts.port == ours.port
    except ValueError:  # a port that is no number
        return False


def parse(url: Any) -> Optional[PostLink]:
    """``url`` as a link to one of our posts, else None. No database: the post may not exist."""
    from app.locales import INTERFACE_LOCALES

    raw = str(url or "").strip()
    if not raw or len(raw) > 2000:
        return None
    try:
        parts = urlsplit(raw if "://" in raw else f"https://{raw}")
        if parts.scheme not in ("http", "https") or not _own_host(parts):
            return None
        path = [p for p in parts.path.split("/") if p]
        if path and path[0] in INTERFACE_LOCALES:
            path = path[1:]
        if len(path) == 1 and path[0] in _FOCUS_PAGES:
            named = parse_qs(parts.query).get("focus") or []
            return PostLink(raw, post_id=UUID(named[0])) if named else None
        if len(path) == 2 and path[0] == "p" and len(path[1]) <= _TOKEN_CHARS:
            return PostLink(raw, token=path[1])
    except ValueError:
        return None
    return None


def links_in(text: Any) -> list[PostLink]:
    """Every link to one of our posts in typed ``text``, in order, each post once."""
    out: list[PostLink] = []
    for found in _URL.findall(str(text or "")):
        link = parse(found.rstrip(_TRAILING))
        if link is not None and not any((link.post_id, link.token) == (o.post_id, o.token) for o in out):
            out.append(link)
    return out


def resolve(db: Session, user_id: Any, link: Any) -> Optional[Any]:
    """The caller's own post ``link`` (a :class:`PostLink` or a URL) names, else None."""
    from app.models.post import Post
    from app.models.post_share_link import PostShareLink

    if not isinstance(link, PostLink):
        link = parse(link)
    if link is None:
        return None
    post_id = link.post_id
    if post_id is None:
        post_id = (
            db.query(PostShareLink.post_id)
            .filter(PostShareLink.token == link.token, PostShareLink.revoked_at.is_(None))
            .scalar()
        )
    if post_id is None:
        return None
    return (
        db.query(Post)
        .filter(Post.id == post_id, Post.user_id == user_id, Post.status != "session_shadow")
        .one_or_none()
    )


__all__ = ["PostLink", "links_in", "parse", "resolve"]
