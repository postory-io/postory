"""What the 15 s sweep does for the turn queue (/S4).

* ``renew_queued_slots`` — a turn waiting in the queue keeps its session's slot (the
  slot's TTL is the worker's to renew only once it runs): a turn may wait an hour.
* ``finish_pending_cancels`` — a Stop of a queued turn whose request died before it
  closed the turn (``turn:cancel_pending``) is closed here.
* ``recover_dead_workers`` — the processing list of a turn worker whose liveness key
  lapsed. Its process is dead: a live one renews the key or exits (fencing by
  self-destruction, ``app.turn_worker.liveness``), so nothing else writes these turns.
  Each turn, by what it reached: merged (``_turn_outcome`` of this task in the session
  state, whatever its state key says) → its row and settle, idempotently, then the
  finalizer; never claimed → back to the head of the queue; no state → its failed row;
  else the orphan rescue, run here (its closing line once, its row on every pass). A
  turn leaves the list only once its row is there; a failure leaves it for the next sweep.
"""

from __future__ import annotations

import json
import logging
import threading
from contextlib import contextmanager
from typing import Any, Callable, Iterator, Optional
from uuid import uuid4

from app.services import turn_queue
from app.services.task_redis import get_redis, renew_task_slot

logger = logging.getLogger(__name__)

RECOVER_LOCK_PREFIX = "turnworker:recovering:"
RECOVER_LOCK_TTL = 120
#: A dead turn's inline rescue is tried this many times; the last closes the
#: turn without the line it cannot write (``agent_orphan_rescue``'s ``final_attempt``) rather than retry forever.
RESCUE_ATTEMPTS_PREFIX = "turnworker:rescue_attempts:"
RESCUE_ATTEMPTS = 4
RESCUE_ATTEMPTS_KEEP_S = 3600
TURN_OUTCOME_KEY = "_turn_outcome"
#: A dead worker's turn, as the chat shows it (``agent_task_liveness.LOST_TURN_ERROR``).
LOST_ERROR = "The request timed out. Please try again."


def renew_queued_slots() -> int:
    renewed = 0
    for payload in turn_queue.queued_payloads():
        try:
            renewed += renew_task_slot(str(payload["user_id"]), payload["session_id"], payload["task_id"])
        except Exception:  # noqa: BLE001 — one turn never stops the sweep
            logger.exception("[SWEEP] slot renewal failed task=%s", payload.get("task_id"))
    return renewed


def finish_pending_cancels() -> int:
    """Close each Stop the API left half-done, once its own claim lapsed."""
    closed = 0
    for task_id in turn_queue.pending_cancels():
        if not turn_queue.start_cancel_claim(task_id):
            continue
        try:
            close_cancelled_sync(task_id)
            closed += 1
        except Exception:  # noqa: BLE001
            logger.exception("[SWEEP] closing a cancelled queued turn failed task=%s", task_id)
    return closed


def close_cancelled_sync(task_id: str) -> None:
    """``turn_finish.close_cancelled`` for the sweep (no event loop here); raises on a
    failure, which keeps ``turn:cancel_pending`` for the next sweep."""
    from app.services.agent_run_rescue import RESCUE_CANCELLED, rescue_incomplete_run_sync
    from app.services.task_redis import mark_task_rescued, release_rescue_hold, was_task_rescued
    from app.services.turn_finish import bill_turn, own_turn, require_billed

    payload = turn_queue.cancel_pending(task_id)
    if payload is None:
        return
    session_id, user_id = payload["session_id"], str(payload["user_id"])
    logger.warning("[SWEEP] closing a Stop its request left half-done task=%s session=%s", task_id, session_id)
    with turn_queue.cancel_claim_held(task_id, turn_queue.CANCEL_CLAIM_SWEEP):
        if turn_queue.take_cancel_hold(session_id, task_id) and not was_task_rescued(task_id):
            rescue_incomplete_run_sync(session_id, user_id, RESCUE_CANCELLED, task_id=task_id,
                                       own_turn=own_turn(payload))
            mark_task_rescued(task_id)
        require_billed(bill_turn(task_id, user_id, session_id, status="cancelled",
                                 model=payload.get("model_slug")), task_id)
        release_rescue_hold(session_id, task_id)
        turn_queue.end_cancel(task_id)


_RENEW_IF_OWNER = """
if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('EXPIRE', KEYS[1], ARGV[2]) end
return 0
"""
_RELEASE_IF_OWNER = """
if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) end
return 0
"""


