"""Durable write and bounded recovery of manual edits queued during a chat run."""

import asyncio
import logging
from typing import Any, Awaitable, Callable

from app.services.adk_session import ack_pending_deltas, discard_pending_deltas, peek_pending_deltas

logger = logging.getLogger(__name__)

MAX_INLINE_FLUSH_ATTEMPTS = 3


async def flush_queued_deltas_once(
    user_id: Any, session_id: str, write: Callable[..., Awaitable[Any]],
) -> int:
    """Write the current prefix, then acknowledge exactly that many queued edits."""
    pending = peek_pending_deltas(session_id)
    if not pending:
        return 0
    merged: dict[str, Any] = {}
    for delta in pending:
        merged.update(delta)
    await write(user_id, session_id, merged, with_events=False, bypass_busy_queue=True)
    ack_pending_deltas(session_id, len(pending))
    return len(pending)


async def flush_queued_deltas_inline(
    user_id: Any, session_id: str, write: Callable[..., Awaitable[Any]],
) -> None:
    """Keep the busy flag during short retries, then drop stale snapshots on failure."""
    for attempt in range(1, MAX_INLINE_FLUSH_ATTEMPTS + 1):
        try:
            await flush_queued_deltas_once(user_id, session_id, write)
            return
        except Exception:
            logger.error(
                "[AGENT_TASK] Queued manual-edit flush failed session=%s attempt=%s/%s",
                session_id, attempt, MAX_INLINE_FLUSH_ATTEMPTS, exc_info=True,
            )
            if attempt < MAX_INLINE_FLUSH_ATTEMPTS:
                await asyncio.sleep(0.1 * attempt)
                continue
            try:
                queued = peek_pending_deltas(session_id)
                logger.error(
                    "[AGENT_TASK] Dropping unapplied queued manual edits session=%s keys=%s",
                    session_id, [list(delta) for delta in queued],
                )
                discard_pending_deltas(session_id)
            except Exception:
                logger.error(
                    "[AGENT_TASK] Could not discard failed queued manual edits session=%s",
                    session_id, exc_info=True,
                )
            raise
