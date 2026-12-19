"""Celery beat sweep for connect-time analyses orphaned by a restart/deploy.

The analyses run as in-process FastAPI BackgroundTasks, so a redeploy kills
them with no error written anywhere; this is the safety net that turns those
permanently-"processing" rows into a retryable error state (and the product analytics
alert that it happened). See ``app.services.connection_analysis_reaper``.
"""

import logging

from celery import shared_task
from sqlalchemy.exc import OperationalError, ProgrammingError

from app.database import SessionLocal
from app.services.connection_analysis_reaper import mark_stale_connection_analyses

logger = logging.getLogger(__name__)

# Consecutive DB failures before the skip escalates from warning (invisible to
# Product analytics) to ERROR. One or two is a deploy-window blip; three in a row is
# 15 minutes of a dead reaper — exactly the silent-orphan state it exists to
# prevent. Worker-process state: a restart resets it, which is fine (a real
# persistent failure re-accumulates within three ticks).
_ESCALATE_AFTER_FAILURES = 3
_consecutive_failures = 0


@shared_task(name="app.tasks.connection_reaper.reap_stale_connection_analyses")
def reap_stale_connection_analyses() -> int:
    """Fail connection analyses orphaned by a dead/restarted backend."""
    global _consecutive_failures
    db = SessionLocal()
    try:
        reaped = mark_stale_connection_analyses(db)
        _consecutive_failures = 0
        return reaped
    except (ProgrammingError, OperationalError) as e:
        # Beat fires this inside deploy windows too; a mid-migration schema
        # mismatch or DB blip self-heals on the next tick — keep those out of
        # error tracking, but page once the failure is clearly persistent.
        _consecutive_failures += 1
        log = (
            logger.error
            if _consecutive_failures >= _ESCALATE_AFTER_FAILURES
            else logger.warning
        )
        log(
            "reap_stale_connection_analyses failed %d consecutive time(s) — "
            "orphaned analyses are NOT being recovered while this persists: %s",
            _consecutive_failures,
            e,
        )
        db.rollback()
        return 0
    finally:
        db.close()
