"""Celery beat sweep (15 s) for chat turns no one is watching.

A dead turn is settled when the chat page polls its status (``sessions.tasks.task_status``),
but a user who closed the tab never polls, so this sweep does for every turn what the
page would, and what only it does for the turn queue (``turn_recovery``):

1. renew the slot of every turn still waiting in ``turns:queue``;
2. close each Stop of a queued turn its request left half-done (``turn:cancel_pending``);
3. settle the processing list of each turn worker whose liveness key lapsed — merged
   turns billed and closed, never-claimed ones requeued, the rest rescued;
4. run the status check (and its rescue) for every session holding a chat slot;
5. end each ``generate_post`` request whose files job died (``mcp.generation_media.recover_lost``).
"""

import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(name="app.tasks.agent_orphan_sweep.sweep_orphaned_turns")
def sweep_orphaned_turns() -> int:
    """The steps above; the number of turns it found dead (settled or rescued)."""
    from app.mcp.generation_media import recover_lost
    from app.services import turn_recovery
    from app.services.sessions.tasks import task_status
    from app.services.task_redis import get_redis

    settled = 0
    for step in (turn_recovery.renew_queued_slots, turn_recovery.finish_pending_cancels):
        try:
            step()
        except Exception:  # noqa: BLE001 — the steps below still run
            logger.exception("[SWEEP] %s failed", step.__name__)
    try:
        settled += turn_recovery.recover_dead_workers()
    except Exception:  # noqa: BLE001
        logger.exception("[SWEEP] dead-worker recovery failed")
    slots = []
    redis = get_redis()
    for key in redis.scan_iter(match="task:user:*", count=200):
        user_id = str(key).split("task:user:", 1)[-1]
        slots += [(user_id, str(session_id)) for session_id in redis.smembers(key)]
    for user_id, session_id in slots:
        try:
            if task_status(user_id, session_id).status == "failed":
                settled += 1
        except Exception:  # noqa: BLE001 — one session's failure never stops the sweep
            logger.exception("[SWEEP] status check failed session=%s", session_id)
    try:
        recover_lost()
    except Exception:  # noqa: BLE001
        logger.exception("[SWEEP] lost generation files not recovered")
    if settled:
        logger.info("[SWEEP] %d chat turn(s) settled", settled)
    return settled
