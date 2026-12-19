"""One archive row as an MCP client sees it — the shaping both readers share.

Split off ``x_import_mcp.py`` at the 500-line cap: the listings (``_list``) and
the text searches (``x_import_search``) return the same item, so the shape
is one thing and the queries that produce the rows are another. :func:`_item`
touches no database — a row and its serialiser go in, a dict comes out;
:func:`_items` adds the one batched query ``metrics_as_of`` needs.

**``metrics_as_of``** (MCP Wave A B2): the counts on an archive row
are a snapshot, and an agent read them as live. Neither archive table has an
``updated_at``: ingest inserts a row once (``created_at``, server default), and
every path that rewrites its metrics — ``rewrite_existing``, the placeholder
upgrade, and the refresh's walk (before it, an import's
re-read, an update's window pass and a scan's donation) — is a ``DO UPDATE`` that
also sets ``import_run_id`` to the rewriting run
(``x_data/ingest_upsert._insert_batch``; a scan stamps its own run, whose
``started_at`` is the scan's observation time). So the stamp is
``max(created_at, that run's started_at)``: the insert time for an inserted row, the rewriting run's
start for a rewritten one — a lower bound on the fetch, never fresher than the
truth. A stub or provisional row carries none: its counts are not a snapshot.

The serialisers themselves stay where they are (``x_import_service``): this is
only what the MCP surface takes off them and what it adds back.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy.orm import Session

from app.models.x_import import XImportRun
from app.services.x_data.placeholders import (
    METRIC_KEYS,
    is_stub,
    snowflake_permalink,
)

# Serializer keys that only add token noise for an MCP client.
_DROP_KEYS = ("is_reply",)


def _trim(d: dict) -> dict:
    """The serialiser's dict, minus everything an agent can derive or ignore.

    Absence IS the value: a null ``parent``, a false ``is_quote_post`` /
    ``is_self_thread`` and a ``"TEXT"`` ``media_type`` are the common case, and
    spelling the default out on every item cost 16-26 % of it. The
    tool docstrings state the defaults. ``permalink`` stays even when null (a
    ``upe:`` id has no link X would honour) and ``media_urls`` is the input
    ``attach_media_from_url`` takes back — already dropped when empty.
    """
    for key in _DROP_KEYS:
        d.pop(key, None)
    for key in ("media_urls", "video_urls"):
        if not d.get(key):
            d.pop(key, None)
    for key in ("is_quote_post", "is_self_thread"):
        if not d.get(key):
            d.pop(key, None)
    if d.get("media_type") == "TEXT":
        d.pop("media_type", None)
    parent = d.get("parent")
    if isinstance(parent, dict):
        parent.pop("author_avatar_url", None)
        # Derivable from `parent.id` (x.com/i/web/status/<id>), which stays.
        parent.pop("permalink", None)
    elif parent is None:
        d.pop("parent", None)
    return d


def _utc(stamp: datetime) -> datetime:
    """UTC, whatever the session's zone — naive is read as UTC already."""
    if stamp.tzinfo is None:
        return stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc)


def metrics_as_of(db: Session, rows) -> dict:
    """``{row.id: datetime}`` — when each row's counts were written. ONE query.

    ``max(created_at, started_at of row.import_run_id)`` (module docstring). A
    row whose run was deleted (the FK is SET NULL) falls back to ``created_at``.
    """
    run_ids = {row.import_run_id for row in rows if getattr(row, "import_run_id", None)}
    started = dict(
        db.query(XImportRun.id, XImportRun.started_at)
        .filter(XImportRun.id.in_(run_ids))
        .all()
    ) if run_ids else {}
    out: dict = {}
    for row in rows:
        stamps = [
            _utc(stamp)
            for stamp in (getattr(row, "created_at", None), started.get(row.import_run_id))
            if stamp is not None
        ]
        if stamps:
            out[row.id] = max(stamps)
    return out


def _items(db: Session, rows, serialize, handles: Optional[dict] = None) -> list[dict]:
    """:func:`_item` over a page, each stamped with its ``metrics_as_of`` and
    shaped by what its platform can count (``x_data/platform_metrics``)."""
    from app.services.x_data.platform_metrics import platforms_of, shape_item

    as_of = metrics_as_of(db, rows)
    platforms = platforms_of(db, (row.social_connection_id for row in rows))
    return [
        shape_item(
            _item(
                row, serialize, handles, as_of=as_of.get(row.id),
                platform=platforms.get(row.social_connection_id),
            ),
            platforms.get(row.social_connection_id), getattr(row, "posted_at", None),
        )
        for row in rows
    ]


def _item(
    row, serialize, handles: Optional[dict] = None, *, as_of: Optional[datetime] = None,
    platform: Optional[str] = None,
) -> dict:
    """One archive row as an MCP client sees it.

    ``handles`` is passed only when the scope spans more than one account —
    then every item says which account it came from (``connection_id``,
    ``platform``, ``handle``), because "newest first" across two archives is
    otherwise unreadable. ``provisional`` appears ONLY
    when it is true: it is the exception (a post Postory just published, whose
    metrics and vector arrive with the next import), and a ``false`` on every
    row would be pure token cost.

    A legacy STUB or a provisional row (``x_data.placeholders``) has no metrics
    at all — every metric write clears ``provisional`` — and its stored zeros
    would read as "nobody engaged with this post" (a model said "0 views" on a
    just-published post): the metric keys are DROPPED (five nulls
    say only what ``metrics_available: false`` says) — again only on those
    rows. A stub's permalink is derived from the numeric X id — on X only: a
    Threads media id is all digits too, and its x.com link would 404.

    ``as_of`` (from :func:`metrics_as_of`) becomes ``metrics_as_of`` — omitted
    on a stub or provisional row, whose counts are no snapshot of anything.
    """
    from app.mcp.tools_post_media import media_followup

    item = _trim(serialize(row))
    media_followup(item, row.social_connection_id)
    if handles:
        # A page over several accounts: each row names its own.
        item["connection_id"] = str(row.social_connection_id)
        item["platform"] = platform
        item["handle"] = handles.get(row.social_connection_id)
    provisional = bool(getattr(row, "provisional", False))
    stub = is_stub(row)
    if provisional:
        item["provisional"] = True
    elif as_of is not None and not stub:
        item["metrics_as_of"] = _utc(as_of).isoformat()
    if provisional or stub:
        for key in METRIC_KEYS:
            item.pop(key, None)
        item["metrics_available"] = False
    if stub and platform in (None, "x"):
        item["permalink"] = item.get("permalink") or snowflake_permalink(
            row.platform_post_id
        )
    return item
