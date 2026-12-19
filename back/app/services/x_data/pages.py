"""The X page walker every kind of ingestion shares: the account's own timeline,
read through the official X API with its own token.

The walk itself is ``pages_platform``'s (the loop, its stop reasons, the
runaway guard) over ``pages_x``'s page; this module adds what X needs first —
a token fresh enough for the walk (``x_connector_read.read_token``) — and,
when X refuses it, marks the connection so the user is asked to reconnect.

The generator yields a ``Page`` per fetched page and, when it stops on its own,
one final ``WalkResult``. A caller that ``break``s mid-walk — a cancel, or the
item target reached — gets no ``WalkResult`` and writes its own.

    async for item in iter_timeline_pages("posts", uid, connection=connection):
        if isinstance(item, WalkResult):
            result = item
            break
        ...ingest item.items...
"""

from __future__ import annotations

import logging
from typing import AsyncIterator, Optional

import httpx

from app.services import x_connector_read as read

from .page_types import (  # noqa: F401 - the walker's contract, read through this module
    CURSOR_END,
    MAX_PROVIDER_REQUESTS_PER_STREAM,
    USER_UNAVAILABLE,
    Page,
    WalkResult,
)

logger = logging.getLogger(__name__)

STREAMS = ("posts", "replies")
#: The walker's usual source (``Page.provider``); a page another one served saves but prunes
#: nothing (``walk``). One source here: the official API.
USUAL_PROVIDER: Optional[str] = None


async def iter_timeline_pages(
    stream: str,
    user_id: str,
    *,
    cursor: Optional[str] = None,
    max_requests: int = MAX_PROVIDER_REQUESTS_PER_STREAM,
    client: Optional[httpx.AsyncClient] = None,
    connection=None,
    page_size: Optional[int] = None,
) -> AsyncIterator[Page | WalkResult]:
    """Walk one X timeline of ``connection`` from the head, a ``Page`` per request.

    ``cursor`` is accepted for the contract and never resumed from: every walk
    starts at the head. ``max_requests`` is a runaway guard at its default, a
    budget when a caller lowers it (``page_budget``). ``page_size`` is the ask
    ("the last 30"): a page never asks X for more, up to its 100.

    Stop reasons: ``pages_platform``'s, plus ``token_expired`` (the grant is
    dead: the connection is marked), ``http_429`` (X's window is spent:
    ``x_read_capacity`` holds new runs until it resets) and ``user_unavailable``.
    """
    del cursor
    if stream not in STREAMS:
        raise ValueError(f"unknown stream: {stream!r}")
    if connection is None or str(connection.platform_user_id or "") != str(user_id):
        raise ValueError("an X walk reads with its connection's own token")
    try:
        token = await read.read_token(connection)
    except read.XReadStop as stop:
        if stop.reason == read.TOKEN_EXPIRED:
            read.mark_token_dead(connection)
        yield WalkResult(status="failed", stop_reason=stop.reason)
        return

    from .pages_platform import iter_platform_pages

    async for item in iter_platform_pages(
        connection, stream, max_requests=max_requests, client=client, page_size=page_size,
        extra_context={"token": token},
    ):
        if isinstance(item, WalkResult) and item.stop_reason == read.TOKEN_EXPIRED:
            read.mark_token_dead(connection)
        yield item


__all__ = [
    "CURSOR_END",
    "MAX_PROVIDER_REQUESTS_PER_STREAM",
    "Page",
    "USER_UNAVAILABLE",
    "WalkResult",
    "iter_timeline_pages",
]
