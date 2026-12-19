"""The metrics refresh: re-read the last N days of posts, rewrite only their counts.

An archive row's likes, replies, reposts, quotes and views are a snapshot taken
when the row was saved (``metrics_as_of``), and an ``update`` never revisits a
row it already holds — it stops at the first page of known items. So "how did
my posts do this week" was answered from counts taken minutes after each post
went out. This is the one walk that goes back for them.

**What it is.** An ``update`` run — same hold, same gates, same landing — whose
``result_json`` carries :data:`METRICS_KEY` (the number of days). The key is
the whole switch: ``execute._execute`` reads it with :func:`window_start` and
walks each content stream from the head with

* no overlap stop — a page of known rows is exactly what it came for;
* a window stop (``window_end``) at the first page whose newest item is past
  the window, keeping only the items inside it on every page (:func:`in_window`);
* the ``update`` ceiling from the hold as its ``max_seen`` budget, so a small
  balance shortens the walk rather than refusing it;
* a metrics-only ``DO UPDATE`` (:func:`metrics_set`).

**Only the metric columns change** on an authoritative row: the five counts,
``import_run_id`` — which is what moves ``metrics_as_of``
(``max(created_at, run.started_at)``), so no column was added — and the
cleared ``provisional`` flag. Every other column keeps the stored value unless
the row is a placeholder (provisional or legacy stub), which is upgraded in
full exactly as any provider walk upgrades it (``placeholders.py``).

**Billing — re-reads are free.** Stale counts are an import defect, not a
product: the user already paid for those items. The one refresh re-reads
every held row it walks. So :func:`with_refreshed` bills only the NEW rows a walk
saved, under the usual 1-credit floor; the re-read count is still recorded
(:func:`summary`) for the reader, never priced.

**Views never go down** in a refresh (:func:`metrics_set`): a parser coerces a
missing field to 0 and a scan's payload is a different shape, so a refresh
must not wipe a real view count; views are monotonic on X. The other four
counts take the fresh value — an unlike or a deleted reply really lowers them.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import case, func

from .classify import CONTENT_STREAMS, parse_ts
from .placeholders import METRIC_KEYS, upgradable_clause

#: The ``result_json`` key that makes an ``update`` run a metrics refresh.
METRICS_KEY = "metrics_days"
MIN_DAYS, MAX_DAYS, DEFAULT_DAYS = 1, 90, 7
#: The per-stream ``result_json`` key the walk records re-read rows under.
REFRESHED = "refreshed"


def metrics_days(result_json) -> Optional[int]:
    """The window a run was created with, or None for every other run."""
    if not isinstance(result_json, dict):
        return None
    days = result_json.get(METRICS_KEY)
    if isinstance(days, bool) or not isinstance(days, int):
        return None
    return max(MIN_DAYS, min(MAX_DAYS, days))


def window_start(run, now: Optional[datetime] = None) -> Optional[datetime]:
    """Oldest ``posted_at`` a metrics run re-reads; None when ``run`` is not one."""
    days = metrics_days(getattr(run, "result_json", None))
    if days is None:
        return None
    return (now or datetime.now(timezone.utc)) - timedelta(days=days)


def in_window(items: list[dict], since: datetime) -> tuple[list[dict], bool]:
    """``(items posted at or after since, whether the page is wholly past it)``.

    Filtered per item, stopped per page. A page is not strictly newest-first: a
    conversation module or a self-thread carries older items beside new ones,
    so one old item on a page says nothing about the next page. The walk stops
    only when the page's NEWEST dated item is older than ``since`` — the whole
    page is past the window, and so is every page after it. An item without a
    readable timestamp is kept and decides nothing: it cannot be placed, and
    dropping it would hide a row the page did carry.
    """
    kept, newest = [], None
    for item in items:
        posted = parse_ts(item.get("timestamp"))
        if posted is not None:
            newest = posted if newest is None or posted > newest else newest
            if posted < since:
                continue
        kept.append(item)
    return kept, newest is not None and newest < since


def metrics_set(stmt, model, batch: list[dict]) -> dict:
    """The ``DO UPDATE`` set of a metrics refresh — counts only, placeholders in full."""
    placeholder = upgradable_clause(model)
    updatable = {}
    for key in batch[0]:
        if key == "platform_post_id":
            continue
        fresh = stmt.excluded[key]
        stored = getattr(model, key)
        if key == "views":
            updatable[key] = func.greatest(fresh, stored)
        elif key in METRIC_KEYS:
            updatable[key] = fresh
        else:
            updatable[key] = case((placeholder, fresh), else_=stored)
    updatable["import_run_id"] = stmt.excluded.import_run_id
    updatable["provisional"] = False
    return updatable


def split_returning(rows, upgrading: set[str]) -> tuple[int, frozenset, frozenset]:
    """``(placeholders upgraded, authoritative ids re-read, ids written in full)``.

    ``rows`` is the upsert's RETURNING ``(inserted, platform_post_id)``;
    ``upgrading`` the placeholder ids pre-selected before it. The second set is
    what the walker counts as re-read (free since 2026-09-25). The third is
    every id this batch inserted OR upgraded: the walker keeps them so the
    same id met again on a later page — no longer a placeholder by then — is
    not counted as a re-read either.
    """
    touched = {pid for is_new, pid in rows if not is_new}
    upgraded = touched & upgrading
    written = frozenset(pid for is_new, pid in rows if is_new) | upgraded
    return len(upgraded), frozenset(touched - upgrading), written


def refreshed_units(created_json, landing_json=None) -> dict[str, int]:
    """Rows each content stream re-read on a metrics run — reported, never billed.

    ``created_json`` is the row's stored ``result_json`` (it says whether this is
    a metrics run at all); ``landing_json`` the landing's per-stream outcomes,
    which ``finalize_run`` has not written yet. Empty for every other run.
    """
    if metrics_days(created_json) is None:
        return {}
    merged = {**(created_json or {}), **(landing_json or {})}
    out = {}
    for stream in CONTENT_STREAMS:
        outcome = merged.get(stream)
        count = outcome.get(REFRESHED) if isinstance(outcome, dict) else None
        if isinstance(count, int) and count > 0:
            out[stream] = count
    return out


def with_refreshed(billable: dict, created_json, landing_json=None) -> dict:
    """``billable`` unchanged: a re-read row is never billed.

    Kept as the one seam ``run_state.finalize_run`` reads, so a future price
    for re-reads lands here and nowhere else. The arguments are unused.
    """
    del created_json, landing_json
    return dict(billable)


def summary(result_json) -> Optional[dict]:
    """``{"days", "refreshed"}`` for a metrics run's reader; None otherwise."""
    days = metrics_days(result_json)
    if days is None:
        return None
    return {"days": days, REFRESHED: refreshed_units(result_json)}


__all__ = [
    "DEFAULT_DAYS",
    "MAX_DAYS",
    "METRICS_KEY",
    "MIN_DAYS",
    "in_window",
    "metrics_days",
    "metrics_set",
    "refreshed_units",
    "split_returning",
    "summary",
    "with_refreshed",
    "window_start",
]
