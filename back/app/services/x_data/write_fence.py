"""Short database-only archive write fences, shared by every X-data writer.

Order: lineage advisory transaction lock, then (for imports) run row lock.
Provider fetches and embedding happen before entry. Commit/rollback releases
both locks; the five-second transaction-local timeout prevents an abandoned
writer from tying up another request indefinitely. A reset cannot pass the
active-run check while a new run is being created or a batch is committing.
"""
from __future__ import annotations

import hashlib

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.x_import import XImportRun
from app.services import edition_data


def bound_lock_wait(db: Session):
    db.execute(text("SET LOCAL lock_timeout = '5s'"))


def lock_lineage(db: Session, *, account_user_id, platform, owner_platform_user_id):
    value = f"x-data:{account_user_id}:{platform}:{owner_platform_user_id}"
    key = int.from_bytes(hashlib.sha256(value.encode()).digest()[:8], "big", signed=True)
    bound_lock_wait(db)
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})


def lock_connection(db: Session, connection):
    lock_lineage(
        db, account_user_id=connection.user_id, platform=connection.platform,
        owner_platform_user_id=connection.platform_user_id,
    )


def require_active_run(db: Session, run_id, *, connection_id=None):
    """Read live state under the same row lock used by cancel and settlement."""
    from .run_state import ACTIVE_STATUSES, XDataRunCancelled

    row = db.execute(
        select(XImportRun.status, XImportRun.cancel_requested, XImportRun.social_connection_id)
        .where(XImportRun.id == run_id).with_for_update()
    ).first()
    if (row is None or row.status not in ACTIVE_STATUSES or row.cancel_requested
            or (connection_id is not None and row.social_connection_id != connection_id)):
        raise XDataRunCancelled(f"run {run_id} no longer permits archive writes")


def snapshot_survives_reset(db: Session, connection_id, stream, observed_at=None):
    """Under the lineage lock, reject snapshots older than the latest removal.

    Donation callers provide their source run's creation time; writeback uses
    the delivery time. An unidentifiable old snapshot fails closed after a
    removal. A new explicit import always has its own live run fence instead.
    """
    query = select(XImportRun.id).where(
        XImportRun.social_connection_id == connection_id,
        XImportRun.kind == "reset", XImportRun.status == "completed",
        XImportRun.result_json["streams"].contains([stream]),
    )
    if observed_at is not None:
        query = query.where(XImportRun.completed_at >= observed_at)
    return db.execute(query.limit(1)).first() is None


def snapshot_started_at(db: Session, connection, source_id, source_kind):
    """Resolve source metadata locally; never reach back into a provider."""
    return edition_data.started_at(db, connection, source_id, source_kind)


def fence_content_batch(db, connection, stream, run_id, observed_at):
    lock_connection(db, connection)
    if run_id is not None:
        require_active_run(db, run_id, connection_id=connection.id)
        return True
    return snapshot_survives_reset(db, connection.id, stream, observed_at)
