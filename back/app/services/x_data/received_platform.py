"""Received replies off X: one conversation per post of the user's.

``received_stream`` runs the anchors (which posts, newest first, the count
delta, the walk cap) for every platform. This module is the non-X half of one
WALK, which ``received_stream._walk_anchor`` delegates here;
Instagram and Facebook Page comments are fetched by ``received_meta``
and land through the same classification:

* **Threads** — ``GET /{post-id}/conversation``: every reply under the post at
  any depth, flattened, oldest first (``reverse=false``, so a parent is read
  before its children), cursor paged, at most :data:`MAX_PAGES` pages a walk.
  A capped walk keeps the cursor and the next update resumes there.
  ``is_reply_owned_by_me`` marks the user's own answers; a reply the user hid
  (``hide_status`` other than not hushed) is not stored. No counts: Meta gives
  insights for the user's own media only, so a stored row carries zeros and
  the read side drops ``metrics`` for Threads (``mcp/received_ops``).
  ``reply_permission`` False (``threads_read_replies`` never granted) skips the
  walk, ``complete``; an OAuth 190/102 fails it.
* **Bluesky** — ``app.bsky.feed.getPostThread`` on the public AppView, no
  auth, :data:`BSKY_DEPTH` levels, one request (the AppView does not page a
  thread). Likes, reposts, replies and quotes; no views. A not-found or
  blocked node is skipped with its subtree. The author feed's ``replyCount``
  can lag, so an update also re-reads its newest posts (:func:`recheck_anchors`).

A received reply is one whose parent is the user's — the post itself, or one
of the user's own answers in it — and whose author is not the user. A parent
the walk did not render (a resumed Threads walk) is the user's when the archive
holds it as one of the user's replies. The user's answers mark their parent
answered (``received_store.mark_answered``); they are not archived here — the
``replies`` stream already does that for both platforms.

The id is the platform's own: a Threads media id, a Bluesky AT-URI. No CID is
stored: answering a Bluesky reply resolves its CID and root from the record at
send time (``bluesky/publish.publish_to_bluesky``).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

import httpx

from .classify import parse_ts

logger = logging.getLogger(__name__)

THREADS_FIELDS = (
    "id,text,username,timestamp,permalink,replied_to,root_post,"
    "is_reply_owned_by_me,hide_status,media_type"
)
#: Conversation pages one Threads walk may read (100 replies each).
MAX_PAGES = 5
PAGE_LIMIT = 100
#: Reply levels one Bluesky thread read renders.
BSKY_DEPTH = 10
#: A Bluesky update re-reads its newest posts' threads (:func:`recheck_anchors`).
RECHECK_POSTS = 3
RECHECK_AGE = timedelta(hours=48)
_VISIBLE = (None, "NOT_HUSHED", "UNHUSHED")
_TERMINAL_OAUTH = (102, 190)
CONTEXT_DEPTH = 4
#: ``x_received_replies`` id columns are String(100).
_ID_MAX = 100
#: The per-walk call counter each platform bumps (``result_json`` details).
CALL = {
    "threads": "threads-conversation", "bluesky": "getPostThread",
    "instagram": "instagram-comments", "facebook": "facebook-comments",
}


@dataclass
class Node:
    id: str
    parent_id: Optional[str]
    mine: bool
    item: dict


@dataclass
class Conversation:
    nodes: list[Node] = field(default_factory=list)
    #: ``complete`` | ``capped`` | ``failed``.
    status: str = "complete"
    stop: Optional[str] = None
    pages: int = 0
    calls: int = 0
    next_cursor: Optional[str] = None


# --------------------------------------------------------------------------- #
# Threads
# --------------------------------------------------------------------------- #
def _threads_node(raw: dict) -> Optional[Node]:
    from .pages_threads import _iso

    node_id = str(raw.get("id") or "")
    parent = str((raw.get("replied_to") or {}).get("id") or "")
    if not node_id or not parent or raw.get("hide_status") not in _VISIBLE:
        return None
    return Node(
        id=node_id, parent_id=parent, mine=bool(raw.get("is_reply_owned_by_me")),
        item={
            "text": raw.get("text"),
            "timestamp": _iso(raw.get("timestamp")),
            "author_username": raw.get("username"),
            "permalink": raw.get("permalink"),
            "media_type": "TEXT" if raw.get("media_type") in (None, "TEXT_POST") else str(raw["media_type"])[:20],
        },
    )


async def fetch_threads(
    client: httpx.AsyncClient, connection, anchor_id: str, start_cursor: Optional[str]
) -> Conversation:
    from app.services.connectors.errors import THREADS_API_BASE, _threads_oauth_error_code

    conv = Conversation()
    if connection.reply_permission is False:
        conv.stop = "reply_permission_missing"
        return conv
    token = connection.access_token
    if not token:
        conv.status, conv.stop = "failed", "token_expired"
        return conv
    cursor = start_cursor
    for _ in range(MAX_PAGES):
        params = {
            "fields": THREADS_FIELDS, "reverse": "false", "limit": str(PAGE_LIMIT),
            "access_token": token,
        }
        if cursor:
            params["after"] = cursor
        try:
            response = await client.get(f"{THREADS_API_BASE}/{anchor_id}/conversation", params=params)
        except httpx.HTTPError as exc:
            logger.warning("x_data: threads conversation %s transport failure: %s", anchor_id, exc)
            conv.status, conv.stop = ("failed" if not conv.pages else "capped"), "transport"
            return conv
        conv.calls += 1
        if response.status_code != 200:
            code = _threads_oauth_error_code(response)
            if code == 10:
                conv.stop = "reply_permission_missing"
                return conv
            logger.warning(
                "x_data: threads conversation %s returned %s: %s",
                anchor_id, response.status_code, response.text[:300],
                extra={"failure_kind": "x_data_provider", "platform": "threads"},
            )
            conv.status = "failed" if not conv.pages else "capped"
            conv.stop = "token_expired" if code in _TERMINAL_OAUTH else f"http_{response.status_code}"
            return conv
        payload = response.json()
        rows = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            conv.status, conv.stop = ("failed" if not conv.pages else "capped"), "invalid_response"
            return conv
        conv.pages += 1
        conv.nodes.extend(n for n in (_threads_node(r) for r in rows if isinstance(r, dict)) if n)
        paging = payload.get("paging") or {}
        after = (paging.get("cursors") or {}).get("after")
        if not rows or not after or not paging.get("next") or after == cursor:
            conv.stop = "no_cursor"
            return conv
        cursor = after
    conv.status, conv.stop, conv.next_cursor = "capped", "page_budget", cursor
    return conv


# --------------------------------------------------------------------------- #
# Bluesky
# --------------------------------------------------------------------------- #
def _bluesky_nodes(thread: dict, own_did: str, out: list[Node]) -> None:
    from app.services.bluesky.feed import _normalize_feed_item

    for child in thread.get("replies") or []:
        if not isinstance(child, dict) or not str(child.get("$type") or "").endswith("threadViewPost"):
            continue
        post = child.get("post") or {}
        author = post.get("author") or {}
        item = _normalize_feed_item({"post": post}, author.get("handle") or author.get("did") or "")
        parent = ((post.get("record") or {}).get("reply") or {}).get("parent") or {}
        if item and item.get("id") and len(item["id"]) <= _ID_MAX and parent.get("uri"):
            item.update({
                "author_username": author.get("handle"),
                "author_display_name": author.get("displayName"),
                "author_avatar_url": author.get("avatar"),
                "author_id": author.get("did"),
            })
            out.append(Node(
                id=item["id"], parent_id=str(parent["uri"]),
                mine=bool(own_did) and author.get("did") == own_did, item=item,
            ))
        _bluesky_nodes(child, own_did, out)


async def fetch_bluesky(client: httpx.AsyncClient, connection, anchor_id: str) -> Conversation:
    from app.services.bluesky.feed import BSKY_PUBLIC_API

    conv = Conversation()
    try:
        response = await client.get(
            f"{BSKY_PUBLIC_API}/xrpc/app.bsky.feed.getPostThread",
            params={"uri": anchor_id, "depth": BSKY_DEPTH, "parentHeight": 0},
        )
    except httpx.HTTPError as exc:
        logger.warning("x_data: bluesky thread %s transport failure: %s", anchor_id, exc)
        conv.status, conv.stop = "failed", "transport"
        return conv
    conv.calls = 1
    if response.status_code != 200:
        logger.warning(
            "x_data: bluesky thread %s returned %s: %s",
            anchor_id, response.status_code, response.text[:300],
            extra={"failure_kind": "x_data_provider", "platform": "bluesky"},
        )
        conv.status, conv.stop = "failed", f"http_{response.status_code}"
        return conv
    thread = (response.json() or {}).get("thread")
    if not isinstance(thread, dict):
        conv.status, conv.stop = "failed", "invalid_response"
        return conv
    conv.pages = 1
    _bluesky_nodes(thread, str(connection.platform_user_id or ""), conv.nodes)
    conv.stop = "thread_read"
    return conv


# --------------------------------------------------------------------------- #
# Classification — the platform-free half
# --------------------------------------------------------------------------- #
@dataclass
class Classified:
    received: list[dict] = field(default_factory=list)
    #: ``{received id: (answer id, answered at)}``.
    answers: dict = field(default_factory=dict)
    direct_ids: set[str] = field(default_factory=set)


def _summary(node: Node) -> dict:
    return {
        "id": node.id,
        "author_username": node.item.get("author_username"),
        "text": node.item.get("text") or None,
        "is_mine": node.mine,
        "posted_at": node.item.get("timestamp") or None,
    }


def _context(node: Node, by_id: dict[str, Node]) -> Optional[list[dict]]:
    chain: list[dict] = []
    cursor, seen = node.parent_id, set()
    while cursor and cursor in by_id and cursor not in seen and len(chain) < CONTEXT_DEPTH:
        seen.add(cursor)
        chain.append(_summary(by_id[cursor]))
        cursor = by_id[cursor].parent_id
    return list(reversed(chain)) or None


def classify(
    nodes: list[Node], anchor: Node, *, archived_mine: dict[str, dict]
) -> Classified:
    """Split one walked conversation into received rows and the user's answers.

    ``anchor`` is the user's post (its text from the archive); ``archived_mine``
    is ``{id: {text, timestamp}}`` for parents the walk did not render that the
    archive holds as the user's own replies.
    """
    by_id: dict[str, Node] = {anchor.id: anchor}
    for node in nodes:
        by_id.setdefault(node.id, node)
    for pid, item in archived_mine.items():
        by_id.setdefault(pid, Node(id=pid, parent_id=None, mine=True, item=item))
    out = Classified()
    for node in nodes:
        parent = by_id.get(node.parent_id or "")
        if node.mine:
            if parent is not None and not parent.mine:
                out.answers.setdefault(parent.id, (node.id, parse_ts(node.item.get("timestamp"))))
            continue
        if parent is None or not parent.mine:
            continue
        if parent.id == anchor.id:
            out.direct_ids.add(node.id)
        posted_at = parse_ts(node.item.get("timestamp"))
        if posted_at is None:
            continue
        item = node.item
        out.received.append({
            "platform_post_id": node.id,
            "conversation_id": anchor.id,
            "parent_post_id": parent.id,
            "parent_kind": "post" if parent.id == anchor.id else "reply",
            "parent_text": parent.item.get("text") or None,
            "parent_posted_at": parse_ts(parent.item.get("timestamp")),
            "root_is_mine": True,
            "author_id": item.get("author_id"),
            "author_username": item.get("author_username"),
            "author_display_name": item.get("author_display_name"),
            "author_avatar_url": item.get("author_avatar_url"),
            "author_followers": None,
            "author_verified": False,
            "text": item.get("text") or None,
            "lang": None,
            "posted_at": posted_at,
            **{k: int(item.get(k) or 0) for k in ("likes", "reposts", "replies", "quotes", "views")},
            "media_type": item.get("media_type") or "TEXT",
            "media_urls": list(item.get("media_urls") or []) or None,
            "is_quote_post": bool(item.get("is_quote_post")),
            "permalink": item.get("permalink"),
            "context": _context(node, by_id),
            "section": None,
            "answered_reply_id": None,
            "answered_at": None,
        })
    return out


# --------------------------------------------------------------------------- #
# The walk — what ``received_stream._walk_anchor`` delegates here
# --------------------------------------------------------------------------- #
async def fetch_conversation(
    client: httpx.AsyncClient, db, connection, post_id: str, start_cursor: Optional[str] = None,
) -> Conversation:
    """One post's conversation off its network (never X): the walk's fetch, and
    the chat's live read of one post (``received_live``)."""
    platform = connection.platform
    if platform == "threads":
        return await fetch_threads(client, connection, post_id, start_cursor)
    if platform == "instagram":
        from .received_meta import fetch_instagram

        return await fetch_instagram(client, db, connection, post_id)
    if platform == "facebook":
        from .received_meta import fetch_facebook

        return await fetch_facebook(client, connection, post_id)
    return await fetch_bluesky(client, connection, post_id)


