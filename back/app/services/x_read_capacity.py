"""The wall in front of an X account read: is X answering reads right now?

An X refresh asks here before it is created, again when its task starts, and
every tenth page of a walk (``x_data.runs``, ``tasks.x_import``, ``x_data.walk``),
and a refusal is :class:`AtCapacity` — the run is not created, or lands
``partial`` with every row it already saved.

Here the reads go to the official X API with the account's own token, and the
one wall is X's own: a 429 says when its window resets (``x-rate-limit-reset``),
:func:`note_rate_limited` keeps that moment and :func:`ensure_available` refuses
until it passes. Unknown (no 429 seen, or Redis down) is open: the next request
will tell.
"""

from __future__ import annotations

import logging
import time
from typing import Optional

from app.services.guest_guard_core import AtCapacity
from app.services.task_redis import get_redis

logger = logging.getLogger(__name__)

_KEY = "xread:v1:limited_until"
#: How long a 429 with no reset header holds the wall.
DEFAULT_WAIT_SECONDS = 60
#: The longest a reset header may hold it: X's windows are 15 minutes.
MAX_WAIT_SECONDS = 15 * 60

AT_CAPACITY_MESSAGE = "X is limiting reads right now. Please try again in a few minutes."
#: Whether a read uses the account's own token, so a dead login stops it (``x_data.platform_run``).
READS_WITH_ACCOUNT_TOKEN = True
#: What an agent is told when this wall refuses a refresh (the MCP ``provider_busy`` answer, the chat's line).
BUSY_MESSAGE = (
    "X is limiting reads for this server's X app (HTTP 429), so nothing can be fetched right now. "
    "Try again in a few minutes."
)


def note_rate_limited(reset_epoch: Optional[int]) -> None:
    """Hold the wall until X's window resets (epoch seconds), or a minute when unknown."""
    now = int(time.time())
    until = reset_epoch if reset_epoch and reset_epoch > now else now + DEFAULT_WAIT_SECONDS
    until = min(until, now + MAX_WAIT_SECONDS)
    try:
        get_redis().set(_KEY, str(until), ex=max(1, until - now))
    except Exception:  # noqa: BLE001 - the wall is advice; the 429 itself already stopped the walk
        logger.warning("x read capacity: could not record the rate limit", exc_info=True)


def limited_until() -> Optional[int]:
    """When X's read window resets, while it is closed; None when open or unknown."""
    try:
        raw = get_redis().get(_KEY)
    except Exception:  # noqa: BLE001 - unknown is open
        logger.warning("x read capacity: state read failed", exc_info=True)
        return None
    try:
        until = int(raw.decode() if isinstance(raw, bytes) else raw) if raw else None
    except (TypeError, ValueError):
        return None
    return until if until and until > time.time() else None


def ensure_available() -> None:
    """Raise :class:`AtCapacity` while X is rate-limiting this server's reads."""
    if limited_until() is not None:
        logger.warning(
            "x read capacity: X is rate-limiting reads, refusing live work",
            extra={"failure_kind": "x_read_rate_limited"},
        )
        raise AtCapacity(AT_CAPACITY_MESSAGE)
