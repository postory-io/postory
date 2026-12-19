"""Blocking lock work kept off the event loop (see db_locks.py).

``db_locks.py`` tells the incident. The general shape: an ``async def`` route or
task runs a blocking lock wait (``FOR UPDATE``, ``db.refresh(x,
with_for_update=True)``, ``pg_advisory_xact_lock``) ON the loop. If the holder of
that lock is another coroutine in the same process, suspended at an ``await`` —
or a request that returned with its transaction open, whose ``get_db`` close
still needs the loop for its thread hop — the waiter freezes the loop and the
holder can never resume to release. Every request on the worker hangs until the
backend is killed.

Two remedies, and nothing here changes what the calling code decides:

* :func:`run_off_loop` — the WAITER side: run the lock-taking sync call in a
  worker thread, so waiting for a row never blocks the loop.
* :func:`run_coroutine_blocking` — the HOLDER side, for a lock that must span an
  HTTP call (a single-use refresh token): run lock, call and commit together in
  one worker thread, giving the call a private event loop there. The holder then
  never needs the request loop to release.

Same session, same transaction as the caller: the coroutine is suspended while
the thread runs, so the session is touched by one thread at a time. That holds
only while nothing else on the loop uses the same session concurrently — the
contract ``await_with_heartbeat`` already states for its awaitables. ``anyio``
copies the caller's context, so logging context and product analytics attribution survive.
"""

from __future__ import annotations

import concurrent.futures
import functools
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from anyio import to_thread

T = TypeVar("T")


async def run_off_loop(fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """Run a blocking sync call in a worker thread; exceptions propagate unchanged.

    Shared by services, tasks and HTTP adapters; never duplicate the thread hop.
    Inside a chat turn on the turn worker the call joins the turn's threads
    (``turn_threads``): the turn ends only once it has returned.
    """
    call = functools.partial(fn, *args, **kwargs)
    from app.services import turn_threads

    if turn_threads.current() is None:
        return await to_thread.run_sync(call)
    done: concurrent.futures.Future = concurrent.futures.Future()
    started = False

    def tracked():
        nonlocal started
        started = True
        try:
            return call()
        finally:
            done.set_result(None)

    turn_threads.track(done)
    try:
        return await to_thread.run_sync(tracked)
    finally:
        # Cancelled before a thread took it (anyio's limiter wait): it never runs.
        if not started and not done.done():
            done.set_result(None)


def run_coroutine_blocking(
    coro_fn: Callable[..., Awaitable[T]], *args: Any, **kwargs: Any
) -> T:
    """Run an async call to completion on a private loop in THIS (worker) thread.

    Only for code already running inside :func:`run_off_loop`; ``asyncio.run``
    refuses to start where a loop is already running, so a misuse fails loudly.
    The private loop's litellm clients are closed before it ends.
    """
    from app.services.llm.litellm_clients import run_closing

    return run_closing(coro_fn(*args, **kwargs))


# ── Work a cancel must never skip, kept off the loop ─────────────────────
# A credit settle and its log row ran synchronously ON the loop "on purpose": an awaited
# thread hop may never run — anyio drops a call cancelled while it waits for its limiter,
# before any thread took it. On the turn worker every turn shares that loop, so these hand
# the call to the loop's default executor at once (on the turn worker its threads join the
# turn, ``turn_threads``): once submitted it runs whatever happens to its caller.


def _submit_now(fn: Callable[..., Any], args: tuple, kwargs: dict):
    import asyncio
    import contextvars

    call = functools.partial(contextvars.copy_context().run, fn, *args, **kwargs)
    return asyncio.get_running_loop().run_in_executor(None, call)


def _log_failure(future) -> None:
    import logging

    if not future.cancelled() and future.exception() is not None:
        logging.getLogger(__name__).error("off-loop call failed", exc_info=future.exception())


def start_off_loop(fn: Callable[..., Any], *args: Any, **kwargs: Any):
    """Hand ``fn`` to a thread now, from async code, with no await: it runs to its end whatever
    happens to the caller. Its future is awaited by :func:`finish_off_loop`."""
    return _submit_now(fn, args, kwargs)


async def finish_off_loop(*futures: Any) -> None:
    """Wait for calls :func:`start_off_loop` handed off (None: none), in order; their errors
    raise. A cancel while waiting stops the wait, never the calls (their errors logged then)."""
    import asyncio

    pending = [f for f in futures if f is not None]
    try:
        for future in pending:
            await asyncio.shield(future)
    except asyncio.CancelledError:
        for future in pending:
            future.add_done_callback(_log_failure)
        raise


def run_soon_off_loop(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
    """Sync code that may run on an event loop (a cancel's cleanup, a best-effort stamp): on
    a loop's thread ``fn`` goes to a thread at once and this returns — it runs whatever
    happens to the caller, its error logged; anywhere else it runs here, its error raised."""
    import asyncio

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        fn(*args, **kwargs)
        return
    _submit_now(fn, args, kwargs).add_done_callback(_log_failure)
