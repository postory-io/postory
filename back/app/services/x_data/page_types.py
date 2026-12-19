"""The page contract every archive walker keeps: what one page is, how a walk ends.

``pages.iter_timeline_pages`` (X) and ``pages_platform.iter_platform_pages`` (every
other network) yield a :class:`Page` per fetched page and, when they stop on their
own, one :class:`WalkResult`. ``walk._walk_stream`` and the received-replies stream
read nothing else, so a walker is free in how it reaches its network.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

#: The sentinel a walker puts in ``WalkResult.next_cursor`` when the feed ran
#: out: a fact about one walk, nothing reads it back.
CURSOR_END = "END"

#: A SAFETY STOP, never a budget: the caller stops on its own item target, on
#: overlap or on the end of the feed, and this only catches a walk that would
#: otherwise loop forever on a network that keeps handing out cursors. It stops
#: with ``safety_cap`` and a warning precisely because it should never fire.
MAX_PROVIDER_REQUESTS_PER_STREAM = 200

#: The stop reason for X's own "this account is not viewable" answer (a
#: suspended, withheld or otherwise hidden account): its verdict, not our defect.
USER_UNAVAILABLE = "user_unavailable"

#: Twitter's snowflake epoch, in milliseconds.
_TWEPOCH_MS = 1288834974657


@dataclass
class Page:
    index: int
    items: list[dict]
    #: Every post id the page rendered, of ANY kind — reposts included. A page
    #: of pure reposts is not the end of the timeline.
    ids: set[str]
    next_cursor: Optional[str]
    #: The pinned post's id, posts stream only, so ``prune`` never reads a pinned
    #: post outside the chronological order as missing.
    pinned_id: Optional[str] = None
    #: The oldest ENTRY position on the page: ``prune`` never reaches below it.
    floor_id: Optional[int] = None
    #: Set only when another source than the walker's usual one served the page:
    #: such a walk saves and refreshes, but proves no miss, so it prunes nothing.
    provider: Optional[str] = None


@dataclass
class WalkResult:
    pages: int = 0
    next_cursor: Optional[str] = None
    #: complete | partial | failed
    status: str = "complete"
    stop_reason: Optional[str] = None
    items: int = 0
    extra: dict = field(default_factory=dict)


def snowflake_time(tweet_id) -> Optional[datetime]:
    """When an X id was minted — the fallback for a tweet with no timestamp."""
    try:
        value = int(str(tweet_id))
    except (TypeError, ValueError):
        return None
    return datetime.fromtimestamp(((value >> 22) + _TWEPOCH_MS) / 1000, tz=timezone.utc)


__all__ = [
    "CURSOR_END",
    "MAX_PROVIDER_REQUESTS_PER_STREAM",
    "Page",
    "USER_UNAVAILABLE",
    "WalkResult",
    "snowflake_time",
]
