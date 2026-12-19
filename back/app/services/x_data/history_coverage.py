"""Does the held history cover a summary's previous period? — one answer for every reader.

``performance.summarize(compare_previous=True)`` compares a period with the one
before it, counting only what the archive holds. A stream no full import ever
covered holds history only from ``history_since`` (``mcp/archive_initial``: a
*partial* stream — more than the connect page, from updates). A previous period
that starts before that compares against items Postory never saved: its zeros
are not the user's activity, and one only partly after it
gives a real-looking change against a short baseline. So the change is nulled
either way — said by ``get_performance_summary`` (MCP) and hidden as a badge on
``/analytics`` (``services/analytics_overview``), the same rule for both.

:func:`held_since` reads where a stream's held history starts;
:func:`null_uncovered_change` applies the rule to a summary's ``previous`` block.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Session

#: What :func:`null_uncovered_change` found: the previous period starts before the
#: held history and ends after its start (``PARTLY``) or before it (``WHOLLY``).
PARTLY = "partly"
WHOLLY = "wholly"


def _parse(value: Optional[str]) -> Optional[datetime]:
    return datetime.fromisoformat(value) if value else None


def held_since(db: Session, connection, stream: str = "posts") -> Optional[datetime]:
    """Where ``stream``'s held history starts when no full import covered it, else None.

    Two sources, the earlier start wins:

    * the newest successful REFRESH: its posts walk covered
      ``result_json["covered_since"]`` onward — the 90-day window's start when
      the walk proved it read the whole window, else the oldest post it reached
      (``execute._covered_since``). Posts only: a refresh walks no own replies;
    * the archive's own answer (``archive_initial.initial_import_block``'s
      ``history_since``: the oldest held row of a partial stream). Its None —
      a full import, or X's tweet count, covered the stream — stands as None.
    """
    from app.mcp.archive_initial import initial_import_block

    block = initial_import_block(db, connection, (stream,))
    if block is None:
        return None
    legacy = held_from_freshness(block, stream)
    covered = refresh_covered_since(db, connection) if stream == "posts" else None
    if covered is None or legacy is None:
        return covered or legacy
    return min(covered, legacy)


def refresh_covered_since(db: Session, connection) -> Optional[datetime]:
    """``covered_since`` of the connection's newest successful refresh, or None."""
    from app.models.x_import import XImportRun

    row = (
        db.query(XImportRun.result_json)
        .filter(
            XImportRun.social_connection_id == connection.id,
            XImportRun.kind == "refresh",
            XImportRun.status.in_(("completed", "partial")),
        )
        .order_by(XImportRun.created_at.desc())
        .first()
    )
    stamp = ((row[0] if row else None) or {}).get("covered_since")
    return _parse(stamp)


def held_from_freshness(block: Optional[dict], stream: str) -> Optional[datetime]:
    """``history_since[stream]`` out of a ``freshness`` (or initial-import) block."""
    return _parse(((block or {}).get("history_since") or {}).get(stream))


def null_uncovered_change(previous: Optional[dict], held: Optional[datetime]) -> Optional[str]:
    """Null ``previous["change_pct"]`` when the previous period starts before ``held``.

    ``previous`` is ``summarize``'s block (``since``, ``until``, ``change_pct``),
    changed in place; its keys stay. Returns :data:`WHOLLY` (the period ends at
    or before ``held``: its totals are not the user's activity either),
    :data:`PARTLY`, or None when it is covered (or there is nothing to compare).
    """
    if not previous or held is None:
        return None
    since, until = _parse(previous["since"]), _parse(previous["until"])
    if since >= held:
        return None
    previous["change_pct"] = dict.fromkeys(previous["change_pct"])
    return WHOLLY if until <= held else PARTLY


__all__ = [
    "PARTLY", "WHOLLY", "held_from_freshness", "held_since", "null_uncovered_change",
    "refresh_covered_since",
]
