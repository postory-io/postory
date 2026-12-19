"""The turn worker's liveness and its fencing.

Two daemon threads, so neither a blocked event loop nor a slow Redis call hides the
other:

* ``Liveness`` — every ``BEAT_S``, one pipeline: the worker's ``turnworker:alive:{id}``
  (TTL ``ALIVE_TTL``) and, for each turn it holds, the turn's beat, slot, busy flag,
  Stop flag, rescue hold and ``task:begun`` — only what that turn still owns — and the
  slot of each turn waiting in the queue (as the sweep does, so a deploy that stops
  celery-beat never lets a waiting turn lose it). The readiness marker is rewritten with it. A worker whose renewals fail for
  ``RENEW_FAIL_EXIT_S`` (< ``ALIVE_TTL``) ends itself (``os._exit``) before its key
  lapses: the recovery of its turns (``turn_recovery``) never runs beside it.
* ``Watchdog`` — samples the loop's tick every 50 ms: a stall over ``LAG_WARN_S`` is a
  WARNING naming the turn on the loop and where it stands; past ``LAG_EXIT_S`` the
  process ends (its turns are recovered).
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading
import time
import traceback
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Callable, Optional

logger = logging.getLogger(__name__)
# Outside ``app.turn_worker``: a stall is a log line to read, never a product analytics issue each time.
lag_logger = logging.getLogger("turn_worker.loop_lag")

BEAT_S = 10.0
ALIVE_TTL = 30
RENEW_FAIL_EXIT_S = 20.0
LAG_WARN_S = 0.2
LAG_EXIT_S = 60.0
TICK_S = 0.05

#: The turn the current coroutine runs (named in a loop-lag warning).
CURRENT_TURN: ContextVar[Optional[str]] = ContextVar("current_turn", default=None)


@dataclass(frozen=True)
class HeldTurn:
    task_id: str
    session_id: str
    user_id: str


_RENEW_TURN = """
redis.call('SET', KEYS[1], '1', 'EX', ARGV[2])
redis.call('SET', KEYS[2], '1', 'EX', ARGV[3])
if redis.call('GET', KEYS[3]) == ARGV[1] then
  redis.call('EXPIRE', KEYS[3], ARGV[4])
  redis.call('EXPIRE', KEYS[4], ARGV[4])
