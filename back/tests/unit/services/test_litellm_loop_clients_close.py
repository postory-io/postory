"""Throwaway event loops close their litellm clients.

Moved from the Celery turn's tests when chat turns left Celery: the
turn worker keeps one loop for its life, but every ``asyncio.run`` and
``new_event_loop`` site in worker code still ends through these helpers.
"""

import asyncio

import pytest


async def _open_litellm_client():
    """What a chat turn's model call leaves behind: litellm's cached handler for
    this loop, with its aiohttp session really opened by a request."""
    import litellm
    from litellm.llms.custom_httpx.http_handler import get_async_httpx_client
    from litellm.types.utils import LlmProviders

    handler = get_async_httpx_client(llm_provider=LlmProviders.OPENROUTER)
    try:  # nothing listens on port 9: the session opens, the request fails
        await handler.get("http://127.0.0.1:9/")
    except Exception:
        pass
    cache = litellm.in_memory_llm_clients_cache
    key = cache.update_cache_key_with_event_loop(
        "async_httpx_client" + LlmProviders.OPENROUTER
    )
    assert cache.cache_dict.get(key) is handler
    session = handler.client._transport.client
    import aiohttp

    assert isinstance(session, aiohttp.ClientSession) and not session.closed
    return key, handler, session



def test_asyncio_run_callers_close_their_loops_litellm_clients():
    """``run_closing`` is the same teardown for every worker task that runs on
    ``asyncio.run`` (``closing_litellm_clients`` is its coroutine
    form): the work's result comes back and its clients are closed."""
    import litellm
    from app.services.llm.litellm_clients import closing_litellm_clients, run_closing

    for runner in (run_closing, lambda work: asyncio.run(closing_litellm_clients(work))):
        opened: dict = {}

        async def _work():
            opened["key"], _, opened["session"] = await _open_litellm_client()
            return "indexed"

        assert runner(_work()) == "indexed"
        assert opened["key"] not in litellm.in_memory_llm_clients_cache.cache_dict
        assert opened["session"].closed is True


def test_run_closing_closes_the_clients_when_the_work_raises():
    import litellm
    from app.services.llm.litellm_clients import run_closing

    opened: dict = {}

    async def _work():
        opened["key"], _, opened["session"] = await _open_litellm_client()
        raise ValueError("work failed")

    with pytest.raises(ValueError, match="work failed"):
        run_closing(_work())
    assert opened["key"] not in litellm.in_memory_llm_clients_cache.cache_dict
    assert opened["session"].closed is True


def test_close_throwaway_loop_closes_its_clients_then_the_loop():
    """The ``asyncio.new_event_loop()`` sites (email senders, indexnow) end
    their loop with ``close_throwaway_loop``: clients first, loop after."""
    import litellm
    from app.services.llm.litellm_clients import close_throwaway_loop

    loop = asyncio.new_event_loop()
    try:
        key, _, session = loop.run_until_complete(_open_litellm_client())
    finally:
        close_throwaway_loop(loop)
    assert loop.is_closed() is True
    assert key not in litellm.in_memory_llm_clients_cache.cache_dict
    assert session.closed is True
