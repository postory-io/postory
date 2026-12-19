"""The orphaned chat turn's rescue, on the default worker queue.

Chat turns themselves run on the turn worker (``python -m app.turn_worker``),
not in Celery; this task closes a turn whose run was lost (its worker died, or
the previous release's Celery turn lost its beat) with what it already produced.
"""

import logging

from app.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(
    bind=True,
    name="app.tasks.rescue_orphaned_agent_task",
    queue="celery",
    ignore_result=True,
    max_retries=3,
)
def rescue_orphaned_agent_task(self, session_id: str, user_id: str, task_id: str) -> None:
    """Recover output from a lost agent worker on the default worker queue."""
    from app.services.agent_orphan_rescue import (
        QueuedDeltaFlushFailure, TranscriptRescueFailure, rescue_orphaned_run,
    )
    from app.services.turn_finish import TurnNotSettled

    try:
        rescue_orphaned_run(
            session_id, user_id, task_id,
            final_attempt=self.request.retries >= self.max_retries,
        )
    except (QueuedDeltaFlushFailure, TranscriptRescueFailure, TurnNotSettled) as exc:
        raise self.retry(exc=exc, countdown=60)
