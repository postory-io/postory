"""Where a stream's held history starts when no full import covered it.

Read by ``x_data.history_coverage.held_since`` alone (the MCP performance
summary and ``/analytics`` null a previous period older than the held history).
The import product is retired, so what
was the initial-import signal on the ``freshness`` block — its
``initial_import_needed`` flag and the thin/partial hints offering a priced
``preflight_import(mode='import')`` — is gone; only the history fact stays.

A served stream no successful FULL import (``kind="import"``, ``mode="import"``)
ever covered is *missing*. It is **thin** when it holds no more authoritative
rows than a connect saves (:func:`_connect_allowance`; placeholders not
counted), else **partial**: its held history starts at its oldest row
(``history_since``). On X a known ``tweet_count`` no larger than the posts and
replies held covers both content streams: nothing older exists.
``received_replies`` counts as covered once any successful run walked it.
"""

from __future__ import annotations

from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.mcp.common import iso
from app.models.x_import import XImportRun
from app.services.x_data import classify
from app.services.x_data.refresh import SUCCESS_STATUSES
from app.services.x_data.placeholders import upgradable_clause

#: The run columns a row without ``result_json["streams"]`` is read from.
_REQUESTED = {
    "posts": "requested_posts",
    "replies": "requested_replies",
    "received_replies": "requested_received_replies",
}
#: The run column a free walk's saved rows are read from, per content stream.
_NEW = {"posts": "new_posts", "replies": "new_replies"}
def _runs(db: Session, connection) -> tuple[frozenset, dict]:
    """``(streams counted as imported, {content stream: rows free walks saved})``.

    ONE query over the connection's successful runs.

    A successful FULL import — ``kind="import"`` and ``mode="import"``, the
    user's "last N" run — covers its streams. A ``connect`` (one free page), an
    ``update`` (at most 200 items, stops at what is held) and a donated
    ``scan`` never do, EXCEPT for ``received_replies``:
    there any successful ``connect``/``import``/``update`` run that walked the
    stream covers it, so the signal fires only when it was never imported.
    Runs are few per connection, so the whole set is read rather than a window.

    A row whose ``selected_streams`` is None (written before the selection was
    stamped) is read off its ``requested_*`` counts — the inference
    ``selected_streams`` leaves to its reader — rather than counting for
    nothing, which would nag a user who imported before that field existed.
    """
    rows = (
        db.query(
            XImportRun.kind, XImportRun.mode, XImportRun.result_json,
            XImportRun.new_posts, XImportRun.new_replies,
            *(getattr(XImportRun, column) for column in _REQUESTED.values()),
        )
        .filter(
            XImportRun.social_connection_id == connection.id,
            XImportRun.status.in_(SUCCESS_STATUSES),
            XImportRun.kind.in_(("connect", "voice_refresh", "import", "update")),
        )
        .all()
    )
    covered: set = set()
    saved = {stream: 0 for stream in classify.CONTENT_STREAMS}
    for kind, mode, result_json, new_posts, new_replies, *requested in rows:
        if kind in ("connect", "voice_refresh"):
            # The free walks: one provider page per content stream each.
            saved["posts"] += new_posts or 0
            saved["replies"] += new_replies or 0
            if kind == "voice_refresh":
                continue
        chosen = classify.selected_streams(result_json)
        if chosen is None:
            chosen = tuple(
                stream for stream, asked in zip(_REQUESTED, requested) if asked
            )
        if kind == "import" and mode == "import":
            covered.update(chosen)
        elif classify.RECEIVED_STREAM in chosen:
            covered.add(classify.RECEIVED_STREAM)
    return frozenset(covered), saved


def _connect_allowance(stream: str, saved: dict) -> int:
    """The most authoritative rows a stream may hold and still be "one free page".

    A content stream: what this connection's connect and voice-refresh runs
    actually saved, and never less than ``classify.PAGE_SIZE``. The constant
    alone was wrong for replies: a provider page asks for 20 ENTRIES, and a
    conversation module can carry several of the user's own replies, so one
    page saves more than 20 (the replies parser in ``x_connector_replies``). The
    floor keeps a connection whose connect predates the counters (or saved
    nothing) on the old one-page rule. Received replies: 0 — connect does not
    walk them (``x_data/connect.py``).
    """
    if stream not in classify.CONTENT_STREAMS:
        return 0
    return max(classify.PAGE_SIZE, saved.get(stream, 0))


