"""The approval of a pending connector write: one winner, the stored call, once.

The card's Approve or Deny arrives in a NEW turn with a NEW ``call_id`` (the
execution claim) and that CURRENT turn: the running-turn check and the per-turn
limit apply to it; the originating turn is only recorded on the pending row.

``pending`` -> ``approved`` (compare-and-set, the ``call_id`` recorded; a second
or concurrent approval finds it taken) -> ``executing`` (the call log row
claimed) -> ``done`` with the outcome stored on the row. A retry of the same
``call_id`` returns that outcome; any later approval of the same pending row
answers ``already_decided`` with it. Nothing restarts the write: an
``executing`` row with no outcome (a crash, a timeout) answers
``outcome_unknown``.

Before the claim, the card is checked against now: a tool whose approved hash
is not the one the card was made under, a tool gone, or a connection reconnected
(another ``identity``) makes it ``stale`` (``approval_stale``); past its hour it
is ``expired``. A connection turned off, out of the chat or needing a reconnect
refuses without spending the card (the user may fix it and approve again).
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, replace

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.tool_connector import ToolConnection, ToolConnectorCall, ToolConnectorPendingCall
from app.services.loop_safe_locks import run_off_loop
from app.services.tool_connectors import broker
from app.services.tool_connectors.broker import (
    DENIED,
    REFUSED,
    STARTED,
    UNKNOWN,
    Prepared,
    Refusal,
    _outcome,
    _session,
)

logger = logging.getLogger(__name__)

PENDING, APPROVED, EXECUTING, DONE, STALE, EXPIRED = "pending", "approved", "executing", "done", "stale", "expired"
DECISIONS = ("approve", "deny")


@dataclass(frozen=True)
class _Run:
    prep: Prepared
    args: dict
    tool_hash: str


def _cas(db: Session, pending_id: uuid.UUID, src: str, **values) -> bool:
    """``src`` -> ``values['status']`` on one row, atomically; True for the winner."""
    count = db.query(ToolConnectorPendingCall).filter(
        ToolConnectorPendingCall.id == pending_id, ToolConnectorPendingCall.status == src,
    ).update(values, synchronize_session=False)
    return count == 1


def _stored(row: ToolConnectorPendingCall) -> dict:
    if row.outcome_json:
        return {**row.outcome_json, "replayed": True}
    return _outcome(UNKNOWN, "outcome_unknown", pending_id=str(row.id))


def _mark_origin(db: Session, row: ToolConnectorPendingCall, decision: str, status: str,
                 code: str | None = None) -> None:
    """The call that asked: its card's end, so Activity shows it finished (never "Waiting")."""
    db.query(ToolConnectorCall).filter(ToolConnectorCall.call_id == row.origin_call_id).update(
        {"decision": decision, "status": status, "error_code": code}, synchronize_session=False)


def _claim(user_id: uuid.UUID, session_id: str, turn_id: str, pending_id: uuid.UUID, call_id: uuid.UUID,
           decision: str) -> dict | _Run:
    """Everything before the network, in one thread: the outcome to answer, or the run."""
    with _session() as db:
        row = db.query(ToolConnectorPendingCall).filter(
            ToolConnectorPendingCall.id == pending_id, ToolConnectorPendingCall.user_id == user_id,
        ).one_or_none()
        if row is None or row.session_id != session_id:
            return _outcome(REFUSED, "pending_not_found", pending_id=str(pending_id))
        if row.exec_call_id == call_id:
            return _stored(row)
        if row.status != PENDING:
            return _outcome(REFUSED, "already_decided", pending_id=str(row.id), previous=row.outcome_json)
        try:
            active = broker._turn_checks(db, user_id, session_id, turn_id, call_id)
        except Refusal as refusal:
            return _outcome(REFUSED, refusal.code, pending_id=str(row.id))
        now = broker._now()
        claim = {"exec_call_id": call_id, "approval_turn_id": turn_id[:128], "decided_at": now}
        if decision == "deny":
            outcome = _outcome(DENIED, None, pending_id=str(row.id))
            if not _cas(db, row.id, PENDING, status="denied", outcome_json=outcome, **claim):
                db.rollback()
                return _outcome(REFUSED, "already_decided", pending_id=str(row.id))
            _mark_origin(db, row, "denied", DENIED)
            db.commit()
            return outcome
        if row.expires_at <= now:
            outcome = _outcome(REFUSED, "approval_expired", pending_id=str(row.id))
            if _cas(db, row.id, PENDING, status=EXPIRED, outcome_json=outcome, decided_at=now):
                _mark_origin(db, row, EXPIRED, EXPIRED, "approval_expired")
            db.commit()
            return outcome
        conn = db.query(ToolConnection).filter(
            ToolConnection.id == row.connection_id, ToolConnection.user_id == user_id,
        ).with_for_update(read=True).one_or_none()
        tool = next((t for t in (conn.tools_snapshot or []) if t["name"] == row.tool), None) if conn else None
        if conn is None or conn.identity != row.connection_identity or tool is None \
                or tool.get("hash") != row.tool_hash:
            outcome = _outcome(REFUSED, "approval_stale", pending_id=str(row.id))
            if _cas(db, row.id, PENDING, status=STALE, outcome_json=outcome, decided_at=now):
                _mark_origin(db, row, STALE, STALE, "approval_stale")
            db.commit()
            return outcome
        try:
            conn, tool = broker._usable(db, user_id, row.connection_id, active, tool_name=row.tool)
        except Refusal as refusal:
            db.rollback()
            return _outcome(REFUSED, refusal.code, pending_id=str(row.id))
        # The run is built from the connection as checked, while its row is still locked
        # (a commit expires the ORM objects: a reload could read a concurrent reconnect's
        # new identity). The card's own identity rides along into the token read and the call.
        run = _Run(replace(broker._prepared(conn, tool, needs_approval=False), identity=row.connection_identity),
                   dict(row.args_json), row.tool_hash)
        if not _cas(db, row.id, PENDING, status=APPROVED, **claim):
            db.rollback()
            return _outcome(REFUSED, "already_decided", pending_id=str(row.id))
        try:
            db.commit()
        except IntegrityError:  # this call_id already claimed another pending row
            db.rollback()
            return _outcome(REFUSED, "call_id_conflict", pending_id=str(row.id))
        return run


