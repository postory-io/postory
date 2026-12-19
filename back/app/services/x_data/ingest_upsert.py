"""The archive upsert — one statement per batch, split out of ``ingest.py``.

``ingest.py`` decides WHAT to write (classification, the known-id dedupe);
this module is the one ``INSERT ... ON CONFLICT`` that writes it,
and the rules its module docstring states (never rewrite; placeholders upgrade
in place; counts from RETURNING, ``xmax = 0`` is "new") are enforced here.

``ingest`` re-exports :func:`_insert_batch` and calls it through its own module
global, so ``monkeypatch.setattr(ingest, "_insert_batch", ...)`` still reaches
every ingestion, and ``writeback`` keeps spelling it ``ingest._insert_batch``.
"""

from __future__ import annotations

from typing import NamedTuple, Optional
from uuid import UUID

from sqlalchemy import literal_column
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from . import metrics_refresh, threads_media
from .classify import MODELS as _MODELS
from .placeholders import upgradable_clause, upgradable_ids
from .write_fence import fence_content_batch


class BatchCounts(NamedTuple):
    """One ``_insert_batch`` statement's outcome: rows inserted, rows upgraded."""

    new: int
    upgraded: int = 0
    refreshed_ids: frozenset = frozenset()
    written_ids: frozenset = frozenset()


_CONSTRAINTS = {
    "posts": "uq_x_imported_posts_connection_post",
    "replies": "uq_x_imported_replies_connection_post",
}


def _insert_batch(
    db: Session, connection, *, stream: str, batch: list[dict], run_id, rewrite: bool,
    source: str = "provider",
    observed_at=None,
    metrics_only: bool = False,
    stamp_run_id: Optional[UUID] = None,
) -> BatchCounts:
    """One upsert; returns rows genuinely NEW and placeholder rows UPGRADED.

    ``source`` names the writer, and it decides what a conflict may do:

    * ``"provider"`` (the default — every import, update, connect and scan) may
      upgrade a PLACEHOLDER in place: ``DO UPDATE ... WHERE provisional OR
      stub``, the provider's columns plus a cleared flag. An
      authoritative row is still left completely alone (the ``WHERE`` fails,
      so the row is neither written nor returned) — identical to the
      ``DO NOTHING`` this branch used to send.
    * ``"writeback"`` (``x_data/writeback.py``) is ``DO NOTHING``, always. An
      insert-only writer can never overwrite an authoritative row with its
      placeholders and never flips ``provisional`` in either direction.

    ``run_id`` is the FENCE's run (``write_fence``: an active run, or None for
    a snapshot). ``stamp_run_id``, when given, is what lands in
    ``import_run_id`` instead — the scan donation fences as a snapshot but
    stamps its own completed scan run, so ``metrics_as_of`` names the scan.
    """
    if not batch:
        return BatchCounts(0, 0)
    if not fence_content_batch(db, connection, stream, run_id, observed_at):
        db.commit()
        return BatchCounts(0, 0)
    model = _MODELS[stream]
    # One conflict target may be hit only once per statement under DO UPDATE
    # ("cannot affect row a second time"), and the provider branch is now a
    # DO UPDATE. A page that lists the same id twice used to be absorbed by
    # DO NOTHING; keep that outcome by dropping the repeat here, where it is
    # a no-op either way. `seen` is measured in `_rows_for`, before this, so
    # the import budget still counts the item that was looked at.
    batch = _unique_by_id(batch)
    stamp = stamp_run_id if stamp_run_id is not None else run_id
    payload = [
        {
            "user_id": connection.user_id,
            "social_connection_id": connection.id,
            "import_run_id": stamp,
            **row,
        }
        for row in batch
    ]
    stmt = pg_insert(model).values(payload)
    upgrading: set[str] = set()
    if source == "writeback":
        stmt = stmt.on_conflict_do_nothing(constraint=_CONSTRAINTS[stream])
    elif rewrite:
        if metrics_only:  # placeholders pre-selected: an upgrade is never billed
            ids = [r["platform_post_id"] for r in batch]
            upgrading = upgradable_ids(db, model, connection, ids)
            updatable = metrics_refresh.metrics_set(stmt, model, batch)
        else:
            updatable = _provider_columns(stmt, model, stream, batch)
        # Explicit rather than relying on `excluded.provisional`: a rewrite of a
        # provisional row is an upgrade like any other and must clear the flag.
        updatable["provisional"] = False
        stmt = stmt.on_conflict_do_update(constraint=_CONSTRAINTS[stream], set_=updatable)
    else:
        # The placeholder ids this statement is about to fill in. Pre-selected
        # because RETURNING cannot say it afterwards: the row is no longer a
        # placeholder by then, and `(xmax = 0)` only separates an insert from
        # an update.
        upgrading = upgradable_ids(
            db, model, connection, [row["platform_post_id"] for row in batch]
        )
        updatable = _provider_columns(stmt, model, stream, batch)
        updatable["provisional"] = False
        stmt = stmt.on_conflict_do_update(
            constraint=_CONSTRAINTS[stream],
            set_=updatable,
            # THE guarantee that a normal import still never rewrites: only a
            # placeholder (provisional or legacy stub) is touched.
            where=upgradable_clause(model),
        )
    # `xmax = 0` is the only thing that separates an INSERT from a DO UPDATE in
    # one RETURNING: DO NOTHING returns inserted rows only, but DO UPDATE returns
    # every touched row, and counting those as new would tell the walker that a
    # page of rows it already held was new — the `known_overlap` stop would never
    # fire and a rewrite walk would bill the whole page cap every time. It is
    # also why an upgrade is never billed: it is returned with `xmax <> 0`.
    rows = db.execute(
        stmt.returning(literal_column("(xmax = 0)").label("inserted"), model.platform_post_id)
    ).fetchall()
    db.commit()
    if metrics_only and source != "writeback":
        # A Threads link expires in ~5 days and a metrics refresh writes counts
        # only, so the links are rewritten from this same answer (`threads_media`).
        threads_media.rewrite_stored_media(db, connection, model, batch)
    inserted = sum(1 for row in rows if row[0])
    if rewrite and source != "writeback":
        # Re-read ids for the walker's count of refreshed rows. A full rewrite
        # pre-selects no placeholders (`upgrading` is empty), so its `upgraded`
        # stays 0 exactly as before and a placeholder it rewrote reads as re-read.
        return BatchCounts(inserted, *metrics_refresh.split_returning(rows, upgrading))
    return BatchCounts(inserted, len(upgrading))


def _unique_by_id(batch: list[dict]) -> list[dict]:
    """``batch`` with repeated ``platform_post_id``s dropped, first one wins."""
    seen: set[str] = set()
    out = []
    for row in batch:
        key = row["platform_post_id"]
        if key in seen:
            continue
        seen.add(key)
        out.append(row)
    return out


def _provider_columns(stmt, model, stream: str, batch: list[dict]) -> dict:
    """The ``DO UPDATE`` set shared by the rewrite and the upgrade branch."""
    updatable = {
        key: stmt.excluded[key] for key in batch[0] if key != "platform_post_id"
    }
    updatable["import_run_id"] = stmt.excluded.import_run_id
    return updatable


__all__ = ["BatchCounts", "_CONSTRAINTS", "_insert_batch", "_provider_columns"]
