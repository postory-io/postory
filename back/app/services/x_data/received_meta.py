"""Comments under an Instagram or Facebook Page post: one conversation per post.

The Instagram and Facebook half of one received-replies WALK, which
``received_platform.walk_anchor`` delegates here; the anchors (which posts, the
count delta, the walk cap) and the classification are ``received_stream``'s and
``received_platform.classify``'s, as on Threads.

* **Instagram** — ``GET /{media-id}/comments`` on the row's own host
  (``instagram_graph.graph_base``), each top-level comment with its ``replies``
  (Instagram nests one level only), cursor paged, at most :data:`MAX_PAGES`
  pages. Meta returns them newest first (its default, no ``order`` to ask), so
  on a post past the cap the oldest are the ones not read. The inline
  ``replies`` are one page: a comment whose replies page on (``paging.next``,
  or a full page with a cursor) has the rest read from
  ``GET /{comment-id}/replies`` (:data:`MAX_REPLY_PAGES` per comment,
  :data:`MAX_REPLY_CALLS` per post); a nested read that fails or runs out
  lands the post ``capped``, never covered, so a later walk reads it again
  rather than offering an answered comment for a reply. A comment's author is ``from{id}``/``username``; the user's own is
  ``from.id`` = the account's id. A comment the user hid is not stored. An
  Instagram comment has no URL of its own: it links to the post's.
* **Facebook Page** — ``GET /{post-id}/comments?filter=stream``: every comment
  at any depth, flattened, asked newest first (``order=reverse_chronological``:
  the cap drops the oldest) and put back in time order for ``classify``, whose
  first answer to a comment is the one kept; ``parent`` names a reply's comment;
  the Page's own comments are ``from.id`` = the Page id. A hidden one is not
  stored. ``permalink_url`` is the comment's own link.

Both answer likes as the comment's count; nothing else is counted. A 190/102
fails the walk ``token_expired`` (``platform_run`` asks for the reconnect).
"""

from __future__ import annotations

import logging
from typing import Optional

import httpx

from .pages_instagram import terminal
from .pages_platform import TOKEN_EXPIRED
from .pages_threads import _iso
from .received_platform import Conversation, Node

logger = logging.getLogger(__name__)

#: Comment pages one walk may read.
MAX_PAGES = 5
PAGE_LIMIT = 50
#: Pages of one Instagram comment's replies read past its inline page.
MAX_REPLY_PAGES = 5
#: ``/{comment-id}/replies`` calls one post's walk may spend.
MAX_REPLY_CALLS = 20
#: Graph's default page size: an inline ``replies`` page this full with a
#: cursor may hold more even without ``paging.next``.
INLINE_REPLIES = 25
#: ``x_received_replies`` id columns are String(100).
_ID_MAX = 100

_IG_COMMENT = "id,text,timestamp,username,from{id,username},like_count,hidden"
IG_FIELDS = f"{_IG_COMMENT},replies{{{_IG_COMMENT}}}"
FB_FIELDS = "id,message,created_time,from{id,name,picture},parent{id},is_hidden,like_count,permalink_url"


def _ig_node(raw: dict, parent_id: str, own_id: str, permalink: Optional[str]) -> Optional[Node]:
    node_id = str(raw.get("id") or "")
    if not node_id or len(node_id) > _ID_MAX or raw.get("hidden"):
        return None
    author = raw.get("from") or {}
    return Node(
        id=node_id, parent_id=parent_id, mine=bool(own_id) and str(author.get("id") or "") == own_id,
        item={
            "text": raw.get("text"),
            "timestamp": _iso(raw.get("timestamp")),
            "author_username": raw.get("username") or author.get("username"),
            "author_id": str(author["id"]) if author.get("id") else None,
            "permalink": permalink,
            "media_type": "TEXT",
            "likes": int(raw.get("like_count") or 0),
        },
    )


def _fb_node(raw: dict, post_id: str, page_id: str) -> Optional[Node]:
    node_id = str(raw.get("id") or "")
    if not node_id or len(node_id) > _ID_MAX or raw.get("is_hidden"):
        return None
    author = raw.get("from") or {}
    picture = ((author.get("picture") or {}).get("data") or {}).get("url")
    return Node(
        id=node_id, parent_id=str((raw.get("parent") or {}).get("id") or post_id),
        mine=bool(page_id) and str(author.get("id") or "") == page_id,
        item={
            "text": raw.get("message"),
            "timestamp": _iso(raw.get("created_time")),
            "author_username": author.get("name"),
            "author_display_name": author.get("name"),
            "author_avatar_url": picture,
            "author_id": str(author["id"]) if author.get("id") else None,
            "permalink": raw.get("permalink_url"),
            "media_type": "TEXT",
            "likes": int(raw.get("like_count") or 0),
        },
    )


async def _pages(
    client: httpx.AsyncClient, url: str, params: dict, conv: Conversation, what: str,
    max_pages: int = MAX_PAGES,
):
    """Yield each page's rows; land ``conv``'s status and stop on the way out.
    A ``params["after"]`` starts the walk past that cursor."""
    cursor = None
    for _ in range(max_pages):
        query = dict(params, **({"after": cursor} if cursor else {}))
        try:
            response = await client.get(url, params=query)
        except httpx.HTTPError as exc:
            logger.warning("x_data: %s transport failure: %s", what, exc)
            conv.status, conv.stop = ("failed" if not conv.pages else "capped"), "transport"
            return
        conv.calls += 1
        if response.status_code != 200:
            logger.warning(
                "x_data: %s returned %s: %s", what, response.status_code, response.text[:300],
                extra={"failure_kind": "x_data_provider"},
            )
            conv.status = "failed" if not conv.pages else "capped"
            conv.stop = "token_expired" if terminal(response) else f"http_{response.status_code}"
            return
        payload = response.json()
        rows = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            conv.status, conv.stop = ("failed" if not conv.pages else "capped"), "invalid_response"
            return
        conv.pages += 1
        yield [r for r in rows if isinstance(r, dict)]
        paging = payload.get("paging") or {}
        after = (paging.get("cursors") or {}).get("after")
        if not rows or not after or not paging.get("next") or after == cursor:
            conv.stop = "no_cursor"
            return
        cursor = after
    conv.status, conv.stop = "capped", "page_budget"