@contextmanager
def _recovery_lease(worker_id: str) -> Iterator[Optional[Callable[[], bool]]]:
    """This sweep's lease on recovering ``worker_id``'s turns: its own token, renewed by a
    thread for as long as the block runs (a rescue blocked on the DB never outlives it),
    released only if still ours. Yields the fence (``owns()``, checked before each turn),
    or None when another sweep holds it."""
    r = get_redis()
    key, token = RECOVER_LOCK_PREFIX + worker_id, uuid4().hex
    if not r.set(key, token, nx=True, ex=RECOVER_LOCK_TTL):
        yield None
        return
    stop = threading.Event()

    def renew() -> None:
        while not stop.wait(RECOVER_LOCK_TTL / 4):
            try:
                if not r.eval(_RENEW_IF_OWNER, 1, key, token, RECOVER_LOCK_TTL):
                    return
            except Exception:  # noqa: BLE001 — the next tick tries again
                logger.warning("[SWEEP] recovery lease renewal failed worker=%s", worker_id, exc_info=True)

    threading.Thread(target=renew, name=f"recovery-lease:{worker_id}", daemon=True).start()
    try:
        yield lambda: r.get(key) == token
    finally:
        stop.set()
        r.eval(_RELEASE_IF_OWNER, 1, key, token)


def recover_dead_workers() -> int:
    """Settle every turn a dead worker held; the number of turns settled. A turn whose
    settling fails stays in the list for the next sweep."""
    r = get_redis()
    settled = 0
    for worker_id in r.smembers(turn_queue.WORKERS_KEY):
        if turn_queue.worker_alive(worker_id):
            continue
        with _recovery_lease(worker_id) as owns:
            if owns is None:
                continue
            for raw in r.lrange(turn_queue.processing_key(worker_id), 0, -1):
                if not owns():
                    # Another sweep took the lease (this one stalled past it): it settles the rest.
                    logger.error("[SWEEP] recovery lease lost worker=%s; leaving its turns", worker_id)
                    break
                try:
                    recover_turn(worker_id, raw)
                    settled += 1
                except Exception:  # noqa: BLE001 — the next sweep tries this turn again
                    logger.exception("[SWEEP] recovery of a dead worker's turn failed worker=%s", worker_id)
            if owns() and not r.llen(turn_queue.processing_key(worker_id)):
                r.srem(turn_queue.WORKERS_KEY, worker_id)
    return settled


