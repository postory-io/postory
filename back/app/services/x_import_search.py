"""Text search over one user's account archive — posts, replies, replied-to posts.

(the account-data plan, «…»):
the archive is searched by its words, not by vectors.

**The match** is ``x_data.content.text_match_clause`` — THE archive filter the
Data page and ``list_posts(q=…)`` share (case-insensitive, anchored at a word
start, so "AI" does not match "email") — applied per query word. A row matches
when any word does; rows rank by a score — how many distinct words they match,
plus 2 when the whole phrase matches — then newest first. ``matched_words`` on
each item is the count of distinct query words matched (never the phrase
bonus), the number a merged search ranks several accounts by.

The corpus is already scoped to the caller's own connections (``conn_ids``),
so a sequential scan over a few thousand rows is cheap. Sync functions; the
tool layer runs them in a worker thread.
"""

from __future__ import annotations

import re

from sqlalchemy import case, or_
from sqlalchemy.orm import Session

from app.models.x_import import XImportedPost, XImportedReply
from app.services.x_data.content import decoded_text, text_match_clause
from app.services.x_import_items import _items
from app.services.x_import_service import _content_base_dict, _reply_dict

PARENT_REPLY_CAP = 10
#: At most this many distinct words of a query are matched.
MAX_WORDS = 8
_WORD = re.compile(r"[#@$]?\w[\w'’-]*", re.UNICODE)


def query_words(query: str) -> list[str]:
    """The distinct words of ``query`` worth matching, in order (``MAX_WORDS``)."""
    seen: dict[str, None] = {}
    for word in _WORD.findall(query or ""):
        key = word.lower()
        if len(word) >= 2 and key not in seen:
            seen[key] = None
        if len(seen) >= MAX_WORDS:
            break
    return list(seen) or ([query.strip()] if (query or "").strip() else [])


def _score(column_model, query: str):
    """``(match filter, words matched, score)`` for ``query`` over ``column_model.text``.

    ``words matched`` counts the distinct query words the text holds; ``score``
    adds 2 when the whole phrase matches too — the rank, never shown.
    """
    words = query_words(query)
    clauses = [text_match_clause(column_model, word) for word in words]
    matched = case((clauses[0], 1), else_=0)
    for clause in clauses[1:]:
        matched = matched + case((clause, 1), else_=0)
    score = matched
    if len(words) > 1:
        score = matched + case((text_match_clause(column_model, query), 2), else_=0)
    return or_(*clauses), matched, score


def _period(query, model, since, until):
    if since is not None:
        query = query.filter(model.posted_at >= since)
    if until is not None:
        query = query.filter(model.posted_at <= until)
    return query


def _ranked(db, model, serialize, conn_ids, query, *, since, until, limit, handles, extra=()):
    if not conn_ids or not (query or "").strip():
        return []
    match, matched, score = _score(model, query)
    rows = (
        _period(
            db.query(model, matched.label("matched")).filter(
                model.social_connection_id.in_(conn_ids), model.text.isnot(None), match, *extra,
            ),
            model, since, until,
        )
        .order_by(score.desc(), model.posted_at.desc().nulls_last(), model.platform_post_id.desc())
        .limit(limit)
        .all()
    )
    hits = [row for row, _ in rows]
    return [
        {**item, "matched_words": int(matched)}
        for item, (_, matched) in zip(_items(db, hits, serialize, handles), rows)
    ]


def search_posts(
    db: Session, conn_ids, query: str, *, since=None, until=None, limit=10, handles=None,
) -> list[dict]:
    """The user's posts whose text matches ``query``, best match first."""
    return _ranked(
        db, XImportedPost, _content_base_dict, conn_ids, query,
        since=since, until=until, limit=limit, handles=handles,
    )


def search_replies(
    db: Session, conn_ids, query: str, *, since=None, until=None, limit=10, handles=None,
) -> list[dict]:
    """The user's own replies whose text matches ``query``, with parent context."""
    return _ranked(
        db, XImportedReply, _reply_dict, conn_ids, query,
        since=since, until=until, limit=limit, handles=handles,
    )


class _Parent:
    """``text_match_clause`` reads ``model.text``: the reply's PARENT text here."""

    text = XImportedReply.parent_text


def search_replies_by_parent(
    db: Session, conn_ids, query: str, *, since=None, until=None, limit_parents=5,
    handles=None,
) -> list[dict]:
    """Posts the user replied to whose text matches ``query``, each with the
    user's replies to it, best match first.

    One row per parent (``DISTINCT ON parent_post_id``) so one much-replied
    parent cannot crowd out the others.
    """
    # In-function: the listings module imports this one.
    from app.services.x_import_mcp import list_replies

    if not conn_ids or not (query or "").strip():
        return []
    match, matched, score = _score(_Parent, query)
    best = _period(
        db.query(
            XImportedReply.parent_post_id,
            XImportedReply.parent_text,
            XImportedReply.parent_author_username,
            XImportedReply.parent_author_display_name,
            XImportedReply.parent_posted_at,
            matched.label("matched"),
            score.label("score"),
            XImportedReply.posted_at.label("replied_at"),
        ).filter(
            XImportedReply.social_connection_id.in_(conn_ids),
            XImportedReply.parent_text.isnot(None),
            match,
        ),
        XImportedReply, since, until,
    ).distinct(XImportedReply.parent_post_id).order_by(
        XImportedReply.parent_post_id, score.desc(), XImportedReply.posted_at.desc().nulls_last(),
    ).subquery()
    parents = (
        db.query(best)
        .order_by(best.c.score.desc(), best.c.replied_at.desc().nulls_last())
        .limit(limit_parents)
        .all()
    )
    out = []
    for row in parents:
        # COUNT plus LIMIT per parent: bounded hydration even for a parent with
        # years of replies; `list_replies`' keyset continues the rest.
        page = list_replies(
            db, conn_ids, since=since, until=until, handles=handles,
            parent_post_id=row.parent_post_id, limit=PARENT_REPLY_CAP, include_total=True,
        )
        for item in page["items"]:
            item.pop("parent", None)
        out.append({
            "parent": {
                "id": row.parent_post_id,
                "text": decoded_text(row.parent_text),
                "author_username": row.parent_author_username,
                "author_display_name": row.parent_author_display_name,
                "timestamp": row.parent_posted_at.isoformat() if row.parent_posted_at else None,
            },
            "matched_words": int(row.matched),
            "replies": page["items"],
            "replies_total": page["total"],
            "replies_truncated": page["has_more"],
        })
    return out


__all__ = [
    "PARENT_REPLY_CAP", "query_words", "search_posts", "search_replies", "search_replies_by_parent",
]