end
if redis.call('GET', KEYS[5]) == ARGV[1] then redis.call('EXPIRE', KEYS[5], ARGV[5]) end
if redis.call('EXISTS', KEYS[6]) == 1 then redis.call('EXPIRE', KEYS[6], ARGV[6]) end
if redis.call('GET', KEYS[7]) == ARGV[1] then redis.call('EXPIRE', KEYS[7], ARGV[7]) end
if redis.call('EXISTS', KEYS[8]) == 1 then redis.call('EXPIRE', KEYS[8], ARGV[3]) end
return 1
"""


def _exit(reason: str) -> None:
    logger.critical("[TURN_WORKER] exiting now: %s", reason)
    for handler in logging.getLogger().handlers:
        try:
            handler.flush()
        except Exception:
            pass
    os._exit(1)


class Liveness(threading.Thread):
    def __init__(self, worker_id: str, held: Callable[[], list[HeldTurn]],
                 on_beat: Optional[Callable[[], None]] = None, exit_fn: Callable[[str], None] = _exit):
        super().__init__(name="turn-liveness", daemon=True)
        self.worker_id = worker_id
        self.held = held
        self.on_beat = on_beat
        self.exit_fn = exit_fn
        self.stopped = threading.Event()
        self.last_ok = time.monotonic()

    def beat_once(self) -> None:
        """One renewal of everything this worker holds; raises when Redis refuses it."""
        from app.services.adk_session import _BUSY_TTL_SECONDS
        from app.services.agent_task_liveness import HEARTBEAT_TTL
        from app.services.task_redis import CANCEL_FLAG_TTL, RESCUE_HOLD_TTL, TASK_TTL, get_redis
        from app.services.turn_queue import BEGUN_TTL, alive_key

        from app.services.task_redis import _RENEW_TASK_SLOT_SCRIPT
        from app.services.turn_queue import queued_payloads

        r = get_redis()
        pipe = r.pipeline(transaction=False)
        pipe.set(alive_key(self.worker_id), "1", ex=ALIVE_TTL)
        # The slot of every turn still waiting in the queue, as the sweep renews it: a deploy
        # stops celery-beat for its worker swaps, and a turn that waits past the slot's TTL
        # would lose its claim (``claim_start``'s not_owner). Only a slot still that turn's.
        for queued in queued_payloads():
            pipe.eval(_RENEW_TASK_SLOT_SCRIPT, 2, f"task:session:{queued['session_id']}",
                      f"task:user:{queued['user_id']}", queued["task_id"], TASK_TTL)
        for turn in self.held():
            t, s = turn.task_id, turn.session_id
            pipe.eval(
                _RENEW_TURN, 8, f"task:hb:{t}", f"task:hbseen:{t}", f"task:session:{s}",
                f"task:user:{turn.user_id}", f"adk:session:busy:{s}", f"task:cancelled:{t}",
                f"task:rescue:{s}", f"task:begun:{t}",
                t, HEARTBEAT_TTL, BEGUN_TTL, TASK_TTL, _BUSY_TTL_SECONDS, CANCEL_FLAG_TTL, RESCUE_HOLD_TTL,
            )
        pipe.execute()
        self.last_ok = time.monotonic()
        if self.on_beat is not None:
            self.on_beat()

    def run(self) -> None:
        wait = BEAT_S
        while not self.stopped.wait(wait):
            try:
                self.beat_once()
                wait = BEAT_S
            except Exception:
                logger.warning("[TURN_WORKER] liveness renewal failed", exc_info=True)
                wait = 1.0
            if time.monotonic() - self.last_ok > RENEW_FAIL_EXIT_S:
                self.exit_fn(f"liveness not renewed for {RENEW_FAIL_EXIT_S:.0f} s")
                return

    def stop(self) -> None:
        self.stopped.set()


class Watchdog(threading.Thread):
    """Reads ``tick`` (the loop's last ``monotonic``), which ``ticker`` keeps current."""

    def __init__(self, loop: asyncio.AbstractEventLoop, exit_fn: Callable[[str], None] = _exit):
        super().__init__(name="turn-watchdog", daemon=True)
        self.loop = loop
        self.exit_fn = exit_fn
        self.tick = time.monotonic()
        self.loop_thread_id = threading.get_ident()
        self.stopped = threading.Event()

    async def ticker(self) -> None:
        self.loop_thread_id = threading.get_ident()
        while True:
            self.tick = time.monotonic()
            await asyncio.sleep(TICK_S)

    def _where(self) -> tuple[Optional[str], str]:
        """The turn on the loop now, and the loop thread's innermost frames."""
        turn = None
        try:
            task = asyncio.current_task(self.loop)
            if task is not None:
                turn = task.get_context().get(CURRENT_TURN)
        except Exception:
            pass
        frame = sys._current_frames().get(self.loop_thread_id)
        stack = "".join(traceback.format_stack(frame, limit=4)) if frame is not None else ""
        return turn, stack

    def run(self) -> None:
        warned_for = None
        while not self.stopped.wait(TICK_S):
            lag = time.monotonic() - self.tick - TICK_S
            if lag > LAG_EXIT_S:
                turn, stack = self._where()
                self.exit_fn(f"event loop blocked {lag:.0f} s in turn {turn}\n{stack}")
                return
            if lag > LAG_WARN_S and warned_for != self.tick:
                warned_for = self.tick
                turn, stack = self._where()
                lag_logger.warning("[TURN_WORKER] event loop blocked %d ms in turn %s at\n%s",
                               int(lag * 1000), turn, stack)

    def stop(self) -> None:
        self.stopped.set()
