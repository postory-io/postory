"""The worker threads a chat turn started, so the turn ends only after they have

A thread cannot be stopped. On the turn worker many turns share one event loop, and a
Stop or the time limit cancels a turn's coroutine at its current ``await`` — but an
``asyncio.to_thread`` call it was awaiting (``schedule_ops.run_plan``, the calendar
writes of ``schedule_fix_ops``) runs on. Until that thread ends it may still write
for the turn, so the turn keeps its slot, its busy flag and its cancel flag (which
the thread reads before each next operation), and its end (rescue, row, finalizer)
waits for it.

Every future submitted to the loop's default executor while a turn's registry is the
current context's (``TurnTrackingExecutor``: ``asyncio.to_thread``,
``run_in_executor(None, …)``) and every ``loop_safe_locks.run_off_loop`` call joins it.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import time
from contextvars import ContextVar
from typing import Optional

_REGISTRY: ContextVar[Optional[set]] = ContextVar("turn_threads", default=None)


def current() -> Optional[set]:
    """The current turn's registry (None outside a turn)."""
    return _REGISTRY.get()


def track(future: concurrent.futures.Future) -> None:
    """Join ``future`` to the current turn's registry until it is done."""
    registry = _REGISTRY.get()
    if registry is None:
        return
    registry.add(future)
    future.add_done_callback(registry.discard)


def begin() -> tuple[set, object]:
    """A new registry for the turn about to run in this context; reset with ``end``."""
    registry: set = set()
    return registry, _REGISTRY.set(registry)


def end(token) -> None:
    _REGISTRY.reset(token)


class TurnTrackingExecutor(concurrent.futures.ThreadPoolExecutor):
    """The turn worker's default executor: each submitted call joins its turn."""

    def submit(self, fn, /, *args, **kwargs):
        future = super().submit(fn, *args, **kwargs)
        track(future)
        return future


async def wait_all(registry: set, timeout: float) -> bool:
    """Wait for the turn's threads (also those whose awaiter was cancelled) up to
    ``timeout``; whether none is left."""
    deadline = time.monotonic() + timeout
    while any(not f.done() for f in list(registry)):
        if time.monotonic() >= deadline:
            return False
        await asyncio.sleep(0.05)
    return True
