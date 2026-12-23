"""The Data page's keyset feed — one stream of one account's archive.

Split out of ``read.py`` when the free-text search pushed that file
past the 500-line cap. The seam is the one ``read.py``'s own docstring already
draws between its three surfaces: this is ``list_content`` and everything only
it needs — the row serialisers, the text filter, and the per-stream coverage
aggregate that has to agree with the filter.

``read`` re-exports every public name here, so ``read.list_content``,
``read.serialize_post`` and the ``x_data`` package façade are all unchanged.
"""

from __future__ import annotations

import html
from typing import Optional
from uuid import UUID

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from .classify import MODELS as _MODELS
from .pages_bluesky import legacy_video_links
from .placeholders import is_stub
from .threads_media import live_urls


# --------------------------------------------------------------------------- #
# Item serialisers
# --------------------------------------------------------------------------- #
def decoded_text(value: Optional[str]) -> Optional[str]:
    """Stored X text with its HTML entities decoded.

    X's API escapes ``&``, ``<`` and ``>`` in tweet text (``&amp;``, ``&lt;``,
    ``&gt;``) and the archive stores what the provider sent. Every reader wants
    the characters the user typed, so the serialisers decode on the way out —
    idempotent on text with no entities, and the stored row stays untouched.
    """
    return html.unescape(value) if value else value


def _conn(row):
    return getattr(row, "social_connection_id", None)


def serialize_post(row) -> dict:
    """One archive row as the item shape every reader shares.

    ``provisional`` appears ONLY when it is true: it is Postory's own
    write-back of a post we just published, so its metrics are zeros, its
    vectors are still missing and its media links are our R2 URLs rather than
    X's — until the next import upgrades the row from the provider. Absent on
    every ordinary row, so no existing consumer sees a new key. A legacy stub
    (``placeholders``) holds zeros nobody read either: ``metrics_available: false``.
    """
    media_urls = live_urls(row.media_urls, _conn(row))
    video_urls = live_urls(row.video_urls, _conn(row))
    media_urls, video_urls = legacy_video_links(row.media_type, media_urls, video_urls)
    item = {
        "id": row.platform_post_id,
        "text": decoded_text(row.text),
        "timestamp": row.posted_at.isoformat() if row.posted_at else None,
        "permalink": row.permalink,
        "media_type": row.media_type,
        # An expired Threads link is dropped, never served dead (`threads_media`).
        "media_urls": media_urls,
        "video_urls": video_urls,
        "views": row.views,
        "likes": row.likes,
        "replies": row.replies,
        "reposts": row.reposts,
        "quotes": row.quotes,
        "is_reply": False,
        "is_quote_post": row.is_quote_post,
        "parent": None,
    }
    if getattr(row, "provisional", False):
        item["provisional"] = True
    elif is_stub(row):
        item["metrics_available"] = False
    return item


def _parent_link(row):
    """The parent's public link, built by the row's own network
    (``received_read.status_url``): X from any status id, Bluesky from the
    AT-URI; a Threads, Instagram or Facebook id is not its URL, so none."""
    # Lazy: `received_read` imports this module.
    from .received_read import platform_of, status_url

    pid = row.parent_post_id
    if not pid:
        return None
    return status_url(pid, platform_of(row))


def serialize_reply(row) -> dict:
    item = serialize_post(row)
    item["is_reply"] = True
    item["is_nested"] = row.is_nested
    item["is_self_thread"] = row.is_self_thread
    item["parent"] = {
        "id": row.parent_post_id,
        "text": decoded_text(row.parent_text),
        "timestamp": row.parent_posted_at.isoformat() if row.parent_posted_at else None,
        "permalink": _parent_link(row),
        "author_username": row.parent_author_username,
        "author_display_name": row.parent_author_display_name,
        "author_avatar_url": row.parent_author_avatar_url,
    }
    return item


_SERIALIZERS = {"posts": serialize_post, "replies": serialize_reply}


#: `%` and `_` are LIKE wildcards; a user typing either means the character.
_LIKE_ESCAPE = "\\"


