"""Reading received replies: the Data page feed, the MCP listing, the drafting input.

Never calls X. Every row here is third-party content shown to the account owner
only.

**Answered** has two sources and both count: ``answered_reply_id`` (the walk
saw the user's answer inside the thread), OR an archived reply of the user's
whose ``parent_post_id`` is this row — an answer the user posted after the last
walk and that a posts/replies import has since archived.

Keyset order is ``posted_at DESC, platform_post_id DESC``. ``posted_at`` is
never NULL here (the snowflake time backs a missing timestamp), so only the
dated branch of ``content.before_clause`` is ever used.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Iterable, Optional

from sqlalchemy import and_, exists, func, select
from sqlalchemy.orm import Session

from app.models.x_import import XImportedPost, XImportedReply
from app.models.x_received_reply import XReceivedReply, XReplyAnchor

from .content import before_clause, decoded_text, live_urls, text_match_clause
from .received_filters import answer_filter, received_query as _received_query

#: X's conversationSection tiers that mean "probable spam".
LOW_QUALITY_SECTIONS = ("LowQuality", "AbusiveQuality")

#: X handles are 1-15 of ``[A-Za-z0-9_]`` — the leading run X prepends to every
#: reply (``front/src/components/connectors/data/receivedReplyText.ts``).
_LEADING_MENTIONS = re.compile(r"^(?:@[A-Za-z0-9_]{1,15}\s+)+")


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value else None


def _answered_in_archive(connection_id):
    """``EXISTS`` an archived reply of the user's to this received reply."""
    return exists().where(
        XImportedReply.social_connection_id == connection_id,
        XImportedReply.parent_post_id == XReceivedReply.platform_post_id,
    )


def unanswered_clause(connection_id):
    return and_(
        XReceivedReply.answered_reply_id.is_(None),
        ~_answered_in_archive(connection_id),
    )


def low_quality(row) -> bool:
    return (row.section or "") in LOW_QUALITY_SECTIONS


# --------------------------------------------------------------------------- #
# What a received reply is EMBEDDED as
# --------------------------------------------------------------------------- #
def strip_leading_mentions(text: Optional[str]) -> str:
    """Drop the ``@mention`` run X prepends to a reply, never one the author wrote.

    The Python half of ``receivedReplyText.ts``: only the LEADING run is ever
    touched, and a text that is nothing but mentions is returned whole. That
    file checks the run for a KNOWN handle (the account's own, or the author the
    reply answers); a received-reply row carries neither — the handle in the run
    is X's own auto-mention of the user being replied to, by construction — so
    this is the file's no-handle branch (``parentQuoteDisplayText``): strip the
    run whenever real text follows it.
    """
    body = text or ""
    run = _LEADING_MENTIONS.match(body)
    if not run:
        return body.strip()
    # Matched on the RAW text, not a stripped copy: the run only matches a
    # handle that is followed by whitespace, so stripping first would leave the
    # last handle of a mentions-only text behind. Same as the .ts file.
    rest = body[run.end():].strip()
    return rest or body.strip()


# --------------------------------------------------------------------------- #
# Answers
# --------------------------------------------------------------------------- #
def platform_of(row) -> Optional[str]:
    """The network a stored row (a received reply, an archived post or reply)
    came from: its connection's platform, as the registry names it.

    Read off the connection, never the row's link or id: an Instagram comment
    carries its post's instagram.com link and a Facebook one a facebook.com
    link, and a Graph id looks like an X status id. Cached per session (a
    connection's platform never changes), so a page of rows costs one lookup.
    None when the row is not in a session or its connection is gone.
    """
    from sqlalchemy.orm import object_session

    from app.models.social_connection import SocialConnection

    connection_id = getattr(row, "social_connection_id", None)
    session = object_session(row)
    if session is None or connection_id is None:
        return None
    cache = session.info.setdefault("x_data_connection_platforms", {})
    if connection_id not in cache:
        stored = (
            session.query(SocialConnection.platform)
            .filter(SocialConnection.id == connection_id)
            .scalar()
        )
        cache[connection_id] = _registry_id(stored)
    return cache[connection_id]


def _registry_id(platform: Optional[str]) -> Optional[str]:
    """``platform``'s registry id: itself, or the network an alias names ("twitter")."""
    from app.services.networks.registry import PROVIDERS

    if not platform:
        return None
    if platform in PROVIDERS:
        return platform
    return next((p.platform for p in PROVIDERS.values() if platform in p.aliases), platform)


