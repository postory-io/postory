"""Close the HTTP clients litellm cached for the running event loop.

litellm caches one async HTTP client (an ``AsyncHTTPHandler``: httpx over an
``aiohttp.ClientSession``) per provider in ``litellm.in_memory_llm_clients_cache``,
its key suffixed with the running loop's id, for an hour, and by design never
closes one on eviction. Every worker task that runs litellm on a throwaway loop
(the chat turn's ``asyncio.new_event_loop()``, a Celery task's ``asyncio.run``)
therefore leaves one open session and its sockets pinned to a dead loop; when it
is finally collected, ``ClientSession.__del__`` reports "Unclosed client session"
through that loop's handler at ERROR (agent-worker 2026-11-02).

litellm's own ``close_litellm_async_clients()`` closes EVERY cached client and
the global aiohttp handler, including the ones litellm modules hold from import
time (vertex_ai, bedrock, logging callbacks): a later call through one of those
would meet a closed client. So this closes only the entries keyed to the running
loop — the suffix comes from litellm's own key function, never a format of ours —
and drops them from the cache, so a later loop can never be handed a closed one.

Worker code runs a coroutine on a throwaway loop only through :func:`run_closing`
(for ``asyncio.run``) or ends its own ``asyncio.new_event_loop()`` with:
func:`close_throwaway_loop` (closing per call site missed sites;
``tests/unit/tasks/test_throwaway_loops_close_litellm.py`` fails a bare one in
``app/tasks``). Both are no-ops when litellm was never imported or cached nothing
for the loop, so they are safe for work that never touches an LLM.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import sys
from typing import Any, Awaitable, Coroutine, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")


async def close_loop_litellm_clients() -> int:
    """Close and uncache every litellm client of the running loop; returns how many.

    Await it on the loop that made the clients, after the work that used them.
    Best-effort: a failure is logged at WARNING and never raised, so it cannot
    replace the outcome of the task it tears down.
    """
    litellm = sys.modules.get("litellm")
    if litellm is None:  # never imported in this process: nothing was cached
        return 0
    try:
        cache = litellm.in_memory_llm_clients_cache
        suffix = cache.update_cache_key_with_event_loop("")
        if not suffix:  # no running loop: nothing is keyed to one
            return 0
        owned = [key for key in list(cache.cache_dict) if key.endswith(suffix)]
    except Exception:
        logger.warning("[LITELLM] reading the client cache failed", exc_info=True)
        return 0
    closed = 0
    for key in owned:
        client = cache.cache_dict.get(key)
        # Uncache first: even a client whose close fails is never handed out again.
        cache.delete_cache(key)
        close = getattr(client, "close", None) or getattr(client, "aclose", None)
        if close is None:
            continue
        try:
            result = close()
            if inspect.isawaitable(result):
                await result
            closed += 1
        except Exception:
            logger.warning("[LITELLM] closing cached client %s failed", key, exc_info=True)
    return closed


async def closing_litellm_clients(work: Awaitable[T]) -> T:
    """Await ``work``, then close the litellm clients it left on this loop.

    Prefer :func:`run_closing`; this is the coroutine form for a caller that
    hands the work to ``asyncio.run`` itself (e.g. through an executor).
    """
    try:
        return await work
    finally:
        await close_loop_litellm_clients()


def run_closing(work: Coroutine[Any, Any, T]) -> T:
    """``asyncio.run(work)`` that closes the loop's litellm clients before it ends.

    Same result, exceptions and loop semantics as ``asyncio.run``.
    """
    return asyncio.run(closing_litellm_clients(work))


def close_throwaway_loop(loop: asyncio.AbstractEventLoop) -> None:
    """Close the litellm clients cached for ``loop``, then close ``loop``.

    Replaces ``loop.close()`` for a loop from ``asyncio.new_event_loop()`` that
    is not running; the loop is closed even if the client teardown fails.
    """
    try:
        loop.run_until_complete(close_loop_litellm_clients())
    finally:
        loop.close()
