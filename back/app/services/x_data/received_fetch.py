"""The two X reads the received-replies stream adds: a conversation's replies and the mentions hint.

Both with the account's own token through the official X API (``x_connector_read``):

* **a conversation** — ``GET /2/tweets/search/recent`` with
  ``conversation_id:<root>``, narrowed to the posts to and from the account when
  its handle is known (the rest of a busy thread is context only, and every post
  read is paid). X searches the last seven days: a reply older than that is not
  there to read, and a walk that reaches the end lands complete.
* **the hint** — ``GET /2/users/:id/mentions`` since the newest reply stored: a
  reply always mentions the account it answers.

The stop reasons are ``pages``' — ``page_budget`` · ``no_cursor`` ·
``cursor_stalled`` · ``transport`` · ``http_<code>`` · ``invalid_response`` ·
``user_unavailable`` · ``token_expired``. ``found_due``, ``nothing_new`` and
``budget_met`` are the caller's — only the walk knows what it was looking for.

The conversation generator yields a ``ConversationFetch`` per page and, when it
stops on its own, one ``FetchStop``; a caller that ``break``s writes its own
stop reason, exactly like ``pages.iter_timeline_pages``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import AsyncIterator, Optional

import httpx

from app.services import x_connector_read as read
from app.services.x_v2_tweets import posts_of

from .received_parse import conversation_cursor

logger = logging.getLogger(__name__)

#: Pages one walk may fetch — a viral post leaves the rest pending, never unbounded.
MAX_PAGES_PER_WALK = 3
#: How many posts one request asks for. It prices nothing of the user's.
PAGE_COUNT = read.MAX_RESULTS
#: Stops that never reached X — not counted as a call.
NOT_A_CALL = (read.ON_CLOUD, None)
#: The run's call counter, by what each call read (``received_stream``'s ``calls``).
CALLS = {"posts": "posts", "replies": "replies", "search": "mentions", "conversation": "conversation"}


@dataclass
class ConversationFetch:
    index: int
    payload: dict


@dataclass
class FetchStop:
    pages: int = 0
    #: complete | partial | failed
    status: str = "complete"
    stop_reason: Optional[str] = None
    #: Requests that reached the provider, successful or not.
    calls: int = 0


async def _token(connection) -> tuple[Optional[str], Optional[str]]:
    """``(token, stop_reason)``: a token to read with, or why there is none."""
    if connection is None:
        return None, read.TOKEN_EXPIRED
    try:
        return await read.read_token(connection), None
    except read.XReadStop as stop:
        if stop.reason == read.TOKEN_EXPIRED:
            read.mark_token_dead(connection)
        return None, stop.reason


async def _get(client, path: str, params: dict, token: str, *, first: bool, label: str):
    """``(payload, stop_reason)``; exactly one of them is None."""
    log = logger.error if first else logger.warning
    try:
        return await read.get(client, path, params, token), None
    except read.XReadStop as stop:
        return None, stop.reason
    except httpx.HTTPError as exc:
        detail = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
        log("x_data: %s transport failure: %s", label, detail,
            extra={"failure_kind": "x_data_provider", "platform": "x"}, exc_info=first)
        return None, "transport"
    except ValueError:
        logger.error("x_data: %s has an invalid provider response", label, exc_info=True)
        return None, "invalid_response"


def conversation_query(conversation_id: str, handle: Optional[str]) -> str:
    """The search over one conversation; only the posts to and from the account
    when its handle is known."""
    query = f"conversation_id:{conversation_id}"
    if handle:
        query += f" (to:{handle} OR from:{handle})"
    return query


async def iter_conversation_pages(
    anchor_id: str,
    *,
    client: httpx.AsyncClient,
    max_pages: int = MAX_PAGES_PER_WALK,
    start_cursor: Optional[str] = None,
    connection=None,
    conversation_id: Optional[str] = None,
) -> AsyncIterator[ConversationFetch | FetchStop]:
    """Walk the conversation of ``anchor_id`` newest first, one page per yield.

    ``conversation_id`` is the thread's root (the anchor itself for a post);
    ``start_cursor`` continues a walk a previous run had to cap. A dead grant
    marks the connection and stops ``token_expired`` with no call.
    """
    token, stop = await _token(connection)
    if token is None:
        yield FetchStop(status="failed", stop_reason=stop)
        return
    query = conversation_query(str(conversation_id or anchor_id), connection.platform_username)
    cursor: Optional[str] = start_cursor
    pages = 0
    for index in range(max(1, max_pages)):
        params = read.search_params(query, limit=PAGE_COUNT, cursor=cursor)
        payload, failure = await _get(
            client, "/tweets/search/recent", params, token,
            first=index == 0, label=f"conversation {anchor_id} page {index}",
        )
        if payload is not None:
            try:
                posts_of(payload)
            except ValueError:
                logger.error("x_data: conversation %s page %d is not a search page",
                             anchor_id, index, exc_info=True)
                payload, failure = None, "invalid_response"
        if payload is None:
            if failure == read.TOKEN_EXPIRED:
                read.mark_token_dead(connection)
            yield FetchStop(
                pages=pages, calls=pages + 1, stop_reason=failure,
                status="failed" if index == 0 else "partial",
            )
            return
        pages += 1
        yield ConversationFetch(index=index, payload=payload)
        next_cursor = conversation_cursor(payload)
        if not next_cursor:
            yield FetchStop(pages=pages, calls=pages, stop_reason="no_cursor")
            return
        if next_cursor == cursor:
            yield FetchStop(pages=pages, calls=pages, stop_reason="cursor_stalled")
            return
        cursor = next_cursor
    yield FetchStop(pages=pages, calls=pages, stop_reason="page_budget")


async def fetch_search_page(
    client: httpx.AsyncClient, handle: str, *, since_id: Optional[int] = None, connection=None,
) -> tuple[Optional[dict], Optional[str]]:
    """ONE page of the account's newest mentions since ``since_id``: the replies hint."""
    del handle  # the mentions timeline is the account's own: its id, not its handle
    token, stop = await _token(connection)
    if token is None:
        return None, stop
    params = read.search_params("", limit=PAGE_COUNT, since_id=since_id)
    payload, failure = await _get(
        client, f"/users/{connection.platform_user_id}/mentions", params, token,
        first=False, label="mentions",
    )
    if payload is None:
        if failure == read.TOKEN_EXPIRED:
            read.mark_token_dead(connection)
        return None, failure
    try:
        posts_of(payload)
    except ValueError:
        logger.error("x_data: mentions is not a timeline", exc_info=True)
        return None, "invalid_response"
    return payload, None
