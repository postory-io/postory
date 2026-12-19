"""A chat turn's row, its credits and its end — one idempotent path for every branch
(the turn worker's own end, a Stop of a queued turn, a dead worker's recovery).

``bill_turn`` writes the turn's ``agent_requests`` row keyed by its task id (a second
write is a no-op) and then always settles extra credits (a delta against derived
usage under the user's advisory lock, so calling it again changes nothing). Death
between the two only defers the settle to the next branch that runs them; a failed
settle is repaired by the next one (every usage read runs it, ``settle_period_spend``).
It answers whether the row is there: the caller removes the turn's recovery record (its
processing entry, ``turn:cancel_pending``) only then (:func:`require_billed`).
``finalize_turn`` ends the turn's state and releases only what this task holds.
"""

from __future__ import annotations

import logging
from typing import Any, Optional
from uuid import UUID

from app.services import turn_queue
from app.services.task_redis import clear_task_keys, release_rescue_hold

logger = logging.getLogger(__name__)


class TurnNotSettled(Exception):
    """The turn's row could not be written: its recovery record stays for a retry."""


def require_billed(confirmed: bool, task_id: str) -> None:
    if not confirmed:
        raise TurnNotSettled(task_id)


def stopped_status(photos_read: int, status: str) -> tuple[str, Optional[str]]:
    """A stopped, timed-out, failed or lost turn's row: billed once when it read chat
    photos (its message and those photos alone), else ``status`` (not billed); and the note
    its row carries."""
    if photos_read:
        return "success", f"{status} after reading a chat photo"
    return status, None


def bill_turn(
    task_id: str, user_id: str, session_id: str, *, status: str, model: Optional[str] = None,
    error_message: Optional[str] = None, enriched: bool = False, external_apis: Optional[list] = None,
    network_versions: int = 0, parts: Optional[dict] = None, warn: bool = False, merged: bool = False,
) -> bool:
    """The turn's row (``status`` its billing: ``success`` bills, ``noop``/``failed``/
    ``cancelled`` do not; ``parts`` what it did, ``plans.turn_price``), then the settle; ``warn``: the credit-usage nudge after a billed
    turn. True when the task's row is there (written now or before), False when the write
    failed. Blocking (the worker calls it through ``run_off_loop``); never raises.

    A post generation's turn (``post_generations``) is billed by its receipts, whatever the caller
    found (a photo read too), and ended here: ``merged`` (its own end, with its own parts) tells it
    from one that was stopped, failed or lost."""
    from app.database import SessionLocal
    from app.services import post_generations
    from app.services.agent_requests import record_agent_request

    try:
        db = SessionLocal()
    except Exception:
        logger.error("[TURN] row not recorded task=%s", task_id, exc_info=True)
        return False
    from app.services.turn_credits import acted as did_act

    acted = did_act(parts, network_versions)
    try:
        try:
            generation = post_generations.for_task(db, task_id)
            if generation is not None:
                bill = post_generations.text_bill(db, generation, merged=merged, status=status, parts=parts,
                                                  network_versions=network_versions)
                status, parts, network_versions = bill.status, bill.parts, bill.network_versions
        except Exception:  # which rule bills it is not known: nothing written, the caller tries again
            db.rollback()
            logger.error("[TURN] generation not read task=%s", task_id, exc_info=True)
            return False
        written = record_agent_request(
            db, UUID(str(user_id)), session_id, status=status, model=model,
            error_message=error_message, enriched=enriched, external_apis=external_apis or None,
            network_versions=network_versions, task_id=task_id, parts=parts,
        )
        if generation is not None and written is not None:
            try:
                post_generations.finish(db, generation, merged=merged, acted=acted)
            except Exception:  # its row is there (a retry writes none); its end is owed
                db.rollback()
                logger.error("[TURN] generation not ended task=%s", task_id, exc_info=True)
                written = None
        try:
            from app.services.plan_limits import settle_extra_credits_for_user_id

            settle_extra_credits_for_user_id(db, UUID(str(user_id)))
            if warn and status == "success":
                from app.models.user import User
                from app.services.plan_limits import maybe_warn_credit_usage

                user = db.get(User, UUID(str(user_id)))
                if user is not None:
                    maybe_warn_credit_usage(db, user)
        except Exception:
            db.rollback()
            logger.error("[TURN] credit settle failed task=%s", task_id, exc_info=True)
        return written is not None
    finally:
        db.close()


