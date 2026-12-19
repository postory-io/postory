"""Beat ``check-auto-plugs``: every 60 s, the Auto-plug runs whose check is due.

The rules — the schedule, the lease, exactly-once sends, the reply pace —
are ``services/plugs/check.py``; this is only the session and the time budget
around one tick. A tick stops taking new runs after ``BUDGET_SECONDS`` and
gives the rest back for the next one.
"""

from __future__ import annotations

import logging
import time

from celery import shared_task

from app.database import SessionLocal
from app.services.llm.litellm_clients import run_closing
from app.services.plugs import check

logger = logging.getLogger(__name__)

TASK_NAME = "app.tasks.auto_plug.check_auto_plugs"
#: Start no run past this many seconds into the tick (each takes up to ~3 calls).
BUDGET_SECONDS = 50


@shared_task(
    name=TASK_NAME,
    ignore_result=True,
    soft_time_limit=check.TASK_HARD_LIMIT_SECONDS - 10,
    time_limit=check.TASK_HARD_LIMIT_SECONDS,
)
def check_auto_plugs() -> dict:
    """Claim the due runs and give each its turn."""
    started = time.monotonic()
    db = SessionLocal()
    done = 0
    try:
        token, ids = check.claim_due(db)
        for index, run_id in enumerate(ids):
            if time.monotonic() - started > BUDGET_SECONDS:
                for rest in ids[index:]:
                    check.release(db, rest, token)
                break
            try:
                run_closing(check.process(db, run_id, token))
                done += 1
            except Exception:
                db.rollback()
                logger.error("Auto-plug run %s failed its turn", run_id, exc_info=True)
                check.release(db, run_id, token)
        return {"claimed": len(ids), "processed": done}
    finally:
        db.close()
