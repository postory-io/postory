"""A chat turn, as the chat window polls and stops it (its state: ``turn_queue``).

The route keeps the ownership probe (``session_exists`` → 404) and calls these only
for a session the caller owns: both read the owner's task id straight from Redis by
session id.
"""

import asyncio
import logging
import time

from fastapi import HTTPException

from app.schemas.session import CancelTaskResponse, TaskStatusResponse
from app.services import turn_queue
from app.services.agent_task_liveness import (
    LOST_TURN_ERROR, queue_orphan_rescue, reclaim_lost_task, settle_lost_queued, stale_reason,
)
from app.services.loop_safe_locks import run_off_loop
from app.services.task_redis import (
    clear_task_keys, get_session_task, is_rescue_pending, rescue_hold_task, was_task_rescued,
)

# Pinned to the route's name: this code logged as the route before the move.
logger = logging.getLogger("app.api.routes.sessions")


# The longest a status read may wait for a running turn to end (``wait_ms``), and
# how often it re-reads Redis meanwhile: the chat sees a turn's end within this
# re-read instead of up to a whole poll interval later.
TASK_STATUS_MAX_WAIT_MS = 2500
TASK_STATUS_RECHECK_S = 0.15


async def wait_task_status(user_id, session_id: str, wait_ms: int = 0) -> TaskStatusResponse:
    """``task_status``, re-read until the turn is fully closed, for up to ``wait_ms``.

    Closed means not running and no rescue still writing its closing line: a Stop
    or a dead run answers when its rescue has released the session's hold
    (``task_redis.release_rescue_hold``, after the line is written), so the page
    reads that line from this one answer, never a poll cycle later. It is
    ``rescued`` only when that rescue recorded its line (``mark_task_rescued``);
    a hold released without one is a plain end, and the page shows its error as
    before. Once the status has left ``processing`` only the hold is re-read: a
    terminal read is never repeated (a failed one clears the task's keys).
    ``wait_ms`` is capped at ``TASK_STATUS_MAX_WAIT_MS``; each read leaves the
    event loop (sync Redis reads).
    """
    deadline = time.monotonic() + min(max(wait_ms, 0), TASK_STATUS_MAX_WAIT_MS) / 1000

    async def pause() -> bool:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        await asyncio.sleep(min(TASK_STATUS_RECHECK_S, remaining))
        return True

    result = await run_off_loop(task_status, user_id, session_id)
    while result.status == "processing" and await pause():
        result = await run_off_loop(task_status, user_id, session_id)
    if result.status == "processing" or not result.rescue_pending:
        return result
    holder = held = await run_off_loop(rescue_hold_task, session_id)
    while held and await pause():
        held = await run_off_loop(rescue_hold_task, session_id)
    if not held:
        result.rescue_pending = False
        if holder:
            result.rescued = result.rescued or await run_off_loop(was_task_rescued, holder)
    return result


def task_status(user_id, session_id: str) -> TaskStatusResponse:
    """The status of the session's active agent task, with the rescue flags.

    ``rescue_pending`` — a stopped or dead run is still closing the turn in the
    transcript (``task_redis.hold_for_rescue`` / the orphan claim), so the page
    keeps polling until it can show that line live. ``rescued`` — a failed
    run's own closing line is already written, so its ``error`` is not shown
    a second time.
    """
    result = _task_status(user_id, session_id)
    result.rescue_pending = is_rescue_pending(session_id)
    if result.status == "failed" and result.task_id:
        result.rescued = was_task_rescued(result.task_id)
    return result