def _regex_literal(needle: str) -> str:
    """``needle`` as a Postgres ARE literal: every non-word character escaped.

    In an ARE a backslash before a NON-alphanumeric character means that
    character, so escaping all of them is always safe — while a backslash before
    a letter is an escape sequence (``\\m``, ``\\d``) and must never be added.
    """
    return "".join(
        ch if ch.isalnum() or ch == "_" or ch.isspace() else "\\" + ch
        for ch in needle
    )


def text_match_clause(model, query: Optional[str]):
    """The archive's free-text filter on ``model.text``, or None with no query.

    THE definition of an archive search, shared by the Data page's query, its
    coverage aggregate and the MCP ``list_posts``/``list_replies`` — if the page
    and its count disagreed the UI would report "349 posts" over a list of three.

    Case-insensitive, and anchored at a WORD START when the query starts with a
    word character: ``text ~* '\\m<query>'``. So "AI" no longer matches "email"
    or "wait", while "grow" still matches "growth" (a prefix, not a whole
    word). A query that starts with anything else — ``$600``, ``@user``,
    ``#tag`` — has no word boundary to anchor on (``\\m`` before ``$`` never
    matches), so it keeps the escaped ``ILIKE '%query%'`` anywhere in the body.

    The corpus is already scoped to one user's connections, so a sequential scan
    over a few thousand rows is cheap and needs no extension (see the note on
    ``pg_trgm`` in the original report — a recommendation, not added unasked).
    """
    needle = (query or "").strip()
    if not needle:
        return None
    return or_(*[_needle_match(model, form) for form in dict.fromkeys(
        (needle, html.escape(needle, quote=False))
    )])


def _needle_match(model, needle):
    if needle[0].isalnum() or needle[0] == "_":
        return model.text.op("~*")("\\m" + _regex_literal(needle))
    escaped = (
        needle.replace(_LIKE_ESCAPE, _LIKE_ESCAPE * 2)
        .replace("%", f"{_LIKE_ESCAPE}%")
        .replace("_", f"{_LIKE_ESCAPE}_")
    )
    return model.text.ilike(f"%{escaped}%", escape=_LIKE_ESCAPE)



def before_clause(model, *, before_posted_at=None, before_id: Optional[str] = None):
    """THE keyset predicate for ``posted_at DESC NULLS LAST, platform_post_id DESC``.

    The feed has TWO regions, so the cursor has two shapes:

    * ``before_posted_at`` + ``before_id`` — inside the dated region;
    * ``before_id`` ALONE — inside the undated tail. A media-only row imported
      without a timestamp sorts last and its cursor carries no date, so without
      this branch the caller sent no predicate at all and got page 1 forever.

    Shared by the Data page's ``list_content`` and the MCP archive lists
    (``x_import_mcp._list``) so the two can never disagree about what "the next
    page" means. Returns ``None`` when there is no cursor.
    """
    if before_posted_at is not None:
        return (
            (model.posted_at < before_posted_at)
            | (model.posted_at.is_(None))
            | (
                (model.posted_at == before_posted_at)
                & (model.platform_post_id < (before_id or ""))
            )
        )
    if before_id:
        return (model.posted_at.is_(None)) & (model.platform_post_id < before_id)
    return None


def content_totals_for_connections(db: Session, connection_ids) -> dict:
    """``{connection_id: {posts, replies}}`` — one grouped COUNT per stream.

    For a caller that needs the archive size of SEVERAL accounts at once (the
    MCP ``list_accounts`` tool). ``_coverage`` answers one connection and also
    computes a date span; this answers many and computes nothing else, so the
    accounts list stays two queries however many accounts the user has.
    """
    ids = [cid for cid in (connection_ids or [])]
    out: dict = {cid: {stream: 0 for stream in _MODELS} for cid in ids}
    if not ids:
        return out
    for stream, model in _MODELS.items():
        rows = (
            db.query(model.social_connection_id, func.count(model.id))
            .filter(model.social_connection_id.in_(ids))
            .group_by(model.social_connection_id)
            .all()
        )
        for cid, count in rows:
            if cid in out:
                out[cid][stream] = int(count or 0)
    return out


