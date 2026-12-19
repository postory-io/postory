"""Recover a lost chat worker's queued state and partial drafts off the HTTP path."""

import asyncio
import logging
from typing import Optional
from uuid import UUID

from app.services.adk_session import (
    close_session_service,
    mark_session_idle,
    discard_pending_deltas,
    peek_pending_deltas,
    reset_session_service,
    update_session_state,
)
from app.services.agent_queued_deltas import flush_queued_deltas_once
from app.services.agent_run_rescue import rescue_incomplete_run_sync
from app.services.task_redis import (
    extend_orphan_rescue_hold, get_redis, mark_task_rescued, release_rescue_hold, was_task_rescued,
)
from app.services.turn_finish import TurnNotSettled

logger = logging.getLogger(__name__)

ORPHAN_HOLD_TTL = 300


class QueuedDeltaFlushFailure(RuntimeError):
    """Retry only the orphan's queued-edit flush, never its model generation."""


class TranscriptRescueFailure(RuntimeError):
    """The closing line (or the user's message) could not be written: the rescue keeps its
    hold and its caller its record, for a retry. A deleted session is no failure (closed)."""


def _flush_queued_deltas(session_id: str, user_id: str) -> None:
    """Apply state edits queued while the dead run still owned the busy flag."""
    if not peek_pending_deltas(session_id):
        return

    reset_session_service()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(flush_queued_deltas_once(
            UUID(user_id), session_id, update_session_state,
        ))
    finally:
        try:
            loop.run_until_complete(loop.shutdown_asyncgens())
            try:
                loop.run_until_complete(close_session_service())
            except Exception:
                logger.error("[AGENT_TASK] Orphan session-service dispose failed", exc_info=True)
        finally:
            loop.close()


def _run_ended(task_id: str) -> bool:
    """The run is over for certain: its turn ended (``turn_queue``), or it was running
    on a turn worker that is gone (a live one renews its beat or exits — fencing). A turn
    with no record (``unrecorded``) or an unreadable status proves nothing."""
    from app.services import turn_queue

    try:
        turn = turn_queue.status(task_id)
        if turn.unrecorded:
            return False
        return turn.state in turn_queue.TERMINAL or (
            turn.state == turn_queue.RUNNING and not turn_queue.worker_alive(turn.worker))
    except Exception:
        return False


def _record_lost_run(session_id: str, user_id: str, task_id: str, model_slug: Optional[str] = None) -> None:
    """The killed run's request row, keyed by its task: every turn that passed the send's
    gates writes one row — its run, a cancel of a queued run, or this — so a turn
    rescued twice still has one. ``failed`` (never billed) unless the run read a chat photo (its
    task's marker in the session state): then billed once, as the live worker bills a
    stopped or failed turn (``turn_finish.stopped_status``). Raises ``TurnNotSettled`` when
    the row could not be written, so the caller keeps its record for a retry."""
    from app.services.turn_finish import bill_turn, require_billed, stopped_status
    from app.services.turn_recovery import lost_turn_model, lost_turn_parts

    photos, parts = lost_turn_parts(user_id, session_id, task_id, model_slug)  # on a local subscription at 0
    row, note = stopped_status(photos, "failed")
    require_billed(bill_turn(task_id, user_id, session_id, status=row, parts=parts,
                             model=lost_turn_model(user_id, session_id, task_id, model_slug, api_fallback=False),
                             error_message="worker lost" + (f"; {note}" if note else "")), task_id)


def rescue_orphaned_run(session_id: str, user_id: str, task_id: str, *, final_attempt: bool = False) -> None:
    """Act only while this task's hold excludes a replacement run.

    A live heartbeat means the run came back (a stall, not a death): it closes its
    own turn, so the rescue stands down. Once the run has ended for certain (``_run_ended``),
    the beat is only its TTL (up to 60 s after a SIGKILL) and never defers the
    rescue: the turn of a killed worker closes now.
    """
    if not extend_orphan_rescue_hold(session_id, task_id, ORPHAN_HOLD_TTL):
        logger.error(
            "[AGENT_TASK] Orphan rescue lost its hold; skipping session=%s task=%s",
            session_id, task_id,
        )
        return
    ended = _run_ended(task_id)

    def alive() -> bool:
        return not ended and bool(get_redis().exists(f"task:hb:{task_id}"))

    if alive():
        release_rescue_hold(session_id, task_id)
        return
    release = True
    try:
        try:
            _flush_queued_deltas(session_id, user_id)
        except Exception as exc:
            logger.error(
                "[AGENT_TASK] Orphan queued-state flush failed session=%s task=%s",
                session_id, task_id, exc_info=True,
            )
            if not final_attempt:
                release = False
                raise QueuedDeltaFlushFailure(session_id) from exc
            try:
                queued = peek_pending_deltas(session_id)
                logger.error(
                    "[AGENT_TASK] Final orphan flush failed; dropping queued edit keys session=%s keys=%s",
                    session_id, [list(delta) for delta in queued],
                )
                discard_pending_deltas(session_id)
            except Exception:
                logger.error(
                    "[AGENT_TASK] Could not discard final orphan queued edits session=%s",
                    session_id, exc_info=True,
                )
        if not alive():
            # The transcript once (the Redis marker, and the task's marker in the state its
            # closing line carries); the row on every rescue of the task, whoever closed it.
            if not was_task_rescued(task_id):
                try:
                    outcome = rescue_incomplete_run_sync(session_id, user_id, "failed", task_id=task_id)
                    # The closing line is written: the status reports it as rescued.
                    mark_task_rescued(task_id)
                    logger.info(
                        "[AGENT_TASK] Orphan rescue session=%s task=%s counts=%s",
                        session_id, task_id, outcome.get("counts"),
                    )
                except Exception as exc:
                    logger.error(
                        "[AGENT_TASK] Orphan partial-run rescue failed session=%s task=%s",
                        session_id, task_id, exc_info=True,
                    )
                    if not final_attempt:
                        # Not closed: no row ahead of its line, the hold kept for the retry.
                        release = False
                        raise TranscriptRescueFailure(session_id) from exc
            try:
                _record_lost_run(session_id, user_id, task_id)
            except TurnNotSettled:
                release = False  # held for the retry, which writes the row
                raise
    finally:
        if release:
            if not alive():
                mark_session_idle(session_id, task_id)
            release_rescue_hold(session_id, task_id)