def _task_status(user_id, session_id: str) -> TaskStatusResponse:
    """The status of the session's active turn (``turn_queue``), clearing a finished or dead one."""
    task_id = get_session_task(session_id)
    if not task_id:
        return TaskStatusResponse(status="none")
    turn = turn_queue.status(task_id)
    if turn.state in (turn_queue.QUEUED, turn_queue.RUNNING):
        reason = stale_reason(turn.state, task_id, session_id, unrecorded=turn.unrecorded)
        if reason:
            # This read (or the sweep through it) is the only observer of a turn no
            # worker will ever close, and it answers 200 with an error the page shows.
            logger.error(
                "Agent task orphaned — never completed",
                extra={
                    "failure_kind": "agent_task_orphaned",
                    "task_id": task_id,
                    "session_id": session_id,
                    "user_id": str(user_id),
                },
            )
            if reason == "orphan":
                queue_orphan_rescue(str(user_id), session_id, task_id)
            elif turn.unrecorded or settle_lost_queued(str(user_id), session_id, task_id):
                reclaim_lost_task(str(user_id), session_id, task_id)
            # else its row is owed: the slot stays, and the next read settles it
            return TaskStatusResponse(status="failed", task_id=task_id, error=LOST_TURN_ERROR)
        return TaskStatusResponse(
            status="processing", task_id=task_id, queued=turn.state == turn_queue.QUEUED,
        )
    if turn.state == turn_queue.DONE:
        return TaskStatusResponse(status="completed", task_id=task_id)
    # failed, or cancelled (a slot a Stop has not released yet). No error to read: `error`
    # stays None and the route fills in the generic line (`generic_turn_error`).
    if turn.state == turn_queue.CANCELLED:
        # A Stop's run may still be writing its rescue; its busy token is live, so never
        # queue a second rescue.
        clear_task_keys(str(user_id), session_id, task_id)
    else:
        # Clear the slot now that the page has read the failure, so the user can send again.
        reclaim_lost_task(str(user_id), session_id, task_id)
    return TaskStatusResponse(status="failed", task_id=task_id, error=turn.error)


async def cancel_turn(db, user_id, session_id: str) -> CancelTaskResponse:
    """Stop the session's turn.

    A queued turn is cancelled by one CAS (``turn_queue.cancel``): it never starts, and
    this request closes it — the user's message and a closing line, its row — before
    the response, so the page's next read shows it; a request that
    dies half-way leaves ``turn:cancel_pending`` for the sweep. A running turn reads its
    flag every half second and closes itself (``app.turn_worker``).
    """
    response, cancelled_queued = _stop_session_turn(db, user_id, session_id)
    if cancelled_queued:
        from app.services.turn_finish import close_cancelled

        await close_cancelled(cancelled_queued)
    return response


def _stop_session_turn(db, user_id, session_id: str) -> tuple[CancelTaskResponse, str | None]:
    """Flag and cancel; the task id too when a queued turn was cancelled (never started)."""
    task_id = get_session_task(session_id)
    if not task_id:
        return CancelTaskResponse(status="no_task"), None
    if task_id.startswith("sync:"):
        if stale_reason(turn_queue.RUNNING, task_id, session_id) == "orphan":
            queue_orphan_rescue(str(user_id), session_id, task_id)
            return CancelTaskResponse(status="no_task"), None
        raise HTTPException(
            status_code=409,
            detail="This action is still running and cannot be stopped yet.",
        )

    from app.services.task_redis import hold_for_rescue, set_task_cancelled

    # THE stop of a running turn: its worker reads this flag every half second and
    # cancels the run. Set before the CAS, so a claim that races it sees the flag.
    set_task_cancelled(task_id)
    found = turn_queue.cancel(task_id, session_id, str(user_id))
    if found == "queued":
        logger.info(f"[ROUTE] Queued turn cancelled session={session_id} task={task_id} user={user_id}")
        return CancelTaskResponse(status="cancelled"), task_id
    if found == "missing":
        return _stop_unrecorded_turn(db, user_id, session_id, task_id)
    if found == turn_queue.RUNNING:
        # The run unwinds through its rescue after the slot below is freed, so the
        # session stays held until it has.
        hold_for_rescue(session_id, task_id)
    # Free the slot now so the user can send again; scoped to this task, so a late
    # clear can never release a turn that took the slot since.
    clear_task_keys(str(user_id), session_id, task_id)
    logger.info(f"[ROUTE] Task cancelled session={session_id} task={task_id} user={user_id} state={found}")
    return CancelTaskResponse(status="cancelled"), None


def _stop_unrecorded_turn(db, user_id, session_id: str, task_id: str) -> tuple[CancelTaskResponse, None]:
    """A slot whose turn has no record (``turn_queue.TurnStatus.unrecorded``): never
    started. The slot is freed and its row is ``cancelled``; should the send still enqueue
    it, its worker reads the flag set above and closes it (the row is keyed by the task)."""
    clear_task_keys(str(user_id), session_id, task_id)
    try:
        from app.services.agent_requests import record_agent_request
        record_agent_request(db, user_id, session_id, status="cancelled", task_id=task_id)
    except Exception:
        logger.error(f"[ROUTE] Failed to record cancellation for task={task_id}", exc_info=True)
    return CancelTaskResponse(status="cancelled"), None
