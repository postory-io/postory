"""Parsing X API v2 conversation and mention pages into received replies. No I/O.

A conversation page is ``GET /2/tweets/search/recent`` over one conversation
(``received_fetch``): ``data`` holds its posts newest first, ``includes.tweets``
the posts they reply to and ``includes.users`` their authors. A mentions page
(``GET /2/users/:id/mentions``) serves only as a hint of new replies.

Classification, per post on a page:

* the user's own post with a parent → an ANSWER: its parent is answered, and
  the post itself is archived as one of the user's replies (a voice example);
* someone else's post replying to one of the user's → a RECEIVED row, with up
  to four ancestors as context;
* someone else's post replying to someone else → context only.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from app.services import x_connector_read as read
from app.services.x_v2_tweets import (
    Includes,
    posts_of,
    referenced,
    reply_to_dict,
    tweet_to_dict,
)

from .classify import parse_ts
from .page_types import snowflake_time  # noqa: F401 - read through this module too

logger = logging.getLogger(__name__)

#: Ancestors kept on a received row, nearest last.
CONTEXT_DEPTH = 4


@dataclass
class Node:
    """One post on a page, with what classification needs."""

    id: str
    item: dict  # `tweet_to_dict` output
    result: dict  # the raw v2 post
    author_id: Optional[str]
    parent_id: Optional[str]
    parent_user_id: Optional[str]
    conversation_id: Optional[str]
    lang: Optional[str]
    followers: Optional[int]
    verified: bool
    section: Optional[str]
    mine: bool = False


@dataclass
class ConversationPage:
    #: Rows for ``received_store.upsert_received``, uniform keys.
    received: list[dict] = field(default_factory=list)
    #: parent tweet id -> ``(answer id, answered_at)`` for every answer seen.
    answers: dict[str, tuple[str, Optional[datetime]]] = field(default_factory=dict)
    #: The user's own replies, as reply dicts the archive ingests.
    my_replies: list[dict] = field(default_factory=list)
    #: Other people's direct replies to the anchor.
    direct_reply_ids: set[str] = field(default_factory=set)
    #: The user's tweet id -> other people's direct replies to it seen here.
    child_ids: dict[str, set[str]] = field(default_factory=dict)
    tombstoned: list[str] = field(default_factory=list)
    tweet_ids: set[str] = field(default_factory=set)
    next_cursor: Optional[str] = None
    barrier_cursor: Optional[str] = None


def conversation_cursor(payload: dict) -> Optional[str]:
    """The page's next cursor (``meta.next_token``), None at the end."""
    return read.next_cursor(payload)


def _node(tweet: dict, includes: Includes, me_id: str) -> Optional[Node]:
    tweet_id = str(tweet.get("id") or "")
    if not tweet_id:
        return None
    author_id = str(tweet.get("author_id") or "") or None
    author = includes.user(author_id)
    verified = author.get("verified_type")
    return Node(
        id=tweet_id,
        item=tweet_to_dict(tweet, includes),
        result=tweet,
        author_id=author_id,
        parent_id=referenced(tweet, "replied_to"),
        parent_user_id=str(tweet.get("in_reply_to_user_id") or "") or None,
        conversation_id=str(tweet.get("conversation_id") or "") or None,
        lang=tweet.get("lang") or None,
        followers=(author.get("public_metrics") or {}).get("followers_count"),
        verified=bool(verified and verified != "none"),
        section=None,
        mine=bool(author_id) and author_id == str(me_id),
    )


def _page_nodes(payload: dict, includes: Includes, me_id: str) -> list[Node]:
    """The page's posts, then the posts they reply to that X expanded (context) —
    never a quoted post, which belongs to another conversation."""
    nodes: list[Node] = []
    seen: set[str] = set()
    posts = posts_of(payload)
    parents = {referenced(t, "replied_to") for t in posts} - {None}
    for tweet in [*posts, *(t for i, t in includes.tweets.items() if i in parents)]:
        node = _node(tweet, includes, me_id)
        if node is not None and node.id not in seen:
            seen.add(node.id)
            nodes.append(node)
    return nodes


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
    cursor = node.parent_id
    seen: set[str] = set()
    while cursor and cursor in by_id and cursor not in seen and len(chain) < CONTEXT_DEPTH:
        seen.add(cursor)
        ancestor = by_id[cursor]
        chain.append(_summary(ancestor))
        cursor = ancestor.parent_id
    return list(reversed(chain)) or None