def status_url(post_id, platform: Optional[str]) -> Optional[str]:
    """The public link to a post or comment we hold only the id of, or None.

    The network's own (``NetworkProvider.post_url``): X builds one from any
    status id and Bluesky from the AT-URI; a Threads, Instagram or Facebook id
    is not its URL, so it has none — never a link to another network.
    """
    from app.services.networks.registry import PROVIDERS

    text = str(post_id or "")
    provider = PROVIDERS.get(platform or "")
    if not text or provider is None:
        return None
    return provider.post_url(text)


def parent_links(db: Session, connection_id, rows: Iterable) -> dict[str, str]:
    """``{parent id: its stored permalink}`` for one page — one query a table.

    A received reply answers one of the user's posts or replies: the archive
    holds its link as the network sent it (an Instagram media permalink, a
    Facebook ``permalink_url``), which is the only link a network whose ids are
    not URLs has.
    """
    ids = sorted({str(r.parent_post_id) for r in rows if r.parent_post_id})
    if not ids:
        return {}
    out: dict[str, str] = {}
    for model in (XImportedReply, XImportedPost):
        for post_id, permalink in (
            db.query(model.platform_post_id, model.permalink)
            .filter(model.social_connection_id == connection_id, model.platform_post_id.in_(ids))
            .all()
        ):
            if permalink:
                out[str(post_id)] = permalink
    return out


def _metrics(row) -> dict:
    """The five public counts, one shape for a received reply and an answer."""
    return {
        "likes": row.likes, "reposts": row.reposts, "replies": row.replies,
        "quotes": row.quotes, "views": row.views,
    }


def answers_for(db: Session, connection_id, rows: Iterable) -> dict[str, dict]:
    """``{received platform_post_id: my_answer}`` for one page — one query.

    The earliest archived answer wins and carries its ``metrics`` (the same
    five counts as the received reply's own); a walk-seen answer id with no
    archived row yet still yields ``{id, permalink}`` so "answered" is never
    lost — with no ``metrics`` key, since nothing was measured.
    """
    rows = list(rows)
    if not rows:
        return {}
    ids = [r.platform_post_id for r in rows]
    answer_ids = [r.answered_reply_id for r in rows if r.answered_reply_id]
    archived = (
        db.query(XImportedReply)
        .filter(
            XImportedReply.social_connection_id == connection_id,
            (XImportedReply.parent_post_id.in_(ids))
            | (XImportedReply.platform_post_id.in_(answer_ids or ["-"])),
        )
        .order_by(XImportedReply.posted_at.asc().nulls_last())
        .all()
    )
    by_id = {a.platform_post_id: a for a in archived}
    by_parent: dict[str, XImportedReply] = {}
    for answer in archived:
        by_parent.setdefault(answer.parent_post_id, answer)
    out: dict[str, dict] = {}
    for row in rows:
        answer = by_id.get(row.answered_reply_id or "") or by_parent.get(row.platform_post_id)
        if answer is not None:
            out[row.platform_post_id] = {
                "id": answer.platform_post_id,
                "text": decoded_text(answer.text),
                "posted_at": _iso(answer.posted_at),
                "permalink": answer.permalink,
                "metrics": _metrics(answer),
            }
        elif row.answered_reply_id:
            out[row.platform_post_id] = {
                "id": row.answered_reply_id,
                "text": None,
                "posted_at": _iso(row.answered_at),
                "permalink": status_url(row.answered_reply_id, platform_of(row)),
            }
    return out


