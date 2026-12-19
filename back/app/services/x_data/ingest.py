"""Writing fetched items into the archive, and only what is genuinely new.

Two rules, both:

* **Never rewrite.** Every insert is ``ON CONFLICT DO NOTHING`` unless the
  caller asks for a rewrite (the refresh's window walk), in which case it is
  ``DO UPDATE`` — of the provider's columns only. A deeper walk only ADDS older
  rows. The one other ``DO UPDATE`` is the
  counts-only rewrite (``metrics_only``, ``metrics_refresh.metrics_set``):
  the refresh's walk (``window_since``) uses it, and never bills a re-read
  row — only a genuinely new row is billed.

  **The one exception is a PLACEHOLDER row, and it is not a rewrite**
  (``placeholders.py``): a PROVISIONAL row ``x_data/writeback.py`` inserts the
  moment Postory publishes a post, or a legacy STUB row
  copied from the voice store with no metrics, permalink or media. A provider
  ingestion UPGRADES exactly those rows in place (``DO UPDATE ... WHERE
  provisional OR stub``): the provider's columns, a cleared flag and this run's
  ``import_run_id``, counted as ``upgraded`` and never billed
  as ``new``. ``source`` separates the two writers — ``"provider"`` (the
  default, every import run) may upgrade, ``"writeback"`` is ``DO NOTHING``
  always, so a repeated or repairing write-back can never overwrite an
  authoritative row and never flips the flag.
* **Counts come from RETURNING**, not from what we sent, and "new" means
  ``xmax = 0`` — genuinely inserted, never merely touched by a DO UPDATE. That
  is what makes a scan landing in the middle of a running import safe: both
  sides insert, one of them wins the row, and only the winner counts it (and,
  for a paid run, bills nothing extra for it — since 2026-09-11 the winning
  INSERT is what is billed). It is also what keeps the walker's
  ``known_overlap`` stop, and its item target, honest with rewrite on.
* **"Seen" is what survived classification, not what the page held.** The import
  walk's budget is items LOOKED AT (``walk._walk_import``), and a repost or an
  entry with no id is not the user's post — counting those would spend the
  number the user typed on rows we were never going to save. So ``seen`` is
  ``len(_rows_for(...))``, measured BEFORE the ``known_ids`` dedupe: an item the
  archive already holds WAS looked at and does consume the budget, which is the
  whole point of the one-number model.

Nothing is embedded any more (the voice is a text profile and
search turns to text): rows land with NULL vectors, and the columns go in S7.
"""

from __future__ import annotations

import logging
from typing import NamedTuple, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from . import threads_media
from .placeholders import (  # noqa: F401 — `ingest.existing_ids` is the walker's spelling
    existing_ids,
    snowflake_permalink,
)
# The upsert lives in `ingest_upsert.py` (the 500-line cap). Re-exported: `writeback` and the tests spell it
# `ingest._insert_batch`, and `ingest_items` calls it through THIS module's
# global so a `monkeypatch.setattr(ingest, "_insert_batch", ...)` still binds.
from .ingest_upsert import (  # noqa: F401
    _CONSTRAINTS,
    BatchCounts,
    _insert_batch,
    _provider_columns,
)
from .classify import (
    KEEP,
    MODELS as _MODELS,
    classify_post,
    classify_reply,
    content_fields,
    reply_fields,
)

logger = logging.getLogger(__name__)

class IngestCounts(NamedTuple):
    """What one ``ingest_items`` call archived, and what it looked at.

    ``new`` is rows genuinely INSERTED (``xmax = 0``) — what the user is billed
    for. ``seen`` is rows that survived classification, before the known-id
    dedupe — what the import walk's "last N" budget is spent on. ``seen >= new``
    always, and a page of pure duplicates is ``(0, len(page))``: the case the
    stored cursor used to hide.

    ``upgraded`` is PLACEHOLDER rows — provisional or legacy stubs —
    this call filled in from the provider. It is deliberately NOT part of
    ``new``: an upgrade is never billed (``pricing.billable_units`` reads
    ``new_posts``/``new_replies``, which the walker writes from ``new`` alone). It exists for one reader — the
    walker's overlap stop — because a head page of placeholders is progress,
    not overlap.
    """

    new: int
    seen: int
    upgraded: int = 0
    #: A rewrite: authoritative rows re-read (never billed) and rows written in
    #: full — inserted or upgraded (``metrics_refresh.split_returning``).
    refreshed_ids: frozenset = frozenset()
    written_ids: frozenset = frozenset()


BATCH_SIZE = 100


