"""Heartbeat and orphan recovery for at-most-once chat turns.

``start_agent_task_heartbeat`` beats for the API's own ``sync:`` work (Customize post
preparing its chat); the turn worker beats for its turns from its liveness thread
(``app.turn_worker.liveness``).
"""

import logging
import threading

from app.services.task_redis import (
    TASK_TTL,
    claim_orphan_rescue,
    claim_slotless_orphan_rescue,
    clear_task_keys,
    get_redis,
    release_rescue_hold,
    renew_task_slot,
)

logger = logging.getLogger(__name__)

# A dead run reaches its user about HEARTBEAT_TTL after its last beat (the page's poll, else the
# 15 s sweep): 60 s told a killed Grok turn's user a minute late (tester2). The beat is
# a daemon thread, so blocking model I/O never delays it; 30 s is three missed beats.
HEARTBEAT_INTERVAL = 10
HEARTBEAT_TTL = 30
ORPHAN_AGE = 30
OLD_STALE_AGE = 540
ORPHAN_CLAIM_TTL = 120
ORPHAN_HOLD_TTL = 300
BUSY_TTL = 900
LOST_TURN_ERROR = "The request timed out. Please try again."


def start_agent_task_heartbeat(task_id: str, session_id: str | None = None, user_id: str | None = None):
    """Renew the beat from a daemon thread, including during blocking model I/O."""
    stopped = threading.Event()
    key = f"task:hb:{task_id}"
    seen_key = f"task:hbseen:{task_id}"

    def beat_once() -> None:
        try:
            get_redis().set(key, "1", ex=HEARTBEAT_TTL)
            get_redis().set(seen_key, "1", ex=TASK_TTL * 2)
            if session_id is not None and user_id is not None:
                if not renew_task_slot(user_id, session_id, task_id):
                    logger.warning("Agent task slot no longer owned task=%s session=%s", task_id, session_id)
        except Exception:
            logger.warning("Agent heartbeat write failed task=%s", task_id, exc_info=True)

    def beat() -> None:
        while not stopped.wait(HEARTBEAT_INTERVAL):
            beat_once()

    beat_once()
    thread = threading.Thread(target=beat, name=f"agent-hb-{task_id}", daemon=True)
    thread.start()

    def stop() -> None:
        stopped.set()
        thread.join(timeout=1)
        # Let the 60s TTL expire naturally. Celery can still report STARTED in
        # the short gap before it records FAILURE after this function returns.

    return stop


def stale_reason(state: str, task_id: str, session_id: str, *, unrecorded: bool = False) -> str | None:
    """Whether a turn holding a slot is dead: ``orphan`` (it ran and its beat stopped:
    rescue it) or ``stale`` (queued and can never run). ``state`` is ``turn_queue``'s.

    A turn the turn worker runs is never orphaned here: only the recovery of its dead
    worker's processing list (``turn_recovery``) may close it, because only it reads
    whether the turn already merged (``_turn_outcome``) — a rescue from here would close
    a finished turn as failed. What is left: the API's own ``sync:`` work, by its beat;
    a queued turn, ``stale`` only when it is in neither the queue nor a worker's list (its
    age is no test: a turn may wait in the queue as long as it must); and a slot whose
    turn has no record (``unrecorded``: the send has not enqueued it yet, or the record is
    lost), ``stale`` once the slot is ``OLD_STALE_AGE`` old.
    """
    from app.services import turn_queue

    if task_id.startswith("sync:") and state != turn_queue.RUNNING:
        return None
    r = get_redis()
    if state == turn_queue.RUNNING:
        if not task_id.startswith("sync:"):
            return None
        ttl = r.ttl(f"task:session:{session_id}")
        elapsed = TASK_TTL - ttl if ttl > 0 else TASK_TTL
        if (elapsed > ORPHAN_AGE and r.exists(f"task:hbseen:{task_id}")
                and not r.exists(f"task:hb:{task_id}")):
            return "orphan"
    elif state == turn_queue.QUEUED:
        if unrecorded:  # the send's own steps between taking the slot and the enqueue
            ttl = r.ttl(f"task:session:{session_id}")
            elapsed = TASK_TTL - ttl if ttl > 0 else TASK_TTL
            return "stale" if elapsed > OLD_STALE_AGE else None
        if turn_queue.queued_turn_lost(task_id):
            return "stale"
    return None


