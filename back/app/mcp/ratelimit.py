"""Per-user fixed-window caps for the MCP surface.

The threat these exist for is an agent LOOP, not a person at a keyboard: a chat
agent that decides to "check whether it published" can call a tool hundreds of
times a minute, and a publish loop costs real money and real reputation. So
every tool class gets its own bucket and the mutating classes are capped low
enough that a runaway loop stops after a handful of actions.

Fixed windows, one Redis key per (user, class, window), ``INCR`` + ``EXPIRE`` in
one pipeline — the ``task_redis`` idiom. A sliding window would be more precise
and cost a sorted set per user; the imprecision at a window edge is worth far
less than the simplicity here.

**Redis down: READ fails open, everything else fails closed.** A read that
answers without a cap is a bounded risk; a publish or a delete that does is
not, and the caps are the only thing standing between a compromised connector
and a hundred posts. Numbers live in ``config.py`` beside the kill switches.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from enum import Enum
from typing import Optional
from uuid import UUID

from app.config import settings
from app.mcp.errors import RateLimited, Unavailable

logger = logging.getLogger(__name__)

_MINUTE = 60
_HOUR = 3600
_DAY = 86400


class RateClass(str, Enum):
    """Which bucket a call is charged to. ``NONE`` charges nothing — used by
    tools that charge a different bucket themselves, at dispatch."""

    READ = "READ"
    SEARCH = "SEARCH"
    WRITE = "WRITE"
    MEDIA = "MEDIA"
    DELETE = "DELETE"
    PUBLISH = "PUBLISH"
    IMPORT = "IMPORT"
    NONE = "NONE"


#: (window label, window seconds, settings attribute holding the cap).
#: A class simply has no entry for a window the plan's table leaves blank.
_WINDOWS: dict[RateClass, tuple[tuple[str, int, str], ...]] = {
    RateClass.READ: (
        ("m", _MINUTE, "mcp_read_per_minute"),
        ("d", _DAY, "mcp_read_daily_cap"),
    ),
    RateClass.SEARCH: (
        ("m", _MINUTE, "mcp_search_per_minute"),
        ("d", _DAY, "mcp_search_daily_cap"),
    ),
    RateClass.WRITE: (
        ("m", _MINUTE, "mcp_write_per_minute"),
        ("d", _DAY, "mcp_write_daily_cap"),
    ),
    RateClass.MEDIA: (
        ("m", _MINUTE, "mcp_media_per_minute"),
        ("d", _DAY, "mcp_media_daily_cap"),
    ),
    RateClass.DELETE: (
        ("h", _HOUR, "mcp_delete_hourly_cap"),
        ("d", _DAY, "mcp_delete_daily_cap"),
    ),
    # Daily only: the per-X-account pace (``services/publish/pacing.py``) is
    # what spaces posts out; this is the per-user runaway ceiling.
    RateClass.PUBLISH: (("d", _DAY, "mcp_publish_daily_cap"),),
    # Per-minute and daily like WRITE: an import is bounded by the user's
    # credits, so this is the loop ceiling, not the cost control.
    RateClass.IMPORT: (
        ("m", _MINUTE, "mcp_import_per_minute"),
        ("d", _DAY, "mcp_import_daily_cap"),
    ),
    RateClass.NONE: (),
}

#: The one class that keeps working when Redis is unreachable.
_FAIL_OPEN = frozenset({RateClass.READ})

_WINDOW_NAMES = {"m": "minute", "h": "hour", "d": "day"}


def _key(user_id: UUID | str, rate_class: RateClass, label: str, bucket: int) -> str:
    return f"mcp:rl:{user_id}:{rate_class.value}:{label}{bucket}"


def _cap(attr: str) -> int:
    return int(getattr(settings, attr))


def _limited(rate_class: RateClass, label: str, seconds: int, bucket: int,
             cap: int, current: int) -> RateLimited:
    reset_at = datetime.fromtimestamp((bucket + 1) * seconds, tz=timezone.utc)
    window = _WINDOW_NAMES[label]
    # The key is per USER (``_key``), so every cap — publish included — is
    # one budget across all of the user's accounts and AI apps. Said in
    # the refusal: a user with two accounts otherwise reads it as per-account.
    return RateLimited(
        f"You have reached Postory's limit of {cap} {rate_class.value.lower()} "
        f"actions per {window} for AI apps. The limit is shared across all "
        f"your accounts. {_resets(reset_at)}",
        # `/api/v1` answers it in its own words (`api/v1_rest_text`).
        message_id="rate_limited",
        limit=cap,
        current=current,
        reset_at=reset_at.isoformat(),
        rate_class=rate_class.value,
        window=window,
    )


def _resets(reset_at: datetime) -> str:
    """When the spent window opens again, as a fact (a daily cap said "It
    resets shortly" hours before it did — QA)."""
    seconds = max(0, int((reset_at - datetime.now(timezone.utc)).total_seconds()))
    stamp = reset_at.strftime("%H:%M UTC")
    if seconds < 90:
        return "It resets within a minute."
    if seconds < 90 * 60:
        return f"It resets at {stamp}, in about {max(1, round(seconds / 60))} minutes."
    return f"It resets at {stamp}, in about {round(seconds / 3600)} hours."


def _counts(user_id: UUID | str, rate_class: RateClass, cost: int):
    """``(label, seconds, cap_attr, bucket, count)`` per window after adding
    ``cost`` (0 reads without charging). Raises when Redis is unreachable."""
    from app.services.task_redis import get_redis

    now = datetime.now(timezone.utc).timestamp()
    redis = get_redis()
    pipe = redis.pipeline()
    buckets: list[tuple[str, int, str, int]] = []
    for label, seconds, cap_attr in _WINDOWS.get(rate_class, ()):
        bucket = int(now // seconds)
        buckets.append((label, seconds, cap_attr, bucket))
        key = _key(user_id, rate_class, label, bucket)
        if cost:
            pipe.incrby(key, cost)
            # Re-set on every call: cheap, and it repairs a key that somehow
            # lost its TTL instead of leaving it in Redis forever.
            pipe.expire(key, seconds + 60)
        else:
            pipe.get(key)
    results = pipe.execute()
    # results alternate INCRBY, EXPIRE per window when charging.
    counts = results[0::2] if cost else results
    return [(*b, int(c or 0)) for b, c in zip(buckets, counts)]


def _unreachable(rate_class: RateClass) -> None:
    logger.error(
        "MCP rate-limit counters unreachable (class=%s)",
        rate_class.value,
        exc_info=True,
        extra={"failure_kind": "mcp_ratelimit_unavailable"},
    )
    if rate_class in _FAIL_OPEN:
        return
    raise Unavailable(
        "Postory cannot check its safety limits right now, so this action "
        "was not performed. Try again in a minute."
    )


def take(user_id: UUID | str, rate_class: RateClass, *, cost: int = 1) -> None:
    """Charge ``cost`` against every window of ``rate_class``.

    Raises :class:`RateLimited` when a window is spent and :class:`Unavailable`
    when the counters cannot be reached and the class must fail closed. The
    charge stands even when refused: a looping agent keeps paying.
    """
    if not _WINDOWS.get(rate_class):
        return
    try:
        windows = _counts(user_id, rate_class, cost)
    except Exception:
        _unreachable(rate_class)
        return
    for label, seconds, cap_attr, bucket, current in windows:
        cap = _cap(cap_attr)
        if cap > 0 and current > cap:
            raise _limited(rate_class, label, seconds, bucket, cap, current)


def take_hourly(user_id: UUID | str, name: str, cap: int, what: str) -> None:
    """Charge one call of the operation ``name`` against its own hourly cap,
    on top of its class buckets: an operation the web app limits per hour
    (a feed's preview, add, check — each fetches an arbitrary URL) is bounded
    no looser here. ``what`` is the plural the refusal names ("feed previews").
    Fails closed when Redis is unreachable; the charge stands when refused."""
    from app.services.task_redis import get_redis

    bucket = int(datetime.now(timezone.utc).timestamp() // _HOUR)
    key = f"mcp:rl:{user_id}:op:{name}:h{bucket}"
    try:
        pipe = get_redis().pipeline()
        pipe.incr(key)
        pipe.expire(key, _HOUR + 60)
        current = int(pipe.execute()[0] or 0)
    except Exception:
        _unreachable(RateClass.WRITE)
        return
    if current > cap:
        reset_at = datetime.fromtimestamp((bucket + 1) * _HOUR, tz=timezone.utc)
        raise RateLimited(
            # Transport-neutral words: one sentence on MCP and /api/v1.
            f"You have reached Postory's limit of {cap} {what} per hour. {_resets(reset_at)}",
            limit=cap,
            current=current,
            reset_at=reset_at.isoformat(),
            window="hour",
        )


def check(user_id: UUID | str, rate_class: RateClass) -> None:
    """Refuse as :func:`take` would when a window is already spent, charging
    nothing. For an action that pays only once it succeeded
    (:func:`charge`) — the upload card's files, so a refused file
    or a 429 never spends the user's budget."""
    if not _WINDOWS.get(rate_class):
        return
    try:
        windows = _counts(user_id, rate_class, 0)
    except Exception:
        _unreachable(rate_class)
        return
    for label, seconds, cap_attr, bucket, current in windows:
        cap = _cap(cap_attr)
        if cap > 0 and current >= cap:
            raise _limited(rate_class, label, seconds, bucket, cap, current)


def charge(user_id: UUID | str, rate_class: RateClass, *, cost: int = 1) -> None:
    """Count an action that already happened against every window of
    ``rate_class``. Never refuses and never raises: :func:`check` gated it."""
    if not _WINDOWS.get(rate_class):
        return
    try:
        _counts(user_id, rate_class, cost)
    except Exception:
        logger.error(
            "MCP rate-limit charge lost (class=%s)", rate_class.value, exc_info=True,
            extra={"failure_kind": "mcp_ratelimit_unavailable"},
        )


def peek(
    user_id: UUID | str, rate_class: RateClass
) -> dict[str, Optional[int]]:
    """Current counts per window, for diagnostics. Never raises."""
    out: dict[str, Optional[int]] = {}
    try:
        from app.services.task_redis import get_redis

        redis = get_redis()
        now = datetime.now(timezone.utc).timestamp()
        for label, seconds, cap_attr in _WINDOWS.get(rate_class, ()):
            bucket = int(now // seconds)
            raw = redis.get(_key(user_id, rate_class, label, bucket))
            out[_WINDOW_NAMES[label]] = int(raw) if raw else 0
    except Exception:
        logger.debug("MCP rate-limit peek failed", exc_info=True)
    return out
