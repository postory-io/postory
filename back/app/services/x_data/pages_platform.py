"""The page walker for every network that reads its own API page by page —
Threads, Bluesky, Instagram, Facebook Pages, TikTok, Pinterest, and X where it
reads the official X API (``pages_x``, through ``pages.iter_timeline_pages``).

A Threads or Bluesky connection imports its own posts and
replies into the same archive as X (``x_imported_*``, keyed by connection).
Everything after the page is shared — ``walk._walk_stream``, ``ingest``,
``finalize_run`` — so this module only has to keep the page CONTRACT:
a ``pages.Page`` per fetched page (items in the parser-dict shape
``ingest._rows_for`` reads, every id the page rendered in ``ids``) and one
final ``pages.WalkResult`` when the walk stops on its own.

The per-platform halves are ``pages_threads``, ``pages_bluesky``,
``pages_instagram`` and ``pages_facebook`` (``fetch_page``, ``walk_context``):
one request (plus a post's insights where they cost a call) in,
one :class:`Fetched` out, or :class:`FetchStop` with the stop reason. The
loop, its stop reasons and the runaway guard are the page contract's
(``page_types``).

Stop reasons beyond the X walker's: ``token_expired`` (Threads answered an
OAuth error: the user reconnects) and ``reply_permission_missing`` (Threads
never granted reading replies — the stream is skipped, ``complete``, and the
run still lands what the posts stream brought).

No pinned id and no entry floor: these ids carry no order, so Threads and
Bluesky are pruned by date over the stretch a walk proved
(``prune.remove_missing_dated``), Instagram and Facebook not at all.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import AsyncIterator, Optional

import httpx

from .classify import CONTENT_STREAMS
from .page_types import CURSOR_END, MAX_PROVIDER_REQUESTS_PER_STREAM, Page, WalkResult

logger = logging.getLogger(__name__)

TOKEN_EXPIRED = "token_expired"
REPLY_PERMISSION_MISSING = "reply_permission_missing"


@dataclass
class Fetched:
    items: list[dict]
    ids: set[str]
    next_cursor: Optional[str]
    #: X only: the account's pinned post, so ``prune`` counts it as seen.
    pinned_id: Optional[str] = None


class FetchStop(Exception):
    """The provider answered in a way that ends this stream's walk."""

    def __init__(self, reason: str, *, status: Optional[str] = None):
        super().__init__(reason)
        self.reason = reason
        #: None = ``failed`` on the first page, ``partial`` after one landed.
        self.status = status


#: Each network's page module (``fetch_page``, ``walk_context``), by platform.
_MODULES = {
    "x": "pages_x",
    "threads": "pages_threads",
    "bluesky": "pages_bluesky",
    "tiktok": "pages_tiktok",
    "instagram": "pages_instagram",
    "facebook": "pages_facebook",
    "pinterest": "pages_pinterest",
}


def _module(platform: str):
    from importlib import import_module

    name = _MODULES.get(platform)
    if name is None:
        raise ValueError(f"no page walker for platform {platform!r}")
    return import_module(f"{__package__}.{name}")


def _fetcher(platform: str):
    module = _module(platform)
    return module.fetch_page, module.walk_context


def per_post_insights(platform: Optional[str]) -> bool:
    """Whether a post's counts cost a call of their own on ``platform`` (Threads,
    Instagram): a refresh then keeps an older post's counts read within the day
    (``execute._kept_counts``)."""
    if platform not in _MODULES:
        return False
    return bool(getattr(_module(platform), "PER_POST_INSIGHTS", False))


