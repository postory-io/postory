"""One chat turn on the turn worker's loop: claim, run, close.

The turn's end is one path for every branch: its threads are awaited first (a thread
cannot be stopped and may still write for it, ``turn_threads``), then the rescue of a
turn that did not finish, its one row and the settle (``turn_finish.bill_turn``), and
the finalizer. A merged turn's ``_turn_outcome`` is in the merge's own state write
(``agent_runner.run_agent``): once the turn and its threads stopped, that outcome decides
the bill on every branch — a Stop, the time limit or an error that lands after the merge
bills what was saved — and a worker that dies past the merge is billed by its recovery
the same way. The finalizer runs only once the row is there; a row that cannot be
written raises ``TurnNotSettled``, leaving the turn in the processing list for the
recovery (the worker drains and exits, ``process``).
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Optional
from uuid import UUID

from app.request_context import by_person_var
from app.services import turn_queue, turn_threads
from app.services.loop_safe_locks import run_off_loop
from app.tasks import who_asked  # noqa: F401  # the tasks a turn starts know who asked
from app.turn_worker.liveness import CURRENT_TURN

logger = logging.getLogger(__name__)

#: Celery's old soft limit: past it the turn is stopped and closed as timed out.
TURN_TIMEOUT_S = 540.0
#: How long a stopped turn (and its threads) may take to unwind; past it the turn is stuck.
HARD_LIMIT_S = 60.0
CANCEL_POLL_S = 0.5
TIMEOUT_ERROR = "The request timed out. Please try again."


class RunCancelled(Exception):
    """The user stopped the turn (its Stop flag was seen while it ran)."""


class RunTimedOut(Exception):
    """The turn ran past ``TURN_TIMEOUT_S``."""


class TurnStuck(Exception):
    """A stopped turn did not unwind within ``HARD_LIMIT_S``: its keys stay held."""


async def _stop(run: asyncio.Task, registry: set) -> None:
    run.cancel()
    deadline = time.monotonic() + HARD_LIMIT_S
    await asyncio.wait({run}, timeout=HARD_LIMIT_S)
    if not run.done() or not await turn_threads.wait_all(registry, max(0.0, deadline - time.monotonic())):
        raise TurnStuck()


async def run_until_stopped(coro, task_id: str, registry: set, timeout: Optional[float] = None):
    """Await the run, polling its Stop flag every ``CANCEL_POLL_S``; a Stop or the
    time limit (``TURN_TIMEOUT_S``) cancels it at its current ``await`` and waits for it
    to unwind."""
    from app.services.task_redis import is_task_cancelled

    run = asyncio.ensure_future(coro)
    deadline = time.monotonic() + (TURN_TIMEOUT_S if timeout is None else timeout)
    while True:
        remaining = deadline - time.monotonic()
        done, _ = await asyncio.wait({run}, timeout=max(0.0, min(CANCEL_POLL_S, remaining)))
        if done:
            return run.result()
        if time.monotonic() >= deadline:
            await _stop(run, registry)
            raise RunTimedOut()
        try:
            stopped = is_task_cancelled(task_id)
        except Exception:
            stopped = False  # a Redis blip: read again next tick
        if stopped:
            await _stop(run, registry)
            raise RunCancelled()


#: Tries at a turn's row before it is left to the recovery, and the wait before each retry.
BILL_RETRY_S = (1.0, 3.0)


def _stopped_status(rescued: dict, status: str) -> tuple[str, Optional[str]]:
    """A stopped, timed-out or failed turn's row: billed once when it read a chat photo
    (the rescue read the turn's marker), else ``status`` (``turn_finish.stopped_status``)."""
    from app.services.turn_finish import stopped_status

    return stopped_status(int(rescued.get("photos_read") or 0), status)


def _photo_parts(rescued: dict, model_slug: Optional[str]) -> dict:
    """What a stopped turn billed for its photos is charged for besides its message (``turn_credits``), with the
    model calls a local subscription answered in it (``run_turn`` holds its ``local_ai.turn``)."""
    from app.services.llm.local_ai import turn_usage
    from app.services.turn_credits import stopped_parts

    return stopped_parts(int(rescued.get("photos_read") or 0), model_slug, turn_usage().get("calls"),
                         rescued.get("photo_acts"), billing=rescued.get("billing"),
                         call_providers=turn_usage().get("call_providers"))


async def _bill(task_id: str, bill, *args, **kwargs) -> None:
    """``bill`` (``bill_turn`` / ``bill_outcome``) until the turn's row is there; raises
    ``TurnNotSettled`` after the last retry (the turn stays for the recovery)."""
    from app.services.turn_finish import TurnNotSettled

    for wait in (*BILL_RETRY_S, None):
        if await run_off_loop(bill, *args, **kwargs):
            return
        if wait is None:
            raise TurnNotSettled(task_id)
        logger.warning("[TURN] row not written task=%s; retrying in %.0f s", task_id, wait)
        await asyncio.sleep(wait)


async def _merged_outcome(task_id: str, user_id: str, session_id: str) -> Optional[dict]:
    """This task's ``_turn_outcome`` when its merge committed (raises when it cannot be read:
    the bill is then the recovery's)."""
    from app.services.turn_recovery import read_turn_outcome

    outcome = await run_off_loop(read_turn_outcome, user_id, session_id)
    return outcome if isinstance(outcome, dict) and outcome.get("task_id") == task_id else None


async def _close_merged(payload: dict, raw: str, worker_id: str, outcome: dict, why: str) -> str:
    """A turn whose merge committed before a Stop, its time limit or an error: billed from its
    outcome (its posts are saved), closed as done."""
    from app.agents.tools.in_progress import clear_in_progress
    from app.services.turn_finish import bill_outcome, drop_refused_chat, finalize_turn

    task_id, session_id, user_id = payload["task_id"], payload["session_id"], str(payload["user_id"])
    logger.warning("[TURN] %s after the merge task=%s session=%s: billed from its outcome",
                   why, task_id, session_id)
    await _bill(task_id, bill_outcome, outcome, user_id, session_id, warn=True)
    await run_off_loop(clear_in_progress, session_id)  # the merge took them; run_agent kept them on the raise
    finalize_turn(payload, raw, worker_id, turn_queue.DONE)
    await drop_refused_chat(payload)
    return turn_queue.DONE


async def _rescue(session_id: str, user_id: str, reason: str, task_id: str,
                  failure: Optional[str] = None, failure_line: Optional[str] = None,
                  subscription_failure: Optional[dict] = None) -> dict:
    """Keep what the turn produced and close it with a line; best effort, never raises."""
    from app.services.agent_run_rescue import rescue_incomplete_run
    from app.services.task_redis import mark_task_rescued

    try:
        line = {"failure_line": failure_line} if failure_line else {}  # a local subscription's own line
        if subscription_failure:
            line["subscription_failure"] = subscription_failure
        outcome = await rescue_incomplete_run(session_id, UUID(user_id), reason, failure=failure,
                                              task_id=task_id, **line)
        mark_task_rescued(task_id)
        logger.info("[TURN] partial-run rescue session=%s reason=%s counts=%s",
                    session_id, reason, outcome.get("counts"))
        return outcome
    except Exception:
        logger.error("[TURN] partial-run rescue failed session=%s reason=%s", session_id, reason, exc_info=True)
        return {}


async def _capture(user_id: str, event: str, properties: dict[str, Any]) -> None:
    from app.services.analytics import capture

    try:
        await run_off_loop(capture, distinct_id=user_id, event=event, properties=properties)
    except Exception:
        logger.warning("[TURN] analytics capture failed event=%s", event, exc_info=True)


async def claim(payload: dict[str, Any], raw: str, worker_id: str) -> bool:
    """``queued`` → ``running`` for this worker; any other answer drops the delivery."""
    from app.services.turn_finish import bill_turn, finalize_turn

    task_id, session_id, user_id = payload["task_id"], payload["session_id"], str(payload["user_id"])
    answer = turn_queue.claim_start(task_id, session_id, worker_id)
    if answer == "claimed":
        return True
    if answer == "missing":
        # The enqueue writes the state before the push, so this is a bug or a lost key.
        logger.error("[TURN] claimed payload has no state task=%s session=%s", task_id, session_id)
        await _rescue(session_id, user_id, "failed", task_id)
        await _bill(task_id, bill_turn, task_id, user_id, session_id, status="failed",
                    model=payload.get("model_slug"), error_message="turn state missing")
        finalize_turn(payload, raw, worker_id, turn_queue.FAILED, TIMEOUT_ERROR)
        return False
    if answer == "not_owner":
        from app.services.agent_task_liveness import settle_lost_queued

        await _bill(task_id, settle_lost_queued, user_id, session_id, task_id)
    logger.info("[TURN] not started task=%s session=%s: %s", task_id, session_id, answer)
    turn_queue.remove_processing(worker_id, raw)
    return False


async def run_turn(payload: dict[str, Any], raw: str, worker_id: str) -> Optional[str]:
    """Run one claimed turn to its end; the state it ended in (None: stuck, held)."""
    from app.agents.graph.pipeline.link_prefetch import settle_link_fetches
    from app.services.agent_error import AgentError
    from contextlib import ExitStack

    from app.services.llm.local_ai import source_error_in, subscription_error_in, turn as local_turn
    from app.services import generation_scope, post_generations
    from app.services.agent_runner import run_agent, _turn_user
    from app.services.llm.local_ai_access import permissions
    from app.services.llm.openrouter import llm_attribution
    from app.services.sessions.errors import generic_turn_error
    from app.services.task_redis import release_rescue_hold
    from app.services.turn_finish import bill_turn, drop_refused_chat, finalize_turn

    task_id, session_id, user_id = payload["task_id"], payload["session_id"], str(payload["user_id"])
    model_slug = payload.get("model_slug")
    by_person_var.set(payload.get("by_person") is True)  # the turn runs in a task of its own
    CURRENT_TURN.set(task_id)
    registry, token = turn_threads.begin()
    # The turn's local-subscription holder outlives its run: a stopped or failed turn's row names its calls.
    held = ExitStack()
    started_at, started_wall = time.monotonic(), time.time()
    logger.info("[TURN] start task=%s session=%s queue_ms=%s", task_id, session_id,
                round((started_wall - float(payload.get("enqueued_at") or started_wall)) * 1000))
    base = {"session_id": session_id, "task_id": task_id, "model": model_slug}
    try:
        try:
            acting_user = await run_until_stopped(run_off_loop(_turn_user, user_id), task_id, registry,
                                                  timeout=TURN_TIMEOUT_S - (time.monotonic() - started_at))
            held.enter_context(permissions(getattr(acting_user, "agent_preferences", None)))
            held.enter_context(local_turn())
            generation_id = payload.get("generation_id")
            if generation_id:
                await run_off_loop(post_generations.mark_running, generation_id)
            # Its saves, its reservations and its credit limit are the generation's.
            with llm_attribution(user_id=user_id, props={"session_id": session_id}), generation_scope.bound(generation_id):
                result = await run_until_stopped(
                    run_agent(session_id, user_id, payload["message"], run_token=task_id,
                              turn_outcome={"task_id": task_id, "model": model_slug}, acting_user=acting_user),
                    task_id, registry, timeout=TURN_TIMEOUT_S - (time.monotonic() - started_at),
                )
        finally:
            try:
                await settle_link_fetches(session_id)
            except Exception:
                logger.warning("[TURN] settling link extractions failed", exc_info=True)
            if not await turn_threads.wait_all(registry, HARD_LIMIT_S):
                raise TurnStuck()
    except TurnStuck:
        logger.error("[TURN] turn did not unwind in %d s; its keys stay held task=%s session=%s",
                     HARD_LIMIT_S, task_id, session_id)
        return None
    except RunTimedOut:
        if merged := await _merged_outcome(task_id, user_id, session_id):
            return await _close_merged(payload, raw, worker_id, merged, "time limit")
        elapsed_ms = int((time.monotonic() - started_at) * 1000)
        logger.warning("[TURN] time limit task=%s session=%s", task_id, session_id,
                       extra={"task_id": task_id, "session_id": session_id, "user_id": user_id,
                              "failure_kind": "timeout"})
        rescued = await _rescue(session_id, user_id, "timeout", task_id)
        row, billed = _stopped_status(rescued, "failed")
        await _bill(task_id, bill_turn, task_id, user_id, session_id, status=row, model=model_slug,
                    parts=_photo_parts(rescued, model_slug), error_message=f"timed out after {elapsed_ms}ms (limit {TURN_TIMEOUT_S:.0f}s)"
                    + (f"; {billed}" if billed else ""))
        await _capture(user_id, "agent_request_failed",
                       {**base, "failure_kind": "timeout", "elapsed_ms": elapsed_ms})
        finalize_turn(payload, raw, worker_id, turn_queue.FAILED, TIMEOUT_ERROR)
        return turn_queue.FAILED
    except RunCancelled:
        if merged := await _merged_outcome(task_id, user_id, session_id):
            return await _close_merged(payload, raw, worker_id, merged, "Stop")
        elapsed_ms = int((time.monotonic() - started_at) * 1000)
        logger.info("[TURN] stopped by the user task=%s session=%s", task_id, session_id)
        rescued = await _rescue(session_id, user_id, "cancelled", task_id)
        release_rescue_hold(session_id, task_id)
        row, billed = _stopped_status(rescued, "cancelled")
        await _bill(task_id, bill_turn, task_id, user_id, session_id, status=row, model=model_slug,
                    parts=_photo_parts(rescued, model_slug), error_message=billed)
        await _capture(user_id, "agent_request_cancelled", {**base, "elapsed_ms": elapsed_ms})
        # Closed, with its line: the chat reloads it as a finished turn (Celery's SUCCESS).
        finalize_turn(payload, raw, worker_id, turn_queue.DONE)
        return turn_queue.DONE
    except Exception as exc:
        if merged := await _merged_outcome(task_id, user_id, session_id):
            logger.error("[TURN] failed after the merge task=%s: %s", task_id, exc, exc_info=True)
            return await _close_merged(payload, raw, worker_id, merged, "error")
        elapsed_ms = int((time.monotonic() - started_at) * 1000)
        if not isinstance(exc, AgentError) and (subscription_error_in(exc) is not None or source_error_in(exc) is not None):
            exc = AgentError.from_exception(exc)  # a local subscription's refusal keeps its own line
        agent_error = isinstance(exc, AgentError)
        message = exc.user_message if agent_error else generic_turn_error()
        failure = getattr(exc, "code", None) if agent_error else None
        logger.error("[TURN] failed task=%s session=%s: %s", task_id, session_id, exc, exc_info=True,
                     extra={"task_id": task_id, "session_id": session_id, "user_id": user_id,
                            "failure_kind": "agent_error" if agent_error else "exception"})
        rescued = await _rescue(session_id, user_id, "failed", task_id, failure=failure,
                                failure_line=message if (failure or "").startswith("subscription_") or failure == "local_subscription_disabled" else None,
                                subscription_failure=getattr(exc, "subscription_failure", None))
        row, billed = _stopped_status(rescued, "failed")
        await _bill(task_id, bill_turn, task_id, user_id, session_id, status=row, model=model_slug,
                    parts=_photo_parts(rescued, model_slug), error_message=f"{exc}; {billed}" if billed else str(exc))
        await _capture(user_id, "agent_request_failed", {
            **base, "failure_kind": "agent_error" if agent_error else "exception", "elapsed_ms": elapsed_ms,
            "exception_type": type(exc).__name__, "error_message": str(exc)[:500], "user_message": message,
        })
        finalize_turn(payload, raw, worker_id, turn_queue.FAILED, message)
        return turn_queue.FAILED
    finally:
        turn_threads.end(token)
        held.close()

    recorded_at = time.monotonic()
    result = result or {}
    billable = result.get("billable", True)
    await _bill(
        task_id, bill_turn, task_id, user_id, session_id, status="success" if billable else "noop",
        # Agent v2 names the model that answered; else the session's.
        model=result.get("answered_model") or model_slug, enriched=bool(result.get("enriched")),
        external_apis=result.get("external_apis") or None,
        network_versions=int(result.get("network_versions") or 0), parts=result.get("parts") or None,
        warn=bool(billable), merged=True,
    )
    finalize_turn(payload, raw, worker_id, turn_queue.DONE)
    await drop_refused_chat(payload)
    logger.info("[TURN] done task=%s session=%s total_ms=%d", task_id, session_id,
                int((time.monotonic() - started_at) * 1000))
    await _capture_timing(task_id, session_id, user_id, result, started_at, started_wall, recorded_at)
    return turn_queue.DONE


async def _capture_timing(task_id, session_id, user_id, result, started, started_wall, recorded) -> None:
    """``agent_turn_timing`` once the turn is over for the chat; never fails the turn."""
    from app.services.agent_turn_timing import capture_turn_timing

    cleared = time.monotonic()
    try:
        await run_off_loop(
            capture_turn_timing, user_id=user_id, session_id=session_id, task_id=task_id,
            # A finished turn is a success; billing is its own fact.
            outcome="success", billable=bool(result.get("billable", True)),
            task_started=started, task_started_wall=started_wall, recorded=recorded,
            cleared=cleared, timing=result.get("timing") or {},
        )
    except Exception:
        logger.error("[TURN] turn timing event failed task=%s", task_id, exc_info=True)