# --------------------------------------------------------------------------- #
# Serialiser — the Data page's item; MCP adds thread fields on top
# --------------------------------------------------------------------------- #
def serialize_received(row, answer: Optional[dict], parent_link: Optional[str] = None) -> dict:
    """One received reply. ``timestamp`` duplicates ``posted_at`` on purpose: it
    is the key every archive item's keyset cursor is read from. ``parent_link``
    is the parent's stored permalink (``parent_links``), else its network builds
    one from the id or there is none."""
    posted = _iso(row.posted_at)
    platform = platform_of(row)
    return {
        "id": row.platform_post_id,
        "text": decoded_text(row.text),
        "permalink": row.permalink or status_url(row.platform_post_id, platform),
        "posted_at": posted,
        "timestamp": posted,
        "lang": row.lang,
        "author": {
            "id": row.author_id,
            "username": row.author_username,
            "display_name": row.author_display_name,
            "avatar_url": row.author_avatar_url,
            "followers": row.author_followers,
            "verified": bool(row.author_verified),
        },
        "metrics": _metrics(row),
        "media_type": row.media_type,
        "media_urls": live_urls(row.media_urls, getattr(row, "social_connection_id", None)),
        "in_reply_to": {
            "id": row.parent_post_id,
            "kind": row.parent_kind,
            "text": decoded_text(row.parent_text),
            "posted_at": _iso(row.parent_posted_at),
            "permalink": parent_link or status_url(row.parent_post_id, platform),
        },
        "conversation_id": row.conversation_id,
        "answered": answer is not None,
        "my_answer": answer,
        "low_quality": low_quality(row),
        "unavailable": row.unavailable_at is not None,
    }


# --------------------------------------------------------------------------- #
# Coverage and the Data page feed
# --------------------------------------------------------------------------- #
def answered_filter(connection_id, answered: Optional[bool]):
    """The Data page's All / Answered / Unanswered filter — the same rule
    ``list_received`` uses (``unanswered_clause``), or ``None`` for All."""
    if answered is None:
        return None
    unanswered = unanswered_clause(connection_id)
    return ~unanswered if answered else unanswered


def _filters(connection_id, q: Optional[str], answered: Optional[bool], answer: Optional[str]):
    """The page's text, answered and ``answer`` filters — shared by the feed and
    its coverage so the two can never disagree."""
    clauses = (
        text_match_clause(XReceivedReply, q),
        answered_filter(connection_id, answered),
        answer_filter(connection_id, answer),
    )
    return [c for c in clauses if c is not None]


def coverage(
    db: Session, connection_id, *, query: Optional[str] = None,
    answered: Optional[bool] = None, answer: Optional[str] = None,
) -> dict:
    """``{total, oldest_at, newest_at}`` — ``StreamCoverage``'s shape, narrowed
    by the same filters as the page beside it."""
    aggregate = db.query(
        func.count(XReceivedReply.id),
        func.min(XReceivedReply.posted_at),
        func.max(XReceivedReply.posted_at),
    ).filter(
        XReceivedReply.social_connection_id == connection_id,
        *_filters(connection_id, query, answered, answer),
    )
    total, oldest, newest = aggregate.one()
    return {"total": total or 0, "oldest_at": oldest, "newest_at": newest}


def totals_for_connections(db: Session, connection_ids) -> dict:
    """``{connection_id: count}`` — one grouped COUNT for several accounts."""
    ids = list(connection_ids or [])
    if not ids:
        return {}
    rows = (
        db.query(XReceivedReply.social_connection_id, func.count(XReceivedReply.id))
        .filter(XReceivedReply.social_connection_id.in_(ids))
        .group_by(XReceivedReply.social_connection_id)
        .all()
    )
    return {cid: int(n or 0) for cid, n in rows}


def _page(query, limit: int, before_posted_at, before_id):
    keyset = before_clause(XReceivedReply, before_posted_at=before_posted_at, before_id=before_id)
    if keyset is not None:
        query = query.filter(keyset)
    rows = (
        query.order_by(XReceivedReply.posted_at.desc(), XReceivedReply.platform_post_id.desc())
        .limit(limit + 1)
        .all()
    )
    return rows[:limit], len(rows) > limit


def list_content(
    db: Session, connection_id, *, limit: int = 50, before_posted_at=None,
    before_id: Optional[str] = None, q: Optional[str] = None,
    answered: Optional[bool] = None, answer: Optional[str] = None,
) -> dict:
    """``GET /data/content?stream=received_replies`` — ``XDataContentPage``'s shape.

    ``answered`` True/False keeps only answered/unanswered rows; ``answer``
    (``failed``) keeps rows whose shown answer failed to send. Filters apply to
    the base query, so the keyset cursor walks the filtered set."""
    query = (
        db.query(XReceivedReply)
        .filter(
            XReceivedReply.social_connection_id == connection_id,
            *_filters(connection_id, q, answered, answer),
        )
    )
    rows, has_more = _page(query, limit, before_posted_at, before_id)
    answers = answers_for(db, connection_id, rows)
    links = parent_links(db, connection_id, rows)
    return {
        "items": [
            serialize_received(r, answers.get(r.platform_post_id), links.get(str(r.parent_post_id)))
            for r in rows
        ],
        "has_more": has_more,
        "coverage": coverage(db, connection_id, query=q, answered=answered, answer=answer),
    }


