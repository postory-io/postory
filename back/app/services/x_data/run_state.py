"""The run row's lifecycle: progress, cancellation, settlement, reaper.

Split out of ``x_data/runs.py`` (worker A1, x-account-data
's 400-line-per-module rule), on the seam the following audit already uses:
``service.py`` creates and reserves, ``state.py`` moves and settles. What stayed
behind is exactly the create half — the gate, the quote and the insert.

This module BINDS the same rules ``runs.py`` states: one settlement per run,
clamped in SQL; every guarded UPDATE so a late worker cannot revive a landed
run; no autoretry anywhere. ``runs`` re-exports every name here, so
``from app.services.x_data import runs`` remains the one import for callers.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.orm import Session

from app.models.x_import import XImportRun

from . import metric_days, pricing
from .write_fence import bound_lock_wait

logger = logging.getLogger(__name__)

ACTIVE_STATUSES = ("pending", "running")
TERMINAL_STATUSES = ("completed", "partial", "failed", "cancelled")

#: A run the worker never picked up, or one whose worker died without landing it.
STALE_PENDING_MINUTES = 15
STALE_HEARTBEAT_MINUTES = 5


class XDataRunCancelled(Exception):
    """The run was cancelled or reaped mid-walk; settle what was fetched and stop.

    Raised from ``set_progress``, so every page and batch boundary is a
    cancellation point without the pipeline testing for it.
    """


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------- #
# Progress + cancellation
# --------------------------------------------------------------------------- #
def mark_running(db: Session, run_id) -> bool:
    """Claim a pending run. False when it is already terminal or cancelled."""
    now = _now()
    result = db.execute(
        update(XImportRun)
        .where(XImportRun.id == run_id, XImportRun.status == "pending")
        .values(status="running", started_at=now, heartbeat_at=now)
    )
    db.commit()
    return bool(result.rowcount)


def set_progress(
    db: Session,
    run: XImportRun,
    *,
    step: Optional[str] = None,
    pct: Optional[int] = None,
    **counters,
) -> None:
    """Record completed work while active, then stop if cancellation was requested.

    Walkers record fetch evidence (pages) before the archive write fence, then
    record newly saved rows after
    ingestion. These describe separate events: a response arriving after a
    cancellation still incurred provider work, but cannot authorize new rows.

    An active running row with its cancel flag set may record that fetched work
    before raising. A terminal row is never changed: reapers and settlement own
    its final counters. Every archive mutation separately checks live run state
    under lock, so progress accounting never grants permission to write data.
    """
    values: dict = {"heartbeat_at": _now()}
    if step is not None:
        values["progress_step"] = step
    if pct is not None:
        values["progress_pct"] = max(0, min(int(pct), 100))
    for key, amount in counters.items():
        if amount:
            values[key] = getattr(XImportRun, key) + amount
    written = db.execute(
        update(XImportRun)
        .where(XImportRun.id == run.id, XImportRun.status.in_(ACTIVE_STATUSES))
        .values(**values)
        .returning(XImportRun.cancel_requested)
        .execution_options(synchronize_session=False)
    ).first()
    db.commit()
    if written is None:
        raise XDataRunCancelled(f"run {run.id} is no longer active")
    db.refresh(run)
    if written.cancel_requested:
        raise XDataRunCancelled(f"run {run.id} was cancelled")


def request_cancel(db: Session, run: XImportRun) -> XImportRun:
    """Cancel a live run. Pending dies at once; running lands at the next page."""
    bound_lock_wait(db)
    now = _now()
    landed = db.execute(
        update(XImportRun)
        .where(XImportRun.id == run.id, XImportRun.status == "pending")
        .values(
            status="cancelled",
            error_code="cancelled",
            cancel_requested=True,
            credits_charged=Decimal(0),
            completed_at=now,
        )
    )
    landed_pending = bool(landed.rowcount)
    if not landed_pending:
        db.execute(
            update(XImportRun)
            .where(XImportRun.id == run.id, XImportRun.status == "running")
            .values(cancel_requested=True)
        )
    db.commit()
    db.refresh(run)
    if landed_pending:
        # This row just went terminal at 0, so the hold `create_run` settled is
        # now too large. A running run reconciles at `finalize_run` instead —
        # this branch is the only terminal transition that skips it.
        _reconcile_hold(db, run.user_id, run.credit_budget)
    return run


# --------------------------------------------------------------------------- #
# Settlement
# --------------------------------------------------------------------------- #
def finalize_run(
    db: Session,
    run_id,
    *,
    status: str,
    error_code: Optional[str] = None,
    error_message: Optional[str] = None,
    counters: Optional[dict] = None,
    result_json: Optional[dict] = None,
    provider_called: bool = False,
    delivered: bool = False,
    only_if=None,
    reconcile: bool = True,
) -> bool:
    """Land a terminal status and settle the credits — ONCE, guarded.

    Returns whether this call is the one that landed the row.

    ``only_if`` is an extra SQL predicate ANDed into the guarded UPDATE, so a
    caller whose decision to land depends on a column can have that column
    re-read at the moment of the write rather than at selection time (the
    reaper's staleness test). ``reconcile=False`` suppresses the per-owner
    extra-credit reconciliation for a caller that lands many runs at once and
    settles their owners in bulk afterwards.

    Guarded so a late worker cannot revive a cancel the API already landed, and
    so the reaper and the worker racing each other settle exactly one of them.

    The settlement is flat (``pricing.settle_amount``): the whole hold when the
    caller says the run ``delivered`` — a refresh whose profile and posts
    landed, a voice profile that was built — else 0. Every landing that does not
    pass ``delivered=True`` (a failure, a dead token, a cancel, the reaper, the
    soft time limit) bills nothing. ``provider_called`` is kept for callers that
    still pass it and prices nothing any more.
    """
    del provider_called
    bound_lock_wait(db)
    row = db.execute(
        select(
            XImportRun.user_id,
            XImportRun.credit_budget,
            XImportRun.result_json,
        ).where(XImportRun.id == run_id).with_for_update()
    ).first()
    if row is None:
        return False
    counters = dict(counters or {})
    charged = pricing.settle_amount(
        budget=Decimal(str(row.credit_budget or 0)), delivered=delivered,
    )

    values: dict = {
        "status": status,
        "completed_at": _now(),
        "progress_pct": 100,
        "progress_step": "done",
        # Clamped in SQL, not in Python: the check constraint would abort the
        # transaction rather than refuse an excess, and a landing run must land.
        "credits_charged": func.least(charged, XImportRun.credit_budget),
    }
    if error_code:
        values["error_code"] = error_code
    if error_message:
        values["error_message"] = error_message
    if result_json is not None:
        # MERGED, never replaced. `create_run` writes the run's RECORD into this
        # column — `{"streams": [...]}`, plus `{"source_kind": ...}` on a scan —
        # and `_execute` lands `{stream: outcome}` over the same column. A plain
        # assignment destroyed the selected streams on every landing path, which
        # is what made a replies-only autoupdate render "+0 posts · +0 replies"
        # in the drawer's history: both `requested_*` are 0 on a "new" run, so
        # the counter fallback had nothing left to read.
        #
        # A shallow merge is enough because the two writers use disjoint keys —
        # `streams` / `source_kind` at create, `posts` / `replies` at landing —
        # and it keeps this one statement, so a run landing twice is still
        # idempotent. The read is in the same SELECT above, so it costs nothing.
        existing = row.result_json if isinstance(row.result_json, dict) else {}
        values["result_json"] = {**existing, **result_json}
    values.update(counters)
    where = [XImportRun.id == run_id, XImportRun.status.in_(ACTIVE_STATUSES)]
    if only_if is not None:
        where.append(only_if)
    landed = bool(
        db.execute(update(XImportRun).where(*where).values(**values)).rowcount
    )
    if landed:  # the user's webhooks, same commit
        from app.services.webhooks import events as webhook_events

        webhook_events.import_completed(db, run_id)
    db.commit()
    if landed and reconcile:
        _reconcile_hold(db, row.user_id, row.credit_budget)
    if landed:
        # Every archive row this run wrote counts into becomes that day's history
        # row (``metric_days``: never raises, whatever the status — a cancelled or
        # failed walk still read the counts it saved).
        if metric_days.snapshot_run(db, run_id):
            db.commit()
    return landed


# --------------------------------------------------------------------------- #
# The extra-credit ledger
# --------------------------------------------------------------------------- #
def _reconcile_hold(db: Session, user_id, budget) -> None:
    """Re-settle the owner's extra-credit spend row after a run lands.

    ``create_run`` settles the FULL hold the moment the row exists, so the debit
    is visible to every other meter immediately. From a terminal transition on
    the run stops being metered at ``credit_budget`` and starts being metered at
    ``credits_charged``, so that debit is now too
    large. In-window the derived balance repairs itself; the moment the billing
    window rolls, the stale spend row becomes the permanent record. This is the
    same reconciliation every comparable feature already makes at its own
    terminal transition (``tasks/analyzer_errors.py``, the audit and scan cancel
    routes, the three reapers).

    The OWNER is reconciled — ``run.user_id``, never ``initiated_by_user_id``:
    a run on another user's connection bills nobody and holds nothing, which
    is also why a zero budget short-circuits.

    Best-effort, always: a run that cannot land is worse than a stale spend row.
    """
    if not budget or Decimal(str(budget)) <= 0:
        return
    try:
        from app.services.plan_limits import settle_extra_credits_for_user_id

        settle_extra_credits_for_user_id(db, user_id)
    except Exception:
        logger.error(
            "x_data: extra-credit reconciliation failed for user %s",
            user_id, exc_info=True,
        )
        db.rollback()


# --------------------------------------------------------------------------- #
# Reaper
# --------------------------------------------------------------------------- #
def fail_stale_runs(db: Session, *, connection_id=None) -> int:
    """Land runs nobody is working any more, settling what they fetched.

    Imports had no reaper before this: the import route read-repaired at
    create time, which never fires for a scheduled run. A stale hold that is
    never settled is metered at its full budget forever.
    """
    now = _now()
    stale = and_(
        XImportRun.status.in_(ACTIVE_STATUSES),
        or_(
            and_(
                XImportRun.status == "pending",
                XImportRun.created_at < now - timedelta(minutes=STALE_PENDING_MINUTES),
            ),
            and_(
                XImportRun.status == "running",
                func.coalesce(XImportRun.heartbeat_at, XImportRun.started_at, XImportRun.created_at)
                < now - timedelta(minutes=STALE_HEARTBEAT_MINUTES),
            ),
        ),
    )
    query = db.query(XImportRun.id, XImportRun.user_id).filter(stale)
    if connection_id is not None:
        query = query.filter(XImportRun.social_connection_id == connection_id)
    candidates = query.all()
    owners: list = []
    for run_id, owner_id in candidates:
        # `stale` goes INTO the guarded UPDATE. Selecting stale ids and then
        # landing them on `status IN ACTIVE_STATUSES` alone force-settled a
        # worker that heartbeated between the two statements — and this reaper
        # runs synchronously from `create_run` and from the summary GET behind
        # every drawer poll, so it raced live workers many times a minute. The
        # predicate re-reads `heartbeat_at` at the moment of the write; `now` is
        # deliberately the selection's, so the window can only ever shrink.
        if finalize_run(
            db, run_id, status="failed", error_code="stale",
            error_message=(
                "This run stalled and was stopped. Everything it had already "
                "imported is kept — start it again for the rest."
            ),
            only_if=stale, reconcile=False,
        ):
            owners.append(owner_id)
    if owners:
        # One settle per OWNER, not per reaped row — the shape the analyzer
        # reaper uses (`tasks/analyzer.py`).
        try:
            from app.services.plan_limits import settle_extra_credits_for_user_ids

            settle_extra_credits_for_user_ids(db, owners)
        except Exception:
            logger.error(
                "x_data: extra-credit reconciliation failed after reaping",
                exc_info=True,
            )
            db.rollback()
        logger.warning("x_data: reaped %d stale run(s)", len(owners))
    return len(owners)


def reap_stale_runs_once(db: Session) -> int:
    """The beat entry's whole body."""
    return fail_stale_runs(db)


def active_run_for(db: Session, connection_id) -> Optional[XImportRun]:
    return (
        db.query(XImportRun)
        .filter(
            XImportRun.social_connection_id == connection_id,
            XImportRun.status.in_(ACTIVE_STATUSES),
        )
        .order_by(XImportRun.created_at.desc())
        .first()
    )