def bill_outcome(outcome: dict[str, Any], user_id: str, session_id: str, *, warn: bool = False) -> bool:
    """``bill_turn`` from a merged turn's ``_turn_outcome`` (``agent_runner``)."""
    return bill_turn(
        str(outcome["task_id"]), user_id, session_id, status=outcome.get("billed_status") or "success",
        model=outcome.get("model"), enriched=bool(outcome.get("enriched")),
        external_apis=outcome.get("external_apis") or None,
        network_versions=int(outcome.get("network_versions") or 0), parts=outcome.get("parts") or None, warn=warn,
        merged=True,
    )


async def drop_refused_chat(payload: dict[str, Any]) -> None:
    """What a generation refused before it did anything stored, and the chat it made, go
    (``generation_media.clear_refused``); called once, right after :func:`finalize_turn` let go of the
    chat's slot. Never raises."""
    if payload.get("generation_id"):
        from app.mcp.generation_media import clear_refused

        await clear_refused(UUID(str(payload["generation_id"])), payload["session_id"])


def finalize_turn(payload: dict[str, Any], raw: str, worker_id: Optional[str], state: str,
                  error: Optional[str] = None, *, release_hold: bool = True) -> None:
    """End the turn: its state (from ``running`` or none), this task's slot (a ``failed``
    one keeps it until the chat's status read has shown the error, as Celery's FAILURE
    did), its rescue hold (kept, ``release_hold=False``, for an orphan rescue still to
    write), and its entry in the worker's processing list. Idempotent."""
    task_id, session_id, user_id = payload["task_id"], payload["session_id"], str(payload["user_id"])
    turn_queue.finish(task_id, state, error, from_states=(turn_queue.RUNNING, "missing"))
    if state != turn_queue.FAILED:
        clear_task_keys(user_id, session_id, task_id)
    if release_hold:
        release_rescue_hold(session_id, task_id)
    if worker_id:
        turn_queue.remove_processing(worker_id, raw)


def own_turn(payload: dict[str, Any]) -> dict[str, Any]:
    """A cancelled queued turn's own message and send time, from its queued payload: what
    its rescue restores when the session has already moved on to a newer turn."""
    return {"message": payload.get("message"), "sent_at": payload.get("enqueued_at")}


async def close_cancelled(task_id: str) -> None:
    """Close a queued turn a Stop cancelled (``turn_queue.cancel``): its user message and
    closing line, its one ``cancelled`` row, then the session's hold and the pending
    record — removed only once all of it is written. Run by the Stop's own request
    (holding its claim, renewed while it writes), else by the sweep (``turn_recovery``);
    a failure here leaves ``turn:cancel_pending`` for the sweep's retry. Never raises:
    the stop itself stands."""
    payload = turn_queue.cancel_pending(task_id)
    if payload is None:
        return
    try:
        with turn_queue.cancel_claim_held(task_id, turn_queue.CANCEL_CLAIM_API):
            await _close_cancelled(task_id, payload)
    except Exception:
        logger.error("[TURN] closing a cancelled queued turn failed task=%s; the sweep retries it",
                     task_id, exc_info=True)


async def _close_cancelled(task_id: str, payload: dict[str, Any]) -> None:
    from app.services.agent_run_rescue import RESCUE_CANCELLED, rescue_incomplete_run
    from app.services.loop_safe_locks import run_off_loop
    from app.services.task_redis import mark_task_rescued, was_task_rescued

    session_id, user_id = payload["session_id"], str(payload["user_id"])
    # The transcript only while no newer turn holds the session (its hold, or none and no
    # live slot); a newer turn that already ran and ended is told by the session's own turn
    # record, and its state is never touched: only this turn's message and line.
    if turn_queue.take_cancel_hold(session_id, task_id) and not was_task_rescued(task_id):
        # Idempotent by the task's marker, written with the closing line (agent_run_rescue).
        await rescue_incomplete_run(session_id, UUID(user_id), RESCUE_CANCELLED, task_id=task_id,
                                    own_turn=own_turn(payload))
        mark_task_rescued(task_id)
    require_billed(await run_off_loop(bill_turn, task_id, user_id, session_id, status="cancelled",
                                      model=payload.get("model_slug")), task_id)
    release_rescue_hold(session_id, task_id)
    turn_queue.end_cancel(task_id)