def _rows_for(stream: str, items: list[dict], connection) -> list[dict]:
    rows = []
    for item in items:
        if stream == "posts":
            if classify_post(item) != KEEP:
                continue
            fields = content_fields(item)
        else:
            if classify_reply(item) != KEEP:
                continue
            fields = reply_fields(item, connection.platform_username)
        # `provisional: False` on every PROVIDER row — uniform payload keys, and
        # it is also what makes the rewrite branch clear the flag: the
        # `DO UPDATE` set is built from these keys, so `excluded.provisional`
        # is False for anything this function produced.
        row = {
            "platform_post_id": str(item["id"]),
            **fields,
            "provisional": False,
        }
        # A provider row always carries a permalink: its absence is what marks a
        # legacy stub (`placeholders.stub_clause`), so an upgraded stub must not
        # keep matching it and be re-upgraded on every walk.
        if not row["permalink"]:
            row["permalink"] = _fallback_permalink(row["platform_post_id"], connection)
        rows.append(row)
    return rows


def _fallback_permalink(post_id: str, connection) -> Optional[str]:
    """A link for a provider row that came without one, on ITS platform.

    An all-digit Threads media id is not an X status: an x.com link 404s. A
    Threads id builds no post URL (that is a shortcode), so it gets the
    account's profile; a Bluesky row always carries its bsky.app link.
    """
    platform = getattr(connection, "platform", None) or "x"
    if platform == "x":
        return snowflake_permalink(post_id)
    handle = getattr(connection, "platform_username", None)
    if platform == "threads" and handle:
        return f"https://www.threads.com/@{handle}"
    return None


async def ingest_items(
    db: Session,
    connection,
    *,
    stream: str,
    items: list[dict],
    run_id: Optional[UUID] = None,
    rewrite: bool = False,
    known_ids: Optional[set[str]] = None,
    metrics_only: bool = False,
) -> IngestCounts:
    """Archive ``items`` for one stream. Returns ``(new, seen, upgraded)``.

    ``known_ids``, when given, is mutated with every id offered — the page
    walker uses it to decide "this page brought nothing new" without a second
    query per page. ``metrics_only`` (with ``rewrite``) is the metrics refresh.
    """
    if not items:
        return IngestCounts(0, 0)
    rows = _rows_for(stream, items, connection)
    # BEFORE the dedupe, on purpose: see the module docstring's third rule.
    seen = len(rows)
    if known_ids is None:
        known_ids = existing_ids(db, connection.id, stream)
    if not rewrite:
        # The rows dropped here are the archive's already; a Threads one still
        # takes this answer's media links, its stored ones expire (`threads_media`).
        threads_media.rewrite_stored_media(
            db, connection, _MODELS[stream],
            [r for r in rows if r["platform_post_id"] in known_ids],
        )
        rows = [r for r in rows if r["platform_post_id"] not in known_ids]
    if not rows:
        return IngestCounts(0, seen)
    new_count = 0
    upgraded_count = 0
    refreshed, written = set(), set()
    for start in range(0, len(rows), BATCH_SIZE):
        batch = rows[start : start + BATCH_SIZE]
        counts = _insert_batch(
            db, connection, stream=stream, batch=batch, run_id=run_id, rewrite=rewrite,
            metrics_only=metrics_only,
        )
        new_count += counts.new
        upgraded_count += counts.upgraded
        refreshed |= counts.refreshed_ids
        written |= counts.written_ids
        known_ids.update(row["platform_post_id"] for row in batch)
    return IngestCounts(new_count, seen, upgraded_count, frozenset(refreshed), frozenset(written))


def ingest_items_sync(
    db: Session,
    connection,
    *,
    stream: str,
    items: list[dict],
    run_id: Optional[UUID] = None,
    rewrite: bool = False,
    observed_at=None,
    metrics_only: bool = False,
    stamp_run_id: Optional[UUID] = None,
) -> IngestCounts:
    """The same insert for a caller that cannot await.

    Returns ``(new, seen, upgraded)`` like :func:`ingest_items`, so the two
    cannot drift on what a count means; the scan hook only reads ``new`` (a
    donation has no budget to spend).

    The scan hook is sync (it runs inside its caller's own transaction).

    ``metrics_only`` (with ``rewrite``) rewrites only the counts of rows the
    archive holds; ``stamp_run_id`` is written into ``import_run_id`` while
    ``run_id`` stays the fence's (``ingest_upsert._insert_batch``).
    """
    if not items:
        return IngestCounts(0, 0)
    rows = _rows_for(stream, items, connection)
    seen = len(rows)
    if not rewrite:
        known = existing_ids(db, connection.id, stream)
        rows = [r for r in rows if r["platform_post_id"] not in known]
    new_count = 0
    upgraded_count = 0
    refreshed, written = set(), set()
    for start in range(0, len(rows), BATCH_SIZE):
        counts = _insert_batch(
            db, connection, stream=stream, batch=rows[start : start + BATCH_SIZE],
            run_id=run_id, rewrite=rewrite, observed_at=observed_at,
            metrics_only=metrics_only, stamp_run_id=stamp_run_id,
        )
        new_count += counts.new
        upgraded_count += counts.upgraded
        refreshed |= counts.refreshed_ids
        written |= counts.written_ids
    return IngestCounts(
        new_count, seen, upgraded_count, frozenset(refreshed), frozenset(written)
    )