def _received_row(node: Node, by_id: dict[str, Node], anchor_id: str) -> dict:
    item = node.item
    parent = by_id.get(node.parent_id or "")
    if parent is not None:
        parent_kind = "reply" if parent.parent_id else "post"
    else:
        parent_kind = "post" if node.parent_id == node.conversation_id else "reply"
    root = by_id.get(node.conversation_id or "")
    if root is not None:
        root_is_mine = root.mine
    else:
        root_is_mine = node.conversation_id in (anchor_id, node.parent_id)
    posted_at = parse_ts(item.get("timestamp")) or snowflake_time(node.id)
    return {
        "platform_post_id": node.id,
        "conversation_id": node.conversation_id,
        "parent_post_id": str(node.parent_id),
        "parent_kind": parent_kind,
        "parent_text": (parent.item.get("text") or None) if parent else None,
        "parent_posted_at": parse_ts(parent.item.get("timestamp")) if parent else None,
        "root_is_mine": bool(root_is_mine),
        "author_id": node.author_id,
        "author_username": item.get("author_username"),
        "author_display_name": item.get("author_display_name"),
        "author_avatar_url": item.get("author_avatar_url"),
        "author_followers": node.followers,
        "author_verified": node.verified,
        "text": item.get("text") or None,
        "lang": node.lang,
        "posted_at": posted_at,
        "likes": int(item.get("likes") or 0),
        "reposts": int(item.get("reposts") or 0),
        "replies": int(item.get("replies") or 0),
        "quotes": int(item.get("quotes") or 0),
        "views": int(item.get("views") or 0),
        "media_type": item.get("media_type") or "TEXT",
        "media_urls": list(item.get("media_urls") or []) or None,
        "is_quote_post": bool(item.get("is_quote_post")),
        "permalink": item.get("permalink"),
        "context": _context(node, by_id),
        "section": node.section,
        "answered_reply_id": None,
        "answered_at": None,
    }


def parse_conversation_page(
    payload: dict, anchor_id: str, me_id: str, *, known: Optional[dict[str, Node]] = None
) -> ConversationPage:
    """Classify one conversation page walked for ``anchor_id`` (a post of the user's).

    ``known`` is the walk's running ``{id: Node}``: a follow-up on page 2 whose
    parent rendered on page 1 still gets its context. It is updated in place.
    """
    anchor_id, me_id = str(anchor_id), str(me_id)
    includes = Includes(payload)
    nodes = _page_nodes(payload or {}, includes, me_id)
    by_id: dict[str, Node] = known if known is not None else {}
    for node in nodes:
        by_id.setdefault(node.id, node)

    page = ConversationPage(next_cursor=conversation_cursor(payload))
    received: dict[str, dict] = {}
    for node in nodes:
        page.tweet_ids.add(node.id)
        if not node.parent_id:
            continue
        if node.mine:
            parent = by_id.get(node.parent_id)
            if parent is None or not parent.mine:
                page.answers.setdefault(
                    node.parent_id,
                    (node.id, parse_ts(node.item.get("timestamp")) or snowflake_time(node.id)),
                )
            reply = reply_to_dict(node.result, includes)
            if parent is not None and not (reply.get("parent") or {}).get("text"):
                reply["parent"] = parent.item
            page.my_replies.append(reply)
            continue
        parent = by_id.get(node.parent_id)
        replies_to_me = (
            node.parent_user_id == me_id
            or node.parent_id == anchor_id
            or (parent is not None and parent.mine)
        )
        if not replies_to_me:
            continue  # someone else's exchange: context only
        row = _received_row(node, by_id, anchor_id)
        if row["posted_at"] is None:
            # `posted_at` is NOT NULL and one page is ONE multi-row INSERT.
            logger.warning(
                "x_data: received reply %s has no timestamp and no snowflake time; skipped",
                node.id,
            )
            continue
        if node.parent_id == anchor_id:
            page.direct_reply_ids.add(node.id)
        page.child_ids.setdefault(node.parent_id, set()).add(node.id)
        received.setdefault(node.id, row)

    for rid, row in received.items():
        answer = page.answers.get(rid)
        if answer is not None:
            row["answered_reply_id"], row["answered_at"] = answer
    page.received = list(received.values())
    return page


@dataclass
class SearchHit:
    id: str
    parent_id: str
    conversation_id: Optional[str]


@dataclass
class SearchPage:
    hits: list[SearchHit] = field(default_factory=list)
    max_id: Optional[int] = None
    next_cursor: Optional[str] = None


def parse_search_page(payload: dict, me_id: str) -> SearchPage:
    """Other people's replies TO the user on one mentions page."""
    me_id = str(me_id)
    page = SearchPage(next_cursor=read.next_cursor(payload))
    for tweet in posts_of(payload):
        tweet_id = str(tweet["id"])
        if not tweet_id.isdigit():
            continue
        page.max_id = max(page.max_id or 0, int(tweet_id))
        parent_id = referenced(tweet, "replied_to")
        if (
            str(tweet.get("author_id") or "") == me_id
            or not parent_id
            or str(tweet.get("in_reply_to_user_id") or "") != me_id
        ):
            continue
        page.hits.append(SearchHit(
            id=tweet_id, parent_id=parent_id,
            conversation_id=str(tweet.get("conversation_id") or "") or None,
        ))
    return page
