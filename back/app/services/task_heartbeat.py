"""Write the one-row-per-task liveness marker (see models/task_heartbeat.py).

Contract for callers: this never raises and never changes what the task returns.
A heartbeat that cannot be written is a monitoring failure, not a delivery
failure — an email sweep must not die because the marker table is unreachable.
The failure still reaches product analytics through ``logger.error(exc_info=True)``.
"""

from __future__ import annotations

import logging

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert

from app.database import SessionLocal
from app.models.task_heartbeat import TaskHeartbeat

logger = logging.getLogger(__name__)

_ERROR_MAX = 500


def record_heartbeat(task_name: str, *, ok: bool, error: str | None = None) -> None:
    """Upsert the heartbeat row for ``task_name``.

    Opens its own short session rather than borrowing the task's: the task's
    session is routinely rolled back on the failure path, which is exactly the
    path whose heartbeat matters most.
    """
    try:
        trimmed = (error or "")[:_ERROR_MAX] if not ok else None
        with SessionLocal() as db:
            stmt = insert(TaskHeartbeat).values(
                task_name=task_name[:120],
                last_fired_at=func.now(),
                last_ok_at=func.now() if ok else None,
                runs=1,
                last_error=trimmed,
            )
            updates = {
                "last_fired_at": func.now(),
                "runs": TaskHeartbeat.__table__.c.runs + 1,
            }
            if ok:
                updates["last_ok_at"] = func.now()
            else:
                updates["last_error"] = trimmed
            db.execute(
                stmt.on_conflict_do_update(
                    index_elements=[TaskHeartbeat.__table__.c.task_name],
                    set_=updates,
                )
            )
            db.commit()
    except Exception:
        logger.error(
            "Could not record task heartbeat for %s",
            task_name,
            exc_info=True,
            extra={"failure_kind": "task_heartbeat_write_failed"},
        )