def recover_turn(worker_id: str, raw: str) -> str:
    """Settle one turn of the dead ``worker_id``; the branch it took. Its processing entry
    goes only once its row is there (``require_billed``): else this raises and the next
    sweep takes the turn again."""
    from app.services.turn_finish import bill_outcome, bill_turn, drop_refused_chat, finalize_turn, require_billed

    r = get_redis()
    payload = json.loads(raw)
    task_id, session_id, user_id = payload["task_id"], payload["session_id"], str(payload["user_id"])
    record = r.hgetall(turn_queue.state_key(task_id))
    state = record.get("state")
    if state == turn_queue.QUEUED and not r.exists(f"task:begun:{task_id}"):
        if r.get(f"task:session:{session_id}") != task_id:
            # Its slot is gone (the claim's ``not_owner``): it can never run. Its row, then
            # the end — never requeued for another worker to refuse again.
            from app.services.agent_task_liveness import settle_lost_queued

            require_billed(settle_lost_queued(user_id, session_id, task_id), task_id)
            finalize_turn(payload, raw, worker_id, turn_queue.FAILED)
            return "lost"
        turn_queue.requeue(worker_id, raw)
        logger.warning("[SWEEP] requeued a turn its worker took and lost task=%s", task_id)
        return "requeued"
    if state in turn_queue.TERMINAL:
        if state == turn_queue.FAILED:
            # Ended without its worker confirming the row (a lost queued turn its worker could
            # not bill): the row first, idempotently, then the entry goes.
            from app.plans import SUBSCRIPTION_PART

            _photos, recovered = lost_turn_parts(user_id, session_id, task_id, payload.get("model_slug"))
            # This terminal retry was already failed: retain historical subscription receipts
            # without introducing a charge for the photo reads it made before failing.
            parts = {SUBSCRIPTION_PART: recovered[SUBSCRIPTION_PART]} if SUBSCRIPTION_PART in recovered else None
            require_billed(bill_turn(task_id, user_id, session_id, status="failed", parts=parts,
                                     model=lost_turn_model(user_id, session_id, task_id, payload.get("model_slug")),
                                     error_message=record.get("error") or "worker lost"), task_id)
        finalize_turn(payload, raw, worker_id, state)
        return "ended"
    outcome = read_turn_outcome(user_id, session_id)
    if outcome is not None and outcome.get("task_id") == task_id:
        # Merged (its posts are saved): billed as its worker would have, whatever state is left.
        require_billed(bill_outcome(outcome, user_id, session_id), task_id)
        _release_merged_run(session_id, task_id)
        finalize_turn(payload, raw, worker_id, turn_queue.DONE)
        if payload.get("generation_id"):
            from app.services.feeds.studio import run_async

            run_async(drop_refused_chat(payload))
        logger.warning("[SWEEP] a dead worker's merged turn billed and closed task=%s", task_id)
        return "merged"
    if state is None:
        from app.services.turn_finish import stopped_status

        logger.error("[SWEEP] a dead worker held a turn with no state task=%s session=%s", task_id, session_id)
        # The photo-read marker lives in the session state, so it outlives the lost Redis record.
        photos, parts = lost_turn_parts(user_id, session_id, task_id, payload.get("model_slug"))
        row, note = stopped_status(photos, "failed")
        require_billed(bill_turn(task_id, user_id, session_id, status=row, model=lost_turn_model(user_id, session_id, task_id, payload.get("model_slug")),
                                 parts=parts,
                                 error_message="turn state missing" + (f"; {note}" if note else "")), task_id)
        finalize_turn(payload, raw, worker_id, turn_queue.FAILED, LOST_ERROR)
        return "missing"
    if claim_recovery_rescue(session_id, task_id):
        from app.services.agent_orphan_rescue import rescue_orphaned_run
        from app.services.task_redis import clear_task_keys

        # Inline, the session held for it: its closing line once (the task's markers) and its
        # row on every pass; a failure raises and leaves the turn here for the next sweep.
        attempts = int(r.incr(RESCUE_ATTEMPTS_PREFIX + task_id))
        r.expire(RESCUE_ATTEMPTS_PREFIX + task_id, RESCUE_ATTEMPTS_KEEP_S)
        rescue_orphaned_run(session_id, user_id, task_id, final_attempt=attempts >= RESCUE_ATTEMPTS)
        clear_task_keys(user_id, session_id, task_id)
    # Its one row in either case (the rescue's, or none when it stood down or the session
    # moved on to a newer turn — never a closing line into someone else's turn).
    from app.services.agent_orphan_rescue import _record_lost_run

    _record_lost_run(session_id, user_id, task_id, payload.get("model_slug"))
    logger.error("[SWEEP] a dead worker's running turn rescued task=%s session=%s", task_id, session_id)
    finalize_turn(payload, raw, worker_id, turn_queue.FAILED, LOST_ERROR, release_hold=False)
    return "rescued"


_CLAIM_RECOVERY = """
local slot = redis.call('GET', KEYS[1])
if slot and slot ~= ARGV[1] then return 0 end
local hold = redis.call('GET', KEYS[2])
if hold and hold ~= ARGV[1] then return 0 end
redis.call('SET', KEYS[3], '1', 'EX', ARGV[2])
redis.call('SET', KEYS[2], ARGV[1], 'EX', ARGV[3])
return 1
"""


def claim_recovery_rescue(session_id: str, task_id: str) -> bool:
    """Hold the session for the dead turn's rescue: only while the session is still this
    turn's — its slot, or none (a Stop released it) and no other turn's hold. Taken again
    by a retry of the same task (its own hold, or none left): a rescue that failed or was
    cut off runs again, never skipped because it was claimed once (sweeps of one worker
    never overlap: ``RECOVER_LOCK_PREFIX``)."""
    from app.services.agent_task_liveness import ORPHAN_CLAIM_TTL, ORPHAN_HOLD_TTL

    return bool(get_redis().eval(
        _CLAIM_RECOVERY, 3, f"task:session:{session_id}", f"task:rescue:{session_id}",
        f"task:orphaned:{task_id}", task_id, ORPHAN_CLAIM_TTL, ORPHAN_HOLD_TTL,
    ))


def _task_photo_state(user_id: str, session_id: str, task_id: str) -> dict[str, Any]:
    from app.agents.graph.pipeline.photo_notes import PHOTOS_READ_KEY
    from app.agents.shared.constants import TURN_RECORD_KEY
    from app.services.turn_credits import TURN_CHARGES_KEY

    return {
        PHOTOS_READ_KEY: read_state_value(user_id, session_id, PHOTOS_READ_KEY),
        TURN_CHARGES_KEY: read_state_value(user_id, session_id, TURN_CHARGES_KEY),
        TURN_RECORD_KEY: {"task_id": task_id},
    }