def recheck_anchors(walk, seen: list, *, now: datetime) -> list:
    """The user's newest posts an update walks whatever their count says (Bluesky).

    The AppView's author feed can lag a new comment's ``replyCount`` (a
    comment 85 s old read 0, the refresh walked nothing and the chat answered "no
    comments" for an hour). So a Bluesky update also walks up to
    :data:`RECHECK_POSTS` of the posts on its anchor page posted in the last
    :data:`RECHECK_AGE` that this run has not walked yet — one free public
    ``getPostThread`` each, inside the update's walk cap. Other networks: none.
    """
    if walk.connection.platform != "bluesky":
        return []
    floor = now - RECHECK_AGE
    fresh = sorted(
        (s for s in seen if s.kind == "post" and s.tweet_posted_at and s.tweet_posted_at >= floor),
        key=lambda s: s.tweet_posted_at, reverse=True,
    )
    out: dict = {}
    for item in fresh:
        state = walk.anchors.get(item.tweet_id)
        if state is not None and state.tweet_id not in walk.walks:
            out.setdefault(state.tweet_id, state)
        if len(out) >= RECHECK_POSTS:
            break
    return list(out.values())


def _anchor_node(db, connection, tweet_id: str) -> Node:
    from app.models.x_import import XImportedPost

    row = (
        db.query(XImportedPost.text, XImportedPost.posted_at)
        .filter(
            XImportedPost.social_connection_id == connection.id,
            XImportedPost.platform_post_id == tweet_id,
        )
        .first()
    )
    item = {"text": row[0] if row else None, "timestamp": row[1].isoformat() if row and row[1] else None}
    item["author_username"] = connection.platform_username
    return Node(id=tweet_id, parent_id=None, mine=True, item=item)