def list_received(
    db: Session, connection_id, *, unanswered_only: bool = True, since=None, until=None,
    post_id: Optional[str] = None, run_id=None, include_low_quality: bool = False,
    under_my_posts_only: bool = False, limit: int = 20, before_posted_at=None,
    before_id: Optional[str] = None,
    q: Optional[str] = None, author: Optional[str] = None, reply_id: Optional[str] = None,
) -> tuple[list, dict[str, dict], bool]:
    """The MCP listing: ``(rows, answers, has_more)`` with its filters applied."""
    query = _received_query(
        db, connection_id, unanswered_only=unanswered_only, since=since, until=until,
        post_id=post_id, run_id=run_id, include_low_quality=include_low_quality,
        under_my_posts_only=under_my_posts_only, q=q, author=author, reply_id=reply_id,
    )
    rows, has_more = _page(query, limit, before_posted_at, before_id)
    return rows, answers_for(db, connection_id, rows), has_more


def count_received(
    db: Session, connection_id, *, unanswered_only: bool = True, since=None, until=None,
    post_id: Optional[str] = None, run_id=None, include_low_quality: bool = False,
    under_my_posts_only: bool = False, q: Optional[str] = None,
    author: Optional[str] = None, reply_id: Optional[str] = None,
) -> int:
    """How many rows ``list_received`` would page through under the same filters.

    The cursor and the limit are not filters: the same filters give the same
    number on every page, which is what lets an agent say "43, showing 5".
    """
    query = _received_query(
        db, connection_id, unanswered_only=unanswered_only, since=since, until=until,
        post_id=post_id, run_id=run_id, include_low_quality=include_low_quality,
        under_my_posts_only=under_my_posts_only, q=q, author=author, reply_id=reply_id,
    )
    return int(query.with_entities(func.count(XReceivedReply.id)).scalar() or 0)


def rows_by_ids(db: Session, connection_id, ids: Iterable[str]) -> list:
    wanted = [str(i) for i in ids if i]
    if not wanted:
        return []
    return (
        db.query(XReceivedReply)
        .filter(
            XReceivedReply.social_connection_id == connection_id,
            XReceivedReply.platform_post_id.in_(wanted),
        )
        .all()
    )


def owned_tweet_ids(db: Session, connection_id, ids: Iterable[str]) -> set[str]:
    """Which of ``ids`` are tweets of THIS account, by any evidence we hold.

    The ownership gate on a targeted received-replies fetch
    (``mcp/import_ops.run_preflight``): a run may only be pointed at a post or
    reply that is the user's own. Four sources, because a user can name a post
    Postory has met in any of them — an archived post, an archived reply of
    theirs, an anchor a walk created, or the parent of a reply somebody left.
    Anything else is refused rather than fetched.
    """
    wanted = sorted({str(i) for i in ids if i})
    if not wanted:
        return set()
    found: set[str] = set()
    for column, model in (
        (XImportedPost.platform_post_id, XImportedPost),
        (XImportedReply.platform_post_id, XImportedReply),
        (XReplyAnchor.tweet_id, XReplyAnchor),
        (XReceivedReply.parent_post_id, XReceivedReply),
    ):
        rows = db.execute(
            select(column).where(
                model.social_connection_id == connection_id, column.in_(wanted)
            ).distinct()
        ).scalars().all()
        found |= {str(value) for value in rows if value}
    return found


def newest_own_replies(db: Session, connection_id, *, limit: int) -> list[dict]:
    """The voice fallback: the user's newest replies to OTHER people, with text."""
    rows = db.execute(
        select(XImportedReply)
        .where(
            XImportedReply.social_connection_id == connection_id,
            XImportedReply.text.is_not(None),
            XImportedReply.is_self_thread.is_(False),
        )
        .order_by(XImportedReply.posted_at.desc().nulls_last())
        .limit(limit)
    ).scalars().all()
    return [
        {
            "reply_id": r.platform_post_id,
            "my_reply": decoded_text(r.text),
            "parent_post": decoded_text(r.parent_text),
            "parent_author": r.parent_author_display_name or r.parent_author_username,
            "permalink": r.permalink,
            "posted_at": _iso(r.posted_at),
        }
        for r in rows
    ]
