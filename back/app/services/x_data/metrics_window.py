"""When an account's counts were last re-read: ``metrics_refreshed_at``.

An archive row's five counts (views, likes, replies, reposts, quotes) are a
snapshot taken when the row was last written. Since the one
refresh (``execute._execute``) walks the posts of the last 90 days from the
head, at most 200, and rewrites the counts of every held row it reads
(``walk._walk_stream`` with ``window_since``). So a finished refresh whose walk
of a stream read at least one page brought that stream's LATEST items' counts
current — :func:`refreshed_at` is the newest such run's ``completed_at``.

What the stamp means is "the latest items' counts", not every row's: where a
post's counts cost a call (Threads, Instagram), a post older than
``execute.INSIGHTS_FRESH_DAYS`` may keep its stored counts on a given refresh
(``execute._kept_counts``), but the newest posts are re-read on every one.

A refresh walks only ``posts`` (``classify.refresh_streams``); the user's own
``replies`` timeline is walked by nothing now, so its stamp is whatever the
retired tracked-window pass left — the ``window`` marker an update wrote into
``result_json[stream]`` before (:data:`WINDOW_KEY`) — or None. That
marker is still read as a fallback for those historical runs, and by the run
reader (:func:`refreshed_counts`); nothing writes it any more.
"""

from __future__ import annotations

from datetime import datetime
from typing import Iterable, Optional
from uuid import UUID

from sqlalchemy import Integer, and_, cast, func, or_
from sqlalchemy.orm import Session

from app.models.x_import import XImportRun

from .classify import CONTENT_STREAMS

#: The key the retired window pass left in a stream outcome (history only).
WINDOW_KEY = "window"
#: Runs that landed data.
FINISHED_STATUSES = ("completed", "partial")


def refreshed_at(
    db: Session, connection_ids: Iterable[UUID], stream: str
) -> Optional[datetime]:
    """When the latest items' counts of ``stream`` were last re-read, over these connections.

    The newest ``completed_at`` of a finished run that either is a refresh whose
    walk of ``stream`` read a page (:func:`refresh_pass`), or carries the retired
    window pass's covered marker (:func:`covered_pass`, runs before).
    """
    ids = list(connection_ids)
    if not ids:
        return None
    return (
        db.query(func.max(XImportRun.completed_at))
        .filter(
            XImportRun.social_connection_id.in_(ids),
            XImportRun.status.in_(FINISHED_STATUSES),
            or_(refresh_pass(stream), covered_pass(stream)),
        )
        .scalar()
    )


def refresh_pass(stream: str):
    """SQL: a refresh whose walk of ``stream`` read at least one page.

    ``StreamOutcome.as_json`` writes ``pages`` on every walked stream; a refresh
    that walked none (TikTok's profile-only refresh) or failed before the first
    page re-read no counts.
    """
    pages = cast(XImportRun.result_json[stream]["pages"].astext, Integer)
    return and_(XImportRun.kind == "refresh", pages > 0)


def covered_pass(stream: str):
    """SQL: a run whose ``stream`` outcome carries the retired covered marker."""
    return XImportRun.result_json[stream][WINDOW_KEY]["covered"].astext == "true"


def refreshed_counts(result_json) -> dict[str, int]:
    """``{stream: items whose counts the window pass re-read}``, non-zero only.

    What the run reader reports next to ``new`` for a run from before,
    when an update that found nothing new still brought these items' numbers
    current. A refresh's own re-read count is ``metrics_refresh.summary``'s.
    """
    result = result_json or {}
    out = {}
    for stream in CONTENT_STREAMS:
        outcome = result.get(stream)
        mark = outcome.get(WINDOW_KEY) if isinstance(outcome, dict) else None
        if isinstance(mark, dict) and mark.get("refreshed"):
            out[stream] = int(mark["refreshed"])
    return out


__all__ = [
    "FINISHED_STATUSES",
    "WINDOW_KEY",
    "covered_pass",
    "refresh_pass",
    "refreshed_at",
    "refreshed_counts",
]
