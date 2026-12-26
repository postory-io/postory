"""User-scoped queries over imported X content for the MCP server (app/mcp).

Ownership: ``x_imported_*.user_id`` is the corpus OWNER, but every query here still filters on
``social_connection_id IN (the caller's own connections)`` — the connection is
the identity of a corpus, and that is true whoever the row was written by.
There is no cross-user path: the only user id that ever reaches these functions is the
caller's own.

The lists are KEYSET-paged and X-only. Both are deliberate: an offset shifts
under a concurrent import, and a non-X connection_id used to be accepted and
answer "empty" rather than "wrong platform". The one offset is a metric
``sort`` (``_list``): a ranking has no stable keyset to walk.

Two neighbours were split off this module at the 500-line cap and are
re-exported here, because ``x_import_mcp.<name>`` is the spelling the tool
layer looks up (``getattr(x_import_mcp, service_fn)``):

* ``x_import_items.py`` — the item shape both readers return;
* ``x_import_search.py`` — the text searches and their hydration (
  words, no vectors).

All functions are sync; callers run them in a worker thread.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional
from uuid import UUID

from sqlalchemy import case, func
from sqlalchemy.orm import Session, load_only

from app.models.social_connection import SocialConnection
from app.models.x_import import XImportedPost, XImportedReply
from app.services.x_data.content import (
    before_clause,
    text_match_clause,
)
from app.services.x_data.placeholders import upgradable_clause
from app.services.x_import_items import _items
from app.services.x_import_service import _content_base_dict, _reply_dict
from app.services.x_import_search import (  # noqa: F401 — the tool layer reads
    PARENT_REPLY_CAP,  # these off `x_import_mcp` by name
    search_posts,
    search_replies,
    search_replies_by_parent,
)

#: `sort` values of the archive lists. `recent` is the keyset feed; every other
#: one ranks by a metric (`engagement` = likes + replies + reposts + quotes).
SORTS = ("recent", "views", "likes", "replies", "reposts", "engagement")

#: The only columns an MCP caller can make us read off a connection row. The
#: full entity carries ``last_posts`` / ``last_replies`` (~850 KB per X
#: connection) and three Fernet-decrypted columns; ``GET /api/accounts`` learned
#: that the hard way (``connectors.connections_for_list``).
_CONNECTION_COLUMNS = (
    SocialConnection.id,
    SocialConnection.user_id,
    SocialConnection.platform,
    SocialConnection.platform_user_id,
    SocialConnection.platform_username,
    SocialConnection.platform_display_name,
    SocialConnection.token_status,
    SocialConnection.auth_version,
    # Threads: whether multi-part posts may publish (MCP `list_accounts`).
    SocialConnection.reply_permission,
    SocialConnection.followers_count,
    SocialConnection.following_count,
    SocialConnection.created_at,
)


def owned_connections(
    db: Session, user_id: UUID, *, platform: Optional[str] = None, include_paused: bool = False
) -> list[SocialConnection]:
    """The user's own connections, oldest first, narrowed to one platform.

    ``(created_at, id)`` is the order every multi-account walk uses — the same
    total order ``plan_limits._ordered_connection_ids`` derives connect order
    from, so "the accounts in a fixed order" means one thing everywhere.

    A channel paused past the plan's channels is left out:
    to MCP, the API, n8n and the chat it does not exist. ``include_paused`` only
    where the user acts on it to pay for it or remove it.
    """
    query = db.query(SocialConnection).options(load_only(*_CONNECTION_COLUMNS))
    query = query.filter(SocialConnection.user_id == user_id)
    if platform is not None:
        query = query.filter(SocialConnection.platform == platform)
    if not include_paused:
        from app.services.plan_limits import paused_connection_ids

        paused = paused_connection_ids(db, user_id)
        if paused:
            query = query.filter(SocialConnection.id.notin_(paused))
    return (
        query.order_by(SocialConnection.created_at.asc(), SocialConnection.id.asc())
        .all()
    )


def owned_connection_ids(
    db: Session,
    user_id: UUID,
    connection_id: Optional[UUID] = None,
    *,
    platform: Optional[str] = "x",
) -> list[UUID]:
    """The user's own connection ids on ``platform``, optionally narrowed to one.

    ``platform`` defaults to ``"x"`` because every MCP surface is X-only:
    without it a Threads connection_id was accepted and simply returned
    nothing, which reads to an agent as "your archive is empty". Pass
    ``platform=None`` for every platform.

    Raises ``ValueError`` if ``connection_id`` names a connection this user
    does not own on that platform (the tool layer maps it to a ToolError).
    """
    ids = [c.id for c in owned_connections(db, user_id, platform=platform)]
    if connection_id is not None:
        if connection_id not in ids:
            # "this user", not "the target user": no call names another user.
            raise ValueError("connection_id does not belong to this user")
        return [connection_id]
    return ids


def _period(query, model, since: Optional[datetime], until: Optional[datetime], until_exclusive=False):
    if since is not None:
        query = query.filter(model.posted_at >= since)
    if until is not None:
        query = query.filter(model.posted_at < until if until_exclusive else model.posted_at <= until)
    return query


def _sort_order(model, sort: str) -> tuple:
    """ORDER BY for a metric sort: placeholders (no metrics) last, metric DESC, id DESC."""
    if sort == "engagement":
        metric = model.likes + model.replies + model.reposts + model.quotes
    else:
        metric = getattr(model, sort)
    return (
        case((upgradable_clause(model), 1), else_=0).asc(),
        metric.desc(),
        model.platform_post_id.desc(),
    )


def _list(
    db,
    model,
    serialize,
    conn_ids,
    *,
    since=None,
    until=None,
    limit=20,
    q=None,
    before_posted_at=None,
    before_id=None,
    include_total=False,
    handles=None,
    sort="recent",
    offset=0,
    parent_post_id=None,
    post_id=None,
    until_exclusive=False,
) -> dict:
    """One KEYSET page over every connection in ``conn_ids``, newest first.

    Keyset rather than offset because the archive grows underneath the reader:
    an import running between two of an agent's calls would shift every offset
    and the agent would re-read or skip rows without knowing. The order and the
    cursor predicate are ``x_data.content``'s — ``(posted_at DESC NULLS LAST,
    platform_post_id DESC)`` — shared so the Data page and an agent page the
    archive identically. ``platform_post_id`` is a global X snowflake, so the
    tie-break stays total even when the scope spans several accounts.

    A metric ``sort`` (``SORTS``) is OFFSET-paged instead: a ranking has no
    stable keyset (metrics move under the reader too), and "the best 20, then
    the next 20" is what an agent asks for. ``before_*`` is ignored there and
    ``offset`` is ignored for ``recent``; the tool layer keeps the cursors apart.

    ``include_total`` is off by default: the COUNT is a full scan of the
    caller's archive and almost nothing an agent does needs it.
    """
    if sort not in SORTS:
        raise ValueError(f"sort must be one of {', '.join(SORTS)}")
    if not conn_ids:
        return {"items": [], "has_more": False, "total": 0 if include_total else None}
    base = _period(
        db.query(model)
        .filter(model.social_connection_id.in_(conn_ids)),
        model, since, until, until_exclusive,
    )
    if post_id is not None:
        base = base.filter(model.platform_post_id == post_id)
    match = text_match_clause(model, q)
    if parent_post_id is not None:
        base = base.filter(model.parent_post_id == parent_post_id)
    if match is not None:
        base = base.filter(match)
    total = base.count() if include_total else None
    if sort == "recent":
        keyset = before_clause(
            model, before_posted_at=before_posted_at, before_id=before_id
        )
        page = base.filter(keyset) if keyset is not None else base
        page = page.order_by(
            model.posted_at.desc().nulls_last(), model.platform_post_id.desc()
        )
    else:
        page = base.order_by(*_sort_order(model, sort)).offset(offset)
    rows = page.limit(limit + 1).all()
    has_more = len(rows) > limit
    return {
        "items": _items(db, rows[:limit], serialize, handles),
        "has_more": has_more,
        "total": total,
    }


def list_posts(db: Session, conn_ids, **kwargs) -> dict:
    return _list(db, XImportedPost, _content_base_dict, conn_ids, **kwargs)


def list_replies(db: Session, conn_ids, **kwargs) -> dict:
    return _list(db, XImportedReply, _reply_dict, conn_ids, **kwargs)


def _without_metrics(db: Session, model, connection_id: UUID) -> int:
    """One COUNT of the account's rows on ``model`` whose metrics were never read.

    Legacy stubs, and the provisional rows of posts Postory published since the
    last refresh: their items say ``metrics_available: false``, so a count of the
    stubs alone would tell an app "0 without metrics" over such posts.
    """
    return int(
        db.query(func.count(model.id))
        .filter(
            model.social_connection_id == connection_id,
            upgradable_clause(model),
        )
        .scalar()
        or 0
    )


def posts_without_metrics(db: Session, connection_id: UUID) -> int:
    """How many of one account's posts have no metrics yet.

    ``get_archive_summary`` reports it so an agent can tell the user that an
    import fills them in, instead of ranking them as zero-engagement posts.
    """
    return _without_metrics(db, XImportedPost, connection_id)


def replies_without_metrics(db: Session, connection_id: UUID) -> int:
    """The same count over the account's REPLIES — same signature, same rule.

    A metric-sorted ``list_replies`` ranks these stubs last (``_sort_order``),
    so "my best replies" is a ranking of only the part of the archive that has
    metrics, and nothing says so. ``tools_content`` reads this on a metric sort
    to put the number in the envelope; ``get_archive_summary`` reads it for the
    replies half of its own block.
    """
    return _without_metrics(db, XImportedReply, connection_id)
