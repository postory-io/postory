"""Serialize Studio state edits against agent turns and other edits."""

import logging
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from uuid import uuid4

import anyio
from fastapi import HTTPException, status

from app.services.coded_http_error import CodedHTTPException, GENERATION_IN_PROGRESS, SAVE_UNAVAILABLE
from app.services.task_redis import (
    acquire_edit_lease,
    edit_lease_owned,
    get_session_task,
    release_edit_lease,
    renew_edit_lease,
)
from app.services.agent_task_liveness import (
    queue_orphan_rescue, queue_slotless_orphan_rescue, reclaim_lost_task, stale_reason,
)
from app.services.loop_safe_locks import run_off_loop

logger = logging.getLogger(__name__)
_WAIT_SECONDS = 3.0
_RENEW_SECONDS = 15.0


def _reclaim_finished_slot(user_id: str, session_id: str) -> bool:
    """Remove only a terminal turn's own slot; never displace a live worker."""
    from app.services import turn_queue

    task_id = get_session_task(session_id)
    if not task_id:
        return False
    if task_id.startswith("sync:"):
        if stale_reason(turn_queue.RUNNING, task_id, session_id) == "orphan":
            queue_orphan_rescue(user_id, session_id, task_id)
        return False
    turn = turn_queue.status(task_id)
    reason = (stale_reason(turn.state, task_id, session_id, unrecorded=turn.unrecorded)
              if turn.state in (turn_queue.QUEUED, turn_queue.RUNNING) else None)
    if reason == "orphan":
        queue_orphan_rescue(user_id, session_id, task_id)
        return False
    if turn.state in turn_queue.TERMINAL or reason == "stale":
        if turn.state in (turn_queue.DONE, turn_queue.CANCELLED):
            from app.services.task_redis import clear_task_keys

            return clear_task_keys(user_id, session_id, task_id)
        if reason == "stale" and not turn.unrecorded:
            from app.services.agent_task_liveness import settle_lost_queued

            if not settle_lost_queued(user_id, session_id, task_id):
                return False  # its row is owed: the slot stays for the next reader
        return reclaim_lost_task(user_id, session_id, task_id)
    return False


def require_edit_lease(session_id: str, token: str) -> None:
    """Fail closed before the final session write if this editor lost ownership."""
    try:
        owned = edit_lease_owned(session_id, token)
    except Exception as exc:
        raise CodedHTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Couldn't save right now. Try again.",
            code=SAVE_UNAVAILABLE,
        ) from exc
    if not owned:
        raise CodedHTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Couldn't save right now. Try again.",
            code=SAVE_UNAVAILABLE,
        )


@contextmanager
def session_edit_lease(user_id, session_id: str):
    """Take the session's edit lease before reading or mutating anything.

    The task-slot acquire script checks the same lease key atomically. A daemon
    renews it during slow media or shadow writes; release is token scoped.
    """
    token = uuid4().hex
    deadline = time.monotonic() + _WAIT_SECONDS
    try:
        while True:
            try:
                result = acquire_edit_lease(session_id, token)
                if result == 0 and _reclaim_finished_slot(str(user_id), session_id):
                    continue
                if result == 0 and get_session_task(session_id) is None:
                    queue_slotless_orphan_rescue(str(user_id), session_id)
            except Exception as exc:
                raise CodedHTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Couldn't save right now. Try again.",
                    code=SAVE_UNAVAILABLE,
                ) from exc
            if result == 1:
                break
            if result == 0:
                raise CodedHTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Generation in progress. Try again when it finishes.",
                    code=GENERATION_IN_PROGRESS,
                )
            if time.monotonic() >= deadline:
                raise CodedHTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Generation in progress. Try again when it finishes.",
                    code=GENERATION_IN_PROGRESS,
                )
            time.sleep(0.05)

        stop = threading.Event()

        def renew() -> None:
            while not stop.wait(_RENEW_SECONDS):
                try:
                    if not renew_edit_lease(session_id, token):
                        logger.error("Studio edit lease lost session=%s", session_id)
                        return
                except Exception:
                    logger.error("Studio edit lease renewal failed session=%s", session_id, exc_info=True)
                    return

        thread = threading.Thread(target=renew, name=f"studio-edit-{session_id}", daemon=True)
        thread.start()
        try:
            yield token
        finally:
            stop.set()
            thread.join(timeout=1)
            try:
                release_edit_lease(session_id, token)
            except Exception:
                logger.error("Studio edit lease release failed session=%s", session_id, exc_info=True)
    except HTTPException:
        raise


@asynccontextmanager
async def async_session_edit_lease(user_id, session_id: str):
    """Acquire and release a blocking Redis lease off the request event loop."""
    manager = session_edit_lease(user_id, session_id)
    # A cancelled request cannot strand the renewal thread between acquire and
    # the async context's body, or skip the token-scoped release on unwind.
    with anyio.CancelScope(shield=True):
        token = await run_off_loop(manager.__enter__)
    try:
        yield token
    finally:
        with anyio.CancelScope(shield=True):
            await run_off_loop(manager.__exit__, None, None, None)