def _begin(user_id: uuid.UUID, session_id: str, turn_id: str, pending_id: uuid.UUID, call_id: uuid.UUID,
           run: _Run) -> dict | None:
    """``approved`` -> ``executing`` with the execution's call-log row claimed; an
    outcome when the claim fails (the card goes back to ``pending``)."""
    with _session() as db:
        broker.checks.lock_chat(db, session_id)  # an equal automatic write asked now sees this row (same_write)
        db.add(ToolConnectorCall(
            user_id=user_id, call_id=call_id, session_id=session_id[:128], turn_id=turn_id[:128],
            connection_id=run.prep.connection_id, connection_name=run.prep.connection_name,
            tool=run.prep.tool["name"][:128], kind=run.prep.kind, decision="approved", status=STARTED,
            args_hash=broker.results.args_hash(run.args),
        ))
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            _cas(db, pending_id, APPROVED, status=PENDING, exec_call_id=None, approval_turn_id=None, decided_at=None)
            db.commit()
            return _outcome(REFUSED, "call_id_conflict", pending_id=str(pending_id))
        _cas(db, pending_id, APPROVED, status=EXECUTING)
        db.commit()
        return None


def _store(pending_id: uuid.UUID, outcome: dict) -> None:
    with _session() as db:
        _cas(db, pending_id, EXECUTING, status=DONE, outcome_json=outcome)
        row = db.get(ToolConnectorPendingCall, pending_id)
        if row is not None:
            _mark_origin(db, row, "approved", APPROVED)
        db.commit()


async def approve_pending(*, user_id: uuid.UUID, session_id: str, turn_id: str, pending_id: uuid.UUID,
                          call_id: uuid.UUID, decision: str) -> dict:
    """The user's Approve or Deny of a pending call (``decision`` in :data:`DECISIONS`)."""
    if decision not in DECISIONS:
        return _outcome(REFUSED, "pending_not_found", pending_id=str(pending_id))
    session_id, turn_id = broker.mcp_client.clean(session_id), broker.mcp_client.clean(turn_id)
    step = await run_off_loop(_claim, user_id, session_id, turn_id, pending_id, call_id, decision)
    if isinstance(step, dict):
        return step
    failed = await run_off_loop(_begin, user_id, session_id, turn_id, pending_id, call_id, step)
    if failed is not None:
        return failed
    try:
        outcome = await broker._execute(step.prep, user_id, step.args, call_id=call_id, decision="approved",
                                        expected_hash=step.tool_hash)
    except Exception:  # _execute raises nothing it knows of; the write may have run all the same
        logger.exception("Tool connector approved call failed: pending=%s", pending_id)
        outcome = _outcome(UNKNOWN, "outcome_unknown", call_id=str(call_id))
    outcome = {**outcome, "pending_id": str(pending_id)}
    try:
        await run_off_loop(_store, pending_id, outcome)
    except Exception:
        # Keep the card closed even when its outcome cannot be stored: never ``executing``.
        logger.exception("Tool connector approval outcome not stored: pending=%s", pending_id)
        unknown = {**_outcome(UNKNOWN, "outcome_unknown", call_id=str(call_id)), "pending_id": str(pending_id)}
        await run_off_loop(_store, pending_id, unknown)
    return outcome