def task_photos_read(user_id: str, session_id: str, task_id: str) -> int:
    """How many chat photos this task's turn read (its marker and its noted acts in the session
    state): a lost or stopped turn that read any is billed once, for its message and them."""
    from app.agents.graph.pipeline.photo_notes import photos_billed

    return photos_billed(_task_photo_state(user_id, session_id, task_id))


def _lost_turn_state(user_id: str, session_id: str, task_id: str) -> dict[str, Any]:
    """What tells which model a lost turn ran on: the chat's, a ``generate_post`` request's own, its billing facts."""
    from app.agents.generation_turn import TURN_KEY
    from app.agents.shared.constants import TURN_RECORD_KEY
    from app.services.turn_subscription import BILLING_KEY

    record = read_state_value(user_id, session_id, TURN_RECORD_KEY)
    mine = isinstance(record, dict) and record.get("task_id") == task_id
    return {
        "models": read_state_value(user_id, session_id, "models"),
        BILLING_KEY: read_state_value(user_id, session_id, BILLING_KEY),
        TURN_RECORD_KEY: record if mine else {"task_id": task_id},
        # A later turn's request is not this one's.
        **({TURN_KEY: read_state_value(user_id, session_id, TURN_KEY)} if mine else {}),
    }


def lost_turn_parts(user_id: str, session_id: str, task_id: str, model_slug: Optional[str]) -> tuple[int, dict]:
    """A lost turn's photos read and what it is billed for them (``turn_credits.stopped_parts``): each noted read
    paid or on a local subscription as it was; ``model_slug`` None, the session's model (historical facts are read even when the mode is off)."""
    from app.agents.graph.pipeline.photo_notes import photo_acts
    from app.services.turn_credits import stopped_parts
    from app.services.turn_subscription import history

    photos = task_photos_read(user_id, session_id, task_id)
    acts = photo_acts(_task_photo_state(user_id, session_id, task_id)) if photos else {}
    billing = history(_lost_turn_state(user_id, session_id, task_id), model_slug, user_id=user_id, session_id=session_id)
    return photos, stopped_parts(photos, model_slug, acts=acts, billing=billing)


def lost_turn_model(user_id: str, session_id: str, task_id: str, model_slug: Optional[str] = None,
                    *, api_fallback: bool = True) -> Optional[str]:
    """The effective historical model, before a rescue restored the chat's ordinary one."""
    from app.services.turn_subscription import history

    facts = history(_lost_turn_state(user_id, session_id, task_id), model_slug, user_id=user_id, session_id=session_id)
    # Ordinary API recoveries keep their queued model (or no model for the orphan path).
    # Only subscription provenance needs the model captured before settings restoration.
    if facts.get("chat_provider") or facts.get("calls"):
        return facts.get("model_slug")
    return model_slug if api_fallback else None


def read_turn_outcome(user_id: str, session_id: str) -> Optional[dict[str, Any]]:
    """The session state's ``_turn_outcome`` (written with the turn's merge)."""
    value = read_state_value(user_id, session_id, TURN_OUTCOME_KEY)
    return value if isinstance(value, dict) else None


def read_state_value(user_id: str, session_id: str, key: str) -> Any:
    """One key of the session's state, read from its row (no session service)."""
    from sqlalchemy import text

    from app.database import SessionLocal
    from app.services.adk_session import APP_NAME

    db = SessionLocal()
    try:
        value = db.execute(
            text("SELECT state::jsonb -> :key FROM sessions "
                 "WHERE app_name = :app AND user_id = :user AND id = :sid"),
            {"key": key, "app": APP_NAME, "user": str(user_id), "sid": session_id},
        ).scalar()
    finally:
        db.close()
    return json.loads(value) if isinstance(value, str) else value


def _release_merged_run(session_id: str, task_id: str) -> None:
    """A merged turn whose worker died before its own ``finally``: its progress stores
    dropped and its busy flag released — only while the flag is still this turn's."""
    from app.services.adk_session import mark_session_idle

    if get_redis().get(f"adk:session:busy:{session_id}") != task_id:
        return
    from app.agents.tools.in_progress import clear_in_progress

    clear_in_progress(session_id)
    mark_session_idle(session_id, task_id)


__all__ = [
    "LOST_ERROR", "TURN_OUTCOME_KEY", "claim_recovery_rescue", "close_cancelled_sync",
    "finish_pending_cancels", "read_state_value", "read_turn_outcome", "recover_dead_workers",
    "lost_turn_parts", "recover_turn", "renew_queued_slots", "task_photos_read",
]