async def iter_platform_pages(
    connection,
    stream: str,
    *,
    max_requests: int = MAX_PROVIDER_REQUESTS_PER_STREAM,
    client: Optional[httpx.AsyncClient] = None,
    page_size: Optional[int] = None,
    extra_context: Optional[dict] = None,
) -> AsyncIterator[Page | WalkResult]:
    """Walk one stream of a network from the head, a ``Page`` per request.

    ``page_size`` is the import's count ("the last 30"): a page never asks for
    more, so the walk does not overshoot it by a whole 100-item page."""
    if stream not in CONTENT_STREAMS:
        raise ValueError(f"unknown stream: {stream!r}")
    platform = connection.platform
    fetch, walk_context = _fetcher(platform)
    # Plain locals, read once: the walk commits between pages, and an ORM
    # attribute read after a commit would reopen a transaction across the
    # next request (backend.md, no transaction across a network call).
    context = walk_context(connection)
    if page_size:
        context["limit"] = max(1, int(page_size))
    if extra_context:
        context.update(extra_context)
    owns_client = client is None
    client = client or httpx.AsyncClient(timeout=30.0)
    cursor: Optional[str] = None
    pages = 0
    items_seen = 0
    result: Optional[WalkResult] = None
    try:
        for index in range(max(1, max_requests)):
            try:
                got = await fetch(client, context, stream, cursor)
            except FetchStop as stop:
                result = WalkResult(
                    pages=pages, next_cursor=cursor, items=items_seen,
                    status=stop.status or ("failed" if pages == 0 else "partial"),
                    stop_reason=stop.reason,
                )
                break
            except httpx.HTTPError as exc:
                detail = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
                log = logger.error if index == 0 else logger.warning
                log(
                    "x_data: %s %s page %d transport failure: %s",
                    platform, stream, index, detail,
                    extra={"failure_kind": "x_data_provider", "platform": platform},
                )
                result = WalkResult(
                    pages=pages, next_cursor=cursor, items=items_seen,
                    status="failed" if index == 0 else "partial", stop_reason="transport",
                )
                break
            except (ValueError, TypeError, AttributeError, KeyError):
                logger.error(
                    "x_data: %s %s page %d has an invalid provider response",
                    platform, stream, index, exc_info=True,
                    extra={"failure_kind": "x_data_provider", "platform": platform},
                )
                result = WalkResult(
                    pages=pages, next_cursor=cursor, items=items_seen,
                    status="failed" if pages == 0 else "partial",
                    stop_reason="invalid_response",
                )
                break
            pages += 1
            items_seen += len(got.items)
            yield Page(
                index=index, items=got.items, ids=got.ids, next_cursor=got.next_cursor,
                pinned_id=got.pinned_id,
            )
            if not got.ids:
                result = WalkResult(
                    pages=pages, next_cursor=CURSOR_END, items=items_seen,
                    stop_reason="empty_page",
                )
                break
            if not got.next_cursor:
                result = WalkResult(
                    pages=pages, next_cursor=CURSOR_END, items=items_seen,
                    stop_reason="no_cursor",
                )
                break
            if got.next_cursor == cursor:
                result = WalkResult(
                    pages=pages, next_cursor=CURSOR_END, items=items_seen,
                    stop_reason="cursor_stalled",
                )
                break
            cursor = got.next_cursor
        else:
            cap = max(1, max_requests)
            if cap == MAX_PROVIDER_REQUESTS_PER_STREAM:
                logger.warning(
                    "x_data: %s %s walk hit the %d-request safety cap (%d items)",
                    platform, stream, cap, items_seen,
                    extra={"failure_kind": "x_data_safety_cap", "platform": platform},
                )
                stop_reason = "safety_cap"
            else:
                stop_reason = "page_budget"
            result = WalkResult(
                pages=pages, next_cursor=cursor, items=items_seen, stop_reason=stop_reason
            )
        yield result or WalkResult(pages=pages, next_cursor=cursor, items=items_seen)
    finally:
        if owns_client:
            await client.aclose()


def http_failure(platform: str, stream: str, response: httpx.Response) -> FetchStop:
    """Log a non-200 page the way the X walker does, and the stop it means."""
    logger.warning(
        "x_data: %s %s page returned %s: %s",
        platform, stream, response.status_code, response.text[:300],
        extra={"failure_kind": "x_data_provider", "platform": platform},
    )
    return FetchStop(f"http_{response.status_code}")


__all__ = [
    "Fetched",
    "FetchStop",
    "REPLY_PERMISSION_MISSING",
    "TOKEN_EXPIRED",
    "http_failure",
    "iter_platform_pages",
    "per_post_insights",
]