def _coverage(
    db: Session,
    connection_id: UUID,
    *,
    streams=None,
    query: Optional[str] = None,
) -> dict:
    """Per-stream totals and date span. One aggregate per stream ASKED FOR.

    ``streams`` bounds the work: a content page needs one stream, and running
    the other stream's aggregate on every page of an infinite scroll is a full
    count of a corpus nobody is looking at.

    ``query`` narrows the aggregate to the same rows the page is showing, so a
    search reports how many MATCHES there are rather than how big the archive
    is. It deliberately narrows ``oldest_at``/``newest_at`` too: the span of the
    matches is the honest answer while a filter is on.

    There is no ``exhausted`` field: no cursor is stored. A timeline
    that runs out is not a state the UI has to carry — an import that finds
    nothing new simply saves nothing and costs the 1-credit minimum.
    """
    out = {}
    for stream in streams or tuple(_MODELS):
        model = _MODELS[stream]
        aggregate = db.query(
            func.count(model.id),
            func.min(model.posted_at),
            func.max(model.posted_at),
        ).filter(model.social_connection_id == connection_id)
        match = text_match_clause(model, query)
        if match is not None:
            aggregate = aggregate.filter(match)
        row = aggregate.one()
        out[stream] = {
            "total": row[0] or 0,
            "oldest_at": row[1],
            "newest_at": row[2],
        }
    return out


def list_content(
    db: Session,
    connection_id: UUID,
    *,
    stream: str,
    limit: int = 50,
    before_posted_at=None,
    before_id: Optional[str] = None,
    q: Optional[str] = None,
    answered: Optional[bool] = None,
    answer: Optional[str] = None,
) -> dict:
    """One keyset page of the archive, newest first.

    ``answered`` and ``answer`` filter ``received_replies`` only; the archive
    streams ignore them.

    Keyset rather than offset because the archive grows underneath the reader:
    an import running while the page is open would shift every offset.

    The order is ``posted_at DESC NULLS LAST, platform_post_id DESC`` and the
    cursor's two shapes are ``before_clause``'s, above — shared with the MCP
    archive lists so "the next page" means one thing in the whole codebase.

    ``q`` filters on the item's text as ``text_match_clause`` defines it:
    case-insensitive, from a word start (anywhere for a ``$``/``@``/``#`` query).
    It is applied to the BASE query, before either cursor shape — the sort key
    and both cursor branches are untouched by it, so "load more" inside a
    search result keeps walking the filtered set instead of falling back to
    page one. The coverage returned beside the page is narrowed by the same
    clause, so the header counts matches rather than the whole archive.
    """
    if stream == "received_replies":
        # Not an archive stream (never in `MODELS`): its own table, serialiser
        # and answered join. Lazy — `received_read` imports this module.
        from .received_read import list_content as list_received_content

        return list_received_content(
            db, connection_id, limit=limit, before_posted_at=before_posted_at,
            before_id=before_id, q=q, answered=answered, answer=answer,
        )
    if stream not in _MODELS:
        raise ValueError(f"unknown stream: {stream!r}")
    model = _MODELS[stream]
    query = (
        db.query(model)
        .filter(model.social_connection_id == connection_id)
    )
    match = text_match_clause(model, q)
    if match is not None:
        query = query.filter(match)
    keyset = before_clause(
        model, before_posted_at=before_posted_at, before_id=before_id
    )
    if keyset is not None:
        query = query.filter(keyset)
    rows = (
        query.order_by(
            model.posted_at.desc().nulls_last(), model.platform_post_id.desc()
        )
        .limit(limit + 1)
        .all()
    )
    has_more = len(rows) > limit
    serialize = _SERIALIZERS[stream]
    return {
        "items": [serialize(row) for row in rows[:limit]],
        "has_more": has_more,
        # This stream only: the other one's aggregate is a full count of a
        # corpus the caller is not looking at, run on every page of the scroll.
        "coverage": _coverage(db, connection_id, streams=(stream,), query=q)[stream],
    }