def _anchor_permalink(db, connection, post_id: str) -> Optional[str]:
    from app.models.x_import import XImportedPost

    return (
        db.query(XImportedPost.permalink)
        .filter(
            XImportedPost.social_connection_id == connection.id,
            XImportedPost.platform_post_id == post_id,
        )
        .scalar()
    )


async def fetch_instagram(client: httpx.AsyncClient, db, connection, post_id: str) -> Conversation:
    from app.services.connectors.instagram_graph import graph_base

    conv = Conversation()
    token = connection.access_token
    if not token:
        conv.status, conv.stop = "failed", "token_expired"
        return conv
    own_id = str(connection.platform_user_id or "")
    permalink = _anchor_permalink(db, connection, post_id)
    base = graph_base(connection)
    db.commit()  # no transaction across the Graph calls
    params = {"fields": IG_FIELDS, "limit": str(PAGE_LIMIT), "access_token": token}
    nested: dict = {"calls": 0, "stop": None}
    async for rows in _pages(client, f"{base}/{post_id}/comments", params, conv, "instagram comments"):
        for raw in rows:
            top = _ig_node(raw, post_id, own_id, permalink)
            if top is None:
                continue
            conv.nodes.append(top)
            replies = raw.get("replies") or {}
            seen: set[str] = set()
            for reply in replies.get("data") or []:
                node = _ig_node(reply, top.id, own_id, permalink) if isinstance(reply, dict) else None
                if node is not None and node.id not in seen:
                    seen.add(node.id)
                    conv.nodes.append(node)
            if _more_replies(replies):
                await _rest_of_replies(
                    client, base, token, top.id, replies, own_id, permalink, conv, seen, nested,
                )
    if nested["stop"] and conv.status == "complete":
        # An answer may sit on a page not read: the post is not covered.
        conv.status, conv.stop = "capped", nested["stop"]
    return conv


def _more_replies(replies: dict) -> bool:
    """Whether a comment's inline ``replies`` page has more behind it."""
    paging = replies.get("paging") or {}
    if paging.get("next"):
        return True
    rows = replies.get("data") or []
    return bool((paging.get("cursors") or {}).get("after")) and len(rows) >= INLINE_REPLIES


async def _rest_of_replies(
    client: httpx.AsyncClient, base: str, token: str, comment_id: str, inline: dict,
    own_id: str, permalink: Optional[str], conv: Conversation, seen: set[str], nested: dict,
) -> None:
    """Read a comment's replies past its inline page into ``conv``; a read that
    fails or runs out of budget sets ``nested["stop"]``."""
    if nested["calls"] >= MAX_REPLY_CALLS:
        nested["stop"] = nested["stop"] or "reply_budget"
        return
    params = {"fields": _IG_COMMENT, "limit": str(PAGE_LIMIT), "access_token": token}
    after = ((inline.get("paging") or {}).get("cursors") or {}).get("after")
    if after:
        params["after"] = after
    sub = Conversation()
    pages = min(MAX_REPLY_PAGES, MAX_REPLY_CALLS - nested["calls"])
    async for rows in _pages(
        client, f"{base}/{comment_id}/replies", params, sub, "instagram comment replies", max_pages=pages,
    ):
        for raw in rows:
            node = _ig_node(raw, comment_id, own_id, permalink)
            if node is not None and node.id not in seen:
                seen.add(node.id)
                conv.nodes.append(node)
    nested["calls"] += sub.calls
    conv.calls += sub.calls
    conv.pages += sub.pages
    if sub.status != "complete":
        # ``token_expired`` stays the code ``platform_run.token_refused`` reads.
        stop = "reply_budget" if sub.stop == "page_budget" else sub.stop
        if nested["stop"] != TOKEN_EXPIRED:
            nested["stop"] = TOKEN_EXPIRED if stop == TOKEN_EXPIRED else (nested["stop"] or stop)
        if stop == TOKEN_EXPIRED:
            nested["calls"] = MAX_REPLY_CALLS  # a dead token answers no other comment


async def fetch_facebook(client: httpx.AsyncClient, connection, post_id: str) -> Conversation:
    from app.services.connectors.meta_oauth import FACEBOOK_GRAPH

    conv = Conversation()
    token = connection.access_token
    if not token:
        conv.status, conv.stop = "failed", "token_expired"
        return conv
    page_id = str(connection.platform_user_id or "")
    params = {
        "fields": FB_FIELDS, "filter": "stream", "order": "reverse_chronological",
        "limit": str(PAGE_LIMIT), "access_token": token,
    }
    async for rows in _pages(client, f"{FACEBOOK_GRAPH}/{post_id}/comments", params, conv, "facebook comments"):
        conv.nodes.extend(n for n in (_fb_node(r, post_id, page_id) for r in rows) if n)
    conv.nodes.reverse()
    return conv


__all__ = ["FB_FIELDS", "IG_FIELDS", "fetch_facebook", "fetch_instagram"]
