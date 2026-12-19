"""Everything the Data drawer, the Data page and the connector card read.

Three surfaces, three shapes:

* ``summary`` — the Data page's ``GET /data`` payload: totals, coverage, when
  the account was last refreshed, the live run, the last run, prices and the
  balance. One connection.
* ``list_content`` — the Data page's keyset feed, per stream. It and the row
  serialisers now LIVE in ``content.py`` and are re-exported below; the split
  happened when the free-text search pushed this file past the 500-line cap.
* ``data_summaries_for_connections`` — the connector card's one-liner, for EVERY
  connection in the accounts list, in **one** query. The accounts page polls that
  list once a second while a connection is processing, so a query per card is not
  acceptable. It and its aggregate statement now LIVE in
  ``card_digest.py`` and are re-exported below; the split happened when this file
  reached the 500-line cap.

The item serialisers moved here from ``x_import_service``; ``x_import_mcp``
re-imports them through the façade, and the MCP tool shapes are unchanged —
which is why they are re-exported from this module rather than moved out of it.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.x_import import XImportRun
from app.services.voice_profile import voice_ready

from . import pricing, received_read, runs
from .classify import (
    MODELS as _MODELS,
    platform_streams,
    selected_streams,
)

# The Data page's feed — the row serialisers, the text filter and the keyset
# page — lives in `content.py` (split out when the search pushed
# this file past the cap). Re-exported because `read.list_content` and
# `read.serialize_post` are the names the routes, the `x_data` package façade
# and `x_import_service` have always imported.
from .content import (  # noqa: F401
    _coverage,
    list_content,
    serialize_post,
    serialize_reply,
    text_match_clause,
)

# The accounts list's one aggregate query — split out when this file
# reached the cap. Re-exported because `read.data_summaries_for_connections` is
# the spelling the route, the `x_data` package façade and the tests use. Safe at
# module scope in this direction only: `card_digest` reaches back for
# `paused_reason` from inside the function, never at import time.
from .card_digest import data_summaries_for_connections  # noqa: F401


# --------------------------------------------------------------------------- #
# The archive, asked the cheapest question there is
# --------------------------------------------------------------------------- #
def archive_is_empty(db: Session, connection_id) -> bool:
    """True when this connection's X archive holds no posts and no replies.

    Moved here from ``x_connector.py`` — that module is over the
    500-line cap and this is a question about the
    archive, which is this package's. Two callers, both asking "did the connect
    actually deliver anything": ``x_connector.retry_x_analysis`` (may this
    connection be retried?) and ``execute._land_connect_refused_by_live_run``
    (does a refused connect leave the user with something to look at?).
    """
    from app.models.x_import import XImportedPost, XImportedReply

    for model in (XImportedPost, XImportedReply):
        exists = (
            db.query(model.id)
            .filter(model.social_connection_id == connection_id)
            .first()
        )
        if exists is not None:
            return False
    return True


# --------------------------------------------------------------------------- #
# Run serialiser
# --------------------------------------------------------------------------- #
def source_kind_of(run: XImportRun) -> Optional[str]:
    """Which product caused this run — ``audit``, ``recovery``, or None.

    ``scan_hook.ingest_scan_snapshot`` stamps its caller into
    ``result_json["source_kind"]`` (``audit`` from ``tasks/analyzer.py``;
    ``recovery`` on old rows of a retired account scan),
    so the origin has
    always been on the row — it just never left the detail route, and the
    history list could only ever say "Scan" for a run another product started.

    Read defensively on purpose: ``result_json`` is ``{"source_kind": …,
    "streams": […]}`` on a scan row, and a walked run MERGES its per-stream
    outcomes into the same dict at ``finalize_run`` — so ``{"streams": […],
    "posts": {…}, "replies": {…}}`` — while a row that never got that far has it
    NULL. (Until 2026-09-11 the landing REPLACED the column, which is the defect
    this paragraph used to document.)
    """
    data = run.result_json
    if not isinstance(data, dict):
        return None
    value = data.get("source_kind")
    return value if isinstance(value, str) and value else None


def streams_of(run: XImportRun) -> Optional[list[str]]:
    """Which streams the user picked for this run, or None if the row cannot say.

    On the BASE payload, not ``detail``: the history list never ships
    ``result_json`` (a page of 50 runs would carry every stop reason of every
    stream), so without this field the drawer's history had to guess the
    selection from the counters — and on a "new data" run both ``requested_*``
    are 0 whatever was ticked. A run created before the field existed still
    returns None, which is the frontend's cue to fall back to that inference.
    """
    chosen = selected_streams(run.result_json)
    return list(chosen) if chosen else None


def removed_of(run: XImportRun, stream: str) -> int:
    """``result_json[stream]["removed"]`` — 0 when the walk did not prune."""
    outcome = (run.result_json or {}).get(stream) if isinstance(run.result_json, dict) else None
    value = outcome.get("removed") if isinstance(outcome, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _count_of(value) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def refreshed_of(run: XImportRun) -> int:
    """``result_json["posts"]["refreshed"]`` — held posts whose numbers this walk re-read."""
    data = run.result_json if isinstance(run.result_json, dict) else {}
    outcome = data.get("posts")
    return (_count_of(outcome.get("refreshed")) if isinstance(outcome, dict) else None) or 0


def followers_of(run: XImportRun) -> Optional[int]:
    """``result_json["followers"]`` — the follower count this refresh recorded, or None."""
    data = run.result_json if isinstance(run.result_json, dict) else {}
    return _count_of(data.get("followers"))


def serialize_run(run: XImportRun, *, detail: bool = False) -> dict:
    """The run shape §7 pins. ``detail`` adds the fields only the poll needs."""
    out = {
        "id": str(run.id),
        "kind": run.kind,
        "trigger": run.trigger,
        "mode": run.mode,
        "status": run.status,
        "requested_posts": run.requested_posts,
        "requested_replies": run.requested_replies,
        "requested_received_replies": run.requested_received_replies or 0,
        "progress": {
            "step": run.progress_step,
            "pct": run.progress_pct,
            "pages": (run.pages_posts or 0) + (run.pages_replies or 0)
            + (run.pages_received_replies or 0),
            "posts": run.new_posts or 0,
            "replies": run.new_replies or 0,
            "received_replies": run.new_received_replies or 0,
        },
        "new_posts": run.new_posts or 0,
        "new_replies": run.new_replies or 0,
        "new_received_replies": run.new_received_replies or 0,
        # Rows the walk deleted because X no longer shows them (`x_data/prune.py`).
        "removed_posts": removed_of(run, "posts"),
        "removed_replies": removed_of(run, "replies"),
        # BASE, for the Activity row and the finish toast: what a refresh that
        # saved nothing new still did — re-read the posts' numbers, the followers.
        "refreshed_posts": refreshed_of(run),
        "followers": followers_of(run),
        "credit_budget": float(run.credit_budget or 0),
        "credits_charged": float(run.credits_charged or 0),
        "error_code": run.error_code,
        # BASE, not detail: the history LIST is the surface a
        # user reads to find out why a run failed, and it never asks for
        # `detail` — so a reason only in detail would leave a red row with no reason.
        # Every writer of this column stores a user-safe sentence
        # (`run_state.finalize_run`'s callers in `execute.py`, `runs.py`,
        # `tasks/x_import.py`), never raw exception text, which is what makes it
        # safe on a list nobody filters.
        "error_message": run.error_message,
        "source_id": str(run.source_id) if run.source_id else None,
        # BASE, not detail: the history list is the surface that has to name the
        # product behind a `scan` row, and it never asks for `detail`.
        "source_kind": source_kind_of(run),
        # Same reason: the history row states what the run brought back per
        # stream, so it has to know which streams the run walked.
        "streams": streams_of(run),
        "created_at": run.created_at,
        "started_at": run.started_at,
        "completed_at": run.completed_at,
    }
    if detail:
        out["result_json"] = run.result_json
        out["cancel_requested"] = bool(run.cancel_requested)
    return out


# --------------------------------------------------------------------------- #
# The drawer summary
# --------------------------------------------------------------------------- #
def _last_terminal_run(db: Session, connection_id: UUID) -> Optional[XImportRun]:
    return (
        db.query(XImportRun)
        .filter(
            XImportRun.social_connection_id == connection_id,
            XImportRun.status.in_(runs.TERMINAL_STATUSES),
        )
        .order_by(XImportRun.created_at.desc())
        .first()
    )


def summary(db: Session, connection, *, actor) -> dict:
    """``GET /{connection_id}/data`` — everything the Data page paints on open."""
    from app.services.plan_limits import credits_remaining
    from app.services.access import is_read_only

    # Deferred: `refresh` imports `execute`, which imports this package's
    # walkers; the summary is the only reader here.
    from . import refresh

    coverage = _coverage(db, connection.id)
    coverage["received_replies"] = received_read.coverage(db, connection.id)
    active = runs.active_run_for(db, connection.id)
    last = _last_terminal_run(db, connection.id)
    owner = actor is not None and actor.id == connection.user_id
    balance = credits_remaining(db, actor) if owner else None
    read_only = bool(owner and is_read_only(actor))
    refreshed = refresh.refreshed_at(db, connection)
    prices = pricing.prices_payload(charged=owner)

    can_run, reason = _can_run(active=active, owner=owner, read_only=read_only)
    return {
        "totals": {
            "posts": coverage["posts"]["total"],
            "replies": coverage["replies"]["total"],
            "received_replies": coverage["received_replies"]["total"],
            "last_updated_at": _last_updated(coverage),
        },
        "coverage": coverage,
        "active_run": serialize_run(active, detail=True) if active else None,
        "last_run": serialize_run(last) if last else None,
        "voice_refreshed_at": connection.voice_refreshed_at,
        # THE gate the writer follows (`voice_profile.voice_ready`: the user's own
        # profile, or enough posts by `voice_corpus.voice_corpus_counts`:
        # archive posts with text). The archive total counts media-only
        # posts too, which the style profile cannot read.
        "voice_ready": voice_ready(db, connection),
        # What a refresh and a style rebuild cost, from the one builder
        # (`pricing.prices_payload`); its retired per-item keys stay off the page.
        "prices": {key: prices[key] for key in ("refresh", "voice_refresh", "charged")},
        # Which streams this account's platform walks (`classify`): the drawer
        # offers only these.
        "platform": connection.platform,
        "streams": list(platform_streams(connection.platform)),
        "balance": balance,
        "can_run": {"ok": can_run, "reason": reason},
        # The account's ONE freshness stamp (`refresh.refreshed_at`): the start of
        # its last successful refresh. Per-stream freshness went with the import.
        "refreshed_at": refreshed,
        "next_free_at": _next_free(refreshed),
    }


def _next_free(refreshed: Optional[datetime]) -> Optional[datetime]:
    """Until when a refresh is the free cache, or None once it costs."""
    from . import refresh

    return refreshed + refresh.CACHE_TTL if refresh.is_fresh(refreshed) else None


def _last_updated(coverage: dict):
    """When the ARCHIVE last gained something. Content only, on purpose."""
    stamps = [coverage[s]["newest_at"] for s in _MODELS if coverage[s].get("newest_at")]
    return max(stamps) if stamps else None


def _can_run(*, active, owner: bool, read_only: bool) -> tuple[bool, Optional[str]]:
    if active is not None:
        return False, "active_run"
    if read_only:
        return False, "read_only"
    return True, None