def _archived_mine(db, connection, ids: set[str]) -> dict[str, dict]:
    from app.models.x_import import XImportedReply

    if not ids:
        return {}
    rows = (
        db.query(XImportedReply.platform_post_id, XImportedReply.text, XImportedReply.posted_at)
        .filter(
            XImportedReply.social_connection_id == connection.id,
            XImportedReply.platform_post_id.in_(sorted(ids)),
        )
        .all()
    )
    return {
        str(pid): {
            "text": text, "timestamp": posted.isoformat() if posted else None,
            "author_username": connection.platform_username,
        }
        for pid, text, posted in rows
    }


async def walk_anchor(walk, state, *, from_head: bool = False) -> None:
    """Walk one post's conversation, store what it holds, land the anchor."""
    from . import received_store
    from .received_stream import land_walk

    db, connection = walk.db, walk.connection
    platform = connection.platform
    start = None if (from_head or platform != "threads") else state.resume_cursor
    walk.counts["walked"] += 1
    conv = await fetch_conversation(walk.client, db, connection, state.tweet_id, start)
    key = CALL.get(platform, platform)
    walk.calls[key] = walk.calls.get(key, 0) + conv.calls
    walk.outcome.pages += conv.pages
    found: set[str] = set()
    new: set[str] = set()
    if conv.pages:
        walk.progress(pages_received_replies=conv.pages)
    if conv.nodes:
        rendered = {n.id for n in conv.nodes} | {state.tweet_id}
        unknown = {n.parent_id for n in conv.nodes if n.parent_id and n.parent_id not in rendered}
        parts = classify(
            conv.nodes, _anchor_node(db, connection, state.tweet_id),
            archived_mine=_archived_mine(db, connection, unknown),
        )
        inserted = received_store.upsert_received(db, connection, walk.run.id, parts.received)
        received_store.mark_answered(db, connection, walk.run.id, parts.answers)
        walk.outcome.new_rows += len(inserted)
        walk.outcome.seen += len(parts.received)
        walk.progress(new_received_replies=len(inserted))
        found, new = parts.direct_ids, parts.direct_ids & inserted
    if conv.status == "complete" and state.observed is not None and len(found) > state.observed:
        # The whole thread was read and holds more direct replies than the
        # count the anchor last saw (an older post's count is refreshed by
        # nothing): the anchor says what the walk saw, so `post.observed_replies`
        # is never below `stored_replies` after a full walk.
        state.observed = len(found)
    land_walk(
        walk, state, status=conv.status, stop=conv.stop, found=len(found), new=len(new),
        resume_cursor=conv.next_cursor, start_cursor=start, child_ids={},
    )


__all__ = [
    "classify", "fetch_bluesky", "fetch_conversation", "fetch_threads", "recheck_anchors", "walk_anchor",
]
