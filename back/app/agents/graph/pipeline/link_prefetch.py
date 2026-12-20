"""A link in the current message is fetched beside the intent router.

The link node used to start its fetch (a page or video read, often over ten seconds) only
after the router's model call (~2.6 s) had returned, though the URL is known from
the message at the posts entry. ``start_link_prefetch`` starts the same extraction
there, into a scratch state (a background task never writes the session's state);
``link_context_node`` adopts it when it reaches the same URL
(``take_link_prefetch``), its bound (``context.link_timeout_s``) counted from this start; so does the
Post assistant's source node (``assist_source``), whose read the hand-off's
link node then reuses. A route that reads no link cancels it at once
(``cancel_link_prefetch``: the route mapper), so no summary call is spent on a
turn that does not use it. Whatever is still running when the turn ends (a Stop
too) is cancelled by ``settle_link_fetches`` and awaited briefly: a page read holds
only HTTP connections, which a cancel closes (no browser).

Only the current message's own URL is fetched: button turns (Recreate) and the
earlier-message source (``EARLIER_SOURCE_URL_KEY``) keep the node's own fetch.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from app.agents.graph.pipeline import kept_sources, priced_links, saved_post_link
from app.agents.graph.pipeline.source_request import turn_url
from app.agents.shared.constants import TURN_INTENT_KEY
from app.agents.tools.link_tools.shared import unfinished_link

logger = logging.getLogger(__name__)

# A link this turn could not read, ``{"url", "reason", "error"}`` (reason: timeout,
# extract_failed, no_readable_text, a YouTube read's own code): set by ``context.read_turn_link``, reset per turn
# by the domain entry. The Post assistant answers from it, and its hand-off's link node
# fails with it instead of fetching the link a second time.
LINK_READ_FAILED_KEY = "_link_read_failed"


@dataclass
class LinkPrefetch:
    task: asyncio.Future
    started: float
    url: str
    scratch: dict = field(default_factory=dict)
    done_at: Optional[float] = None


# Started fetches, by turn (session id : invocation id).
_PENDING: dict[str, LinkPrefetch] = {}
# How long the turn's end waits for its cancelled prefetches to finish unwinding.
SETTLE_GRACE_S = 2.0
# The last link extraction's timing, by session: read once by the turn's timing event.
_TIMING: dict[str, dict[str, int]] = {}


def _turn_key(ctx: Any) -> str:
    return f"{ctx.state.get('_session_id') or ''}:{getattr(ctx, 'invocation_id', None) or ''}"


def start_link_prefetch(ctx: Any) -> None:
    """Start extracting the current message's link, unless a button sent the turn or it is cached."""
    state = ctx.state
    if state.get(TURN_INTENT_KEY):
        return
    message = state.get("_turn_message", "") or ""
    url = turn_url(state, message)
    if not url or unfinished_link(url) or kept_sources.find(state, url) is not None:
        return
    if saved_post_link.is_ours(url):  # read from the database, never as a page
        return
    key = _turn_key(ctx)
    if key in _PENDING:
        return
    for stale in [k for k, entry in _PENDING.items() if entry.task.done()]:
        _PENDING.pop(stale, None)
    # Its price is reserved before the read, as the node's own fetch (``priced_links``).
    scratch: dict = {}
    prefetch = LinkPrefetch(
        task=asyncio.ensure_future(priced_links.read(url, scratch)),
        started=time.monotonic(), url=url, scratch=scratch,
    )

    def _done(_task: asyncio.Future) -> None:
        prefetch.done_at = time.monotonic()

    prefetch.task.add_done_callback(_done)
    _PENDING[key] = prefetch
    logger.info("[GRAPH] link prefetch started beside the router: %s", url)


def _cancel(prefetch: LinkPrefetch, why: str) -> None:
    task = prefetch.task
    # A read that ended unused, now or before its cancel reached it, gives back what it reserved.
    task.add_done_callback(lambda done: None if done.cancelled() or done.exception() else
                           priced_links.release(done.result()))
    if task.done():
        return
    task.cancel()
    logger.info("[GRAPH] link prefetch of %s cancelled: %s", prefetch.url, why)


def take_link_prefetch(ctx: Any, url: str) -> Optional[LinkPrefetch]:
    """This turn's prefetch of ``url`` for the link node; one for another source is cancelled."""
    prefetch = _PENDING.pop(_turn_key(ctx), None)
    if prefetch is None:
        return None
    if prefetch.url != url:
        _cancel(prefetch, "the link node reads another source")
        return None
    return prefetch


def cancel_link_prefetch(ctx: Any, why: str) -> None:
    """The turn will not run the link node: stop its prefetch now, before a summary call."""
    prefetch = _PENDING.pop(_turn_key(ctx), None)
    if prefetch is not None:
        _cancel(prefetch, why)


async def settle_link_fetches(session_id: str, grace_s: Optional[float] = None) -> None:
    """The turn is over: cancel its prefetches still running and await them up to
    ``grace_s`` (``SETTLE_GRACE_S``), so none is left pending on the loop."""
    session_id = str(session_id or "")
    loop = asyncio.get_running_loop()
    stopping = []
    for key in [k for k in _PENDING if k.startswith(f"{session_id}:")]:
        prefetch = _PENDING.pop(key)
        _cancel(prefetch, "the turn ended")
        if not prefetch.task.done() and prefetch.task.get_loop() is loop:
            stopping.append(prefetch.task)
    if not stopping:
        return
    grace_s = SETTLE_GRACE_S if grace_s is None else grace_s
    _, still = await asyncio.wait(stopping, timeout=grace_s)
    if still:
        logger.error("[GRAPH] %d link extraction(s) still running %.0fs after their cancel", len(still), grace_s)


def record_link_timing(state: Any, started: float, waited_from: float, prefetched: Optional[LinkPrefetch]) -> None:
    """How long this turn's extraction took, and how much of it ran before the node waited."""
    ended = (prefetched.done_at if prefetched and prefetched.done_at else None) or time.monotonic()
    saved = max(0.0, min(ended, waited_from) - started) if prefetched else 0.0
    _TIMING[str(state.get("_session_id") or "")] = {
        "link_extract_ms": round((ended - started) * 1000),
        "link_prefetch_saved_ms": round(saved * 1000),
    }


def pop_link_timing(session_id: str) -> dict[str, int]:
    """The session's link timing from this turn, once ({} when no link was extracted)."""
    return _TIMING.pop(str(session_id), {})