def _held(db: Session, connection, streams, coverage: Optional[dict]) -> tuple[dict, dict, dict]:
    """``({stream: rows held}, {content stream: authoritative rows}, {content
    stream: oldest posted_at})``.

    A content stream is always counted here, ONE aggregate each, because
    ``coverage`` totals include placeholders and the thin test must not
    (module docstring). Received replies are read from ``coverage`` when it
    has totals. ``oldest`` has content streams only.
    """
    held: dict = {}
    real: dict = {}
    oldest: dict = {}
    for stream in streams:
        if stream in classify.CONTENT_STREAMS:
            model = classify.MODELS[stream]
            total, authoritative, first = (
                db.query(
                    func.count(model.id),
                    func.count(model.id).filter(~upgradable_clause(model)),
                    func.min(model.posted_at),
                )
                .filter(model.social_connection_id == connection.id)
                .one()
            )
            held[stream], real[stream], oldest[stream] = total or 0, authoritative or 0, first
            continue
        supplied = (coverage or {}).get(stream)
        if isinstance(supplied, dict) and "total" in supplied:
            held[stream] = int(supplied["total"] or 0)
        elif stream == classify.RECEIVED_STREAM:
            from app.services.x_data import received_read

            held[stream] = received_read.coverage(db, connection.id)["total"]
    return held, real, oldest


def _x_count(connection) -> Optional[int]:
    """The account's lifetime post count from its X profile, or None when it is
    not X or the profile never returned metrics (module docstring)."""
    if getattr(connection, "platform", None) != "x":
        return None
    count = getattr(connection, "tweet_count", None)
    return None if count is None else max(int(count), 0)


def _real_content(db: Session, connection, real: dict) -> dict:
    """``{content stream: authoritative rows held}`` — posts plus replies is
    what ``tweet_count`` is compared with. ``real`` carries the streams
    :func:`_held` already counted."""
    parts: dict = {}
    for stream in classify.CONTENT_STREAMS:
        if stream in real:
            parts[stream] = real[stream]
            continue
        model = classify.MODELS[stream]
        parts[stream] = (
            db.query(func.count(model.id))
            .filter(model.social_connection_id == connection.id, ~upgradable_clause(model))
            .scalar()
        ) or 0
    return parts


def _assess(db: Session, connection, streams, coverage: Optional[dict]) -> Optional[dict]:
    """``{missing, held, thin, since}``, or None when
    every served stream was fully imported. On X a known ``tweet_count`` no
    larger than the posts and replies held covers both content streams
    (module docstring)."""
    full, saved = _runs(db, connection)
    missing = [s for s in streams if s not in full]
    if not missing:
        return None
    held, real, oldest = _held(db, connection, missing, coverage)
    count = _x_count(connection)
    if count is not None and any(s in classify.CONTENT_STREAMS for s in missing):
        have = sum(_real_content(db, connection, real).values())
        if count <= have:
            missing = [s for s in missing if s not in classify.CONTENT_STREAMS]
            if not missing:
                return None
            held = {s: n for s, n in held.items() if s in missing}
    thin = {
        s: n for s, n in held.items()
        if real.get(s, n) <= _connect_allowance(s, saved)
    }
    partial = {s: n for s, n in held.items() if s not in thin}
    since = {s: iso(oldest[s]) for s in partial if oldest.get(s) is not None}
    return {"missing": missing, "held": held, "thin": thin, "since": since}


def initial_import_block(db: Session, connection, streams) -> Optional[dict]:
    """``{initial_import_needed, missing_streams, saved, [history_since]}``, or None.

    None: every served stream was covered (a full import, or X's own post
    count). ``initial_import_needed`` is true when a missing stream is thin;
    ``history_since`` (``{stream: iso}``, content streams only) names where a
    partial stream's held history starts.
    """
    found = _assess(db, connection, tuple(streams), None)
    if not found:
        return None
    block: dict = {
        "initial_import_needed": bool(found["thin"]),
        "missing_streams": found["missing"],
        "saved": found["held"],
    }
    if found["since"]:
        block["history_since"] = found["since"]
    return block