def settle_lost_queued(user_id: str, session_id: str, task_id: str) -> bool:
    """A queued turn that can never run ends ``failed``, with its one (unbilled) row — the
    row first: True once it is there (or another reader ended the turn). False when it could
    not be written: the turn stays ``queued`` and the caller keeps its slot (or its worker
    its processing entry), so the next reader settles it. Nothing can claim a lost turn
    meanwhile: its payload is in no list, or its slot is gone."""
    from app.services import turn_queue
    from app.services.turn_finish import bill_turn

    if turn_queue.status(task_id).state not in (turn_queue.QUEUED, turn_queue.FAILED):
        return True
    # Written again on a retry: the row is keyed by the task, a second write is a no-op.
    if not bill_turn(task_id, user_id, session_id, status="failed", error_message="queued turn lost"):
        return False
    if turn_queue.finish(task_id, turn_queue.FAILED, LOST_TURN_ERROR, from_states=(turn_queue.QUEUED,)):
        logger.error("Queued chat turn lost before any worker took it task=%s session=%s", task_id, session_id)
    return True


def queue_orphan_rescue(user_id: str, session_id: str, task_id: str) -> bool:
    """Schedule one rescue off the HTTP thread, then release only this task's slot."""
    if not claim_orphan_rescue(session_id, task_id, ORPHAN_CLAIM_TTL, ORPHAN_HOLD_TTL):
        return False
    try:
        from app.tasks.agent import rescue_orphaned_agent_task

        rescue_orphaned_agent_task.apply_async(args=[session_id, user_id, task_id])
    except Exception:
        release_rescue_hold(session_id, task_id)
        get_redis().delete(f"task:orphaned:{task_id}")
        raise
    clear_task_keys(user_id, session_id, task_id)
    return True


def queue_slotless_orphan_rescue(user_id: str, session_id: str) -> bool:
    """Recover a dead run on the next request even after its slot has expired."""
    task_id = get_redis().get(f"adk:session:busy:{session_id}")
    if not task_id:
        return False
    from app.services import turn_queue

    if get_redis().exists(turn_queue.state_key(task_id)):
        # A turn worker's turn: its dead worker's recovery closes it (stale_reason).
        return False
    if not claim_slotless_orphan_rescue(
        session_id, task_id, max_busy_ttl=BUSY_TTL - ORPHAN_AGE,
        claim_ttl=ORPHAN_CLAIM_TTL, hold_ttl=ORPHAN_HOLD_TTL,
    ):
        return False
    try:
        from app.tasks.agent import rescue_orphaned_agent_task

        rescue_orphaned_agent_task.apply_async(args=[session_id, user_id, task_id])
    except Exception:
        release_rescue_hold(session_id, task_id)
        get_redis().delete(f"task:orphaned:{task_id}")
        raise
    return True


def reclaim_lost_task(user_id: str, session_id: str, task_id: str) -> bool:
    """Rescue a dead runner's drafts before releasing its busy ownership.

    A terminal Celery state is not proof that ``run_agent`` reached its finally:
    SIGKILL and hard timeouts leave the task's own busy key behind. Keep the
    rescue hold until the default-queue worker has flushed drafts and cleared
    that token. An ordinary finished task has no busy key and needs only its
    lingering concurrency slot removed.
    """
    if get_redis().get(f"adk:session:busy:{session_id}") == task_id:
        return queue_orphan_rescue(user_id, session_id, task_id)
    return clear_task_keys(user_id, session_id, task_id)
