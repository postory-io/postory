"""A link to one of our own saved posts, read from the database, never fetched as a web page.

The app's own address answers a page of scripts, so a fetch of it read nothing and the turn said the link was
closed. :func:`read` gives the post's text and state for ``context.read_turn_link`` (``read_link`` and a create
from a link alike); the post itself comes onto the board before the turn (``sessions/attached_posts``).
"""

from __future__ import annotations

import asyncio
from typing import Any, Optional

#: The source type of a post read by its own link.
SOURCE_TYPE = "postory_post"
NOT_FOUND = ("That link names no post of theirs in Postory: it was deleted, its preview link was turned off, or it "
             "is another account's post.")


def is_ours(url: Any) -> bool:
    from app.services.posts.post_link import parse

    return parse(url) is not None


def _read(user_id: str, url: str) -> Optional[str]:
    from uuid import UUID

    from app.database import SessionLocal
    from app.services.posts import post_link
    from app.services.sessions.attached_posts import status_of

    db = SessionLocal()
    try:
        post = post_link.resolve(db, UUID(str(user_id)), url)
        if post is None:
            return None
        parts = [post.content or "", *(s.content or "" for s in sorted(post.segments, key=lambda s: s.position))]
        words = "\n\n".join(p for p in parts if p.strip()) or "(no text)"
        return f"The user's own post in Postory (cal:{post.id}, {status_of(db, post)}):\n{words}"
    finally:
        db.rollback()
        db.close()


async def read(state: Any, url: str) -> Optional[str]:
    """The text of the post ``url`` names; None when it is no post of this user's."""
    user_id = state.get("_user_id")
    return await asyncio.to_thread(_read, str(user_id), url) if user_id else None


__all__ = ["NOT_FOUND", "SOURCE_TYPE", "is_ours", "read"]
