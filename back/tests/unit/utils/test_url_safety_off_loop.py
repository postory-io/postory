"""The guarded async fetch resolves DNS off the event loop.

``socket.getaddrinfo`` blocks in libc, and a name whose nameservers do not answer holds it for seconds. Inside an
``async def`` that freezes every other request and chat turn on the process, so each hop's check runs in a worker
thread: the loop keeps ticking while the lookup waits.
"""

from __future__ import annotations

import asyncio
import time

import httpx

from app.utils import url_safety
from app.utils.url_safety import safe_fetch

START = "https://slow-dns.example.com/start"
LOOKUP_S = 0.3


def _slow_resolve(hostname: str) -> list[str]:
    time.sleep(LOOKUP_S)  # a slow resolver: blocks its thread as getaddrinfo does
    return ["93.184.216.34"]


async def test_a_slow_lookup_never_stalls_the_event_loop(monkeypatch):
    monkeypatch.setattr(url_safety, "_resolve", _slow_resolve)

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == START:
            return httpx.Response(302, headers={"location": "https://other.example.com/final"})
        return httpx.Response(200, content=b"landed")

    gaps: list[float] = []
    done = asyncio.Event()

    async def heartbeat() -> None:
        last = time.monotonic()
        while not done.is_set():
            await asyncio.sleep(0.01)
            now = time.monotonic()
            gaps.append(now - last)
            last = now

    beat = asyncio.create_task(heartbeat())
    await asyncio.sleep(0)  # the heartbeat is ticking before the first lookup starts
    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False) as client:
            response = await safe_fetch(client, START, max_redirects=3)
    finally:
        done.set()
        await beat

    assert response.content == b"landed"
    # Two hosts, two lookups (the start and the redirect): on the loop each would be one gap of LOOKUP_S.
    assert gaps and max(gaps) < LOOKUP_S / 2, max(gaps)
