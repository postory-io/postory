"""Enqueue webhook deliveries only after the OUTERMOST commit of the session
that wrote them (``events.emit``): never at a SAVEPOINT's release, never after
a rollback took their rows. A missed enqueue is caught by the 60 s sweep: the
row is due from the start."""

from __future__ import annotations

import logging

from sqlalchemy import event as sa_event
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

_PENDING_KEY = "webhook_deliveries_to_enqueue"
_COMMITTED_KEY = "webhook_savepoints_committed"
_LISTENING_KEY = "webhook_enqueue_listening"


def _owner(txn):
    """The transaction a delivery's rows live or die with: the innermost
    SAVEPOINT, else the root (a flush's internal subtransaction is skipped)."""
    while txn is not None and not txn.nested and txn.parent is not None:
        txn = txn.parent
    return txn


def _after_commit(session: Session) -> None:
    """Fires on a SAVEPOINT's release too: those ids wait for their parent
    (``_after_transaction_end``); only the root's commit enqueues."""
    nested = session.get_nested_transaction()
    if nested is not None:
        if session.info.get(_PENDING_KEY):
            session.info.setdefault(_COMMITTED_KEY, set()).add(nested)
        return
    pending = session.info.get(_PENDING_KEY) or {}
    ids = [delivery_id for owned in pending.values() for delivery_id in owned]
    pending.clear()
    if not ids:
        return
    try:
        from app.tasks.webhooks import deliver_webhook

        for delivery_id in ids:
            deliver_webhook.delay(str(delivery_id))
    except Exception:  # noqa: BLE001 — the sweep sends what was not enqueued
        logger.error("Webhook delivery enqueue failed; the sweep will send it", exc_info=True)


def _after_transaction_end(session: Session, txn) -> None:
    """A released SAVEPOINT hands its ids to its parent; a rolled-back one, or
    a root that ends without commit, drops them (their rows are gone)."""
    committed = session.info.get(_COMMITTED_KEY) or set()
    released = txn in committed
    committed.discard(txn)
    pending = session.info.get(_PENDING_KEY)
    if txn.parent is None:
        committed.clear()
        if pending:
            pending.clear()
    elif txn.nested and pending:
        ids = pending.pop(txn, [])
        if released and ids:
            pending.setdefault(_owner(txn.parent), []).extend(ids)


def enqueue_after_commit(db: Session, ids: list) -> None:
    """Send ``ids`` once the outermost transaction commits — never at a
    SAVEPOINT's release, never after a rollback that took their rows."""
    if not db.info.get(_LISTENING_KEY):
        db.info[_LISTENING_KEY] = True
        sa_event.listen(db, "after_commit", _after_commit)
        sa_event.listen(db, "after_transaction_end", _after_transaction_end)
    owner = _owner(db.get_nested_transaction() or db.get_transaction())
    db.info.setdefault(_PENDING_KEY, {}).setdefault(owner, []).extend(ids)
