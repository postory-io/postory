"""An LLM provider's durable key state (``llm_provider_states``), read cached.

A route may read it on every LLM call, so it is answered from a per-process cache held
``CACHE_TTL_S``. A reader that passes ``generation`` (a counter its writer bumps on every
write and keeps where every process reads it) drops its copy as soon as the generation
moves, so a write in one process reaches every other on its next call; without one the
TTL bounds it. A write drops this process's copy at once. A database error returns the
last state this process read or wrote, however old: a key found unusable never comes back
to routing because Postgres blinked. Only a process that never read one falls
back to the empty default, so routing still works without this state.

On an event loop's thread (the turn worker runs every turn on one) a read
that would reach Postgres answers with the last known state and refreshes it in a
thread, one at a time per provider; the next call reads the new state. Only a process
that never read one reads on the loop (the turn worker reads its providers' at boot).
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger(__name__)

CACHE_TTL_S = 60.0


@dataclass(frozen=True)
class ProviderState:
    provider: str
    empty_since: Optional[datetime] = None
    reason: Optional[str] = None
    last_check_at: Optional[datetime] = None
    last_check_result: Optional[str] = None
    next_check_at: Optional[datetime] = None
    last_check_by: Optional[str] = None
    #: Per-key facts of a provider that keeps several keys, ``{key_id: {"since": iso, "reason": str}}``.
    spent_keys: dict = field(default_factory=dict)

    @property
    def empty(self) -> bool:
        return self.empty_since is not None


_cache: dict[str, tuple[float, Optional[str], ProviderState]] = {}
#: The last state read or written per provider, past any TTL: a database error's answer.
_last: dict[str, ProviderState] = {}
_lock = threading.Lock()
_db_error_logged = False


def _session():
    from app.database import SessionLocal

    return SessionLocal()


def _row_state(provider: str, row) -> ProviderState:
    if row is None:
        return ProviderState(provider)
    return ProviderState(
        provider, row.empty_since, row.reason, row.last_check_at, row.last_check_result, row.next_check_at,
        row.last_check_by, dict(row.spent_keys or {}),
    )


def read(provider: str, *, fresh: bool = False, generation: Optional[str] = None) -> ProviderState:
    """The provider's state; from this process's cache unless ``fresh``, or unless
    ``generation`` (the writer's counter, read before this) differs from the cached one."""
    now = time.monotonic()
    if not fresh:
        with _lock:
            hit = _cache.get(provider)
        if hit and now - hit[0] < CACHE_TTL_S and (generation is None or generation == hit[1]):
            return hit[2]
    if _on_loop_thread():
        with _lock:
            known = _last.get(provider)
            start = known is not None and provider not in _refreshing
            if start:
                _refreshing.add(provider)
        if known is not None:
            if start:
                from app.services.loop_safe_locks import run_soon_off_loop

                run_soon_off_loop(_refresh, provider, generation)
            return known
    return _read_db(provider, now, generation)


_refreshing: set[str] = set()


def _on_loop_thread() -> bool:
    import asyncio

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def _refresh(provider: str, generation: Optional[str]) -> None:
    try:
        _read_db(provider, time.monotonic(), generation)
    finally:
        with _lock:
            _refreshing.discard(provider)


def _read_db(provider: str, now: float, generation: Optional[str]) -> ProviderState:
    global _db_error_logged
    from app.models.llm_provider_state import LlmProviderState

    try:
        db = _session()
        try:
            state = _row_state(provider, db.get(LlmProviderState, provider))
        finally:
            db.close()
    except Exception as exc:  # noqa: BLE001 — no state must never stop an LLM call
        with _lock:
            last = _last.get(provider)
        if not _db_error_logged:
            _db_error_logged = True
            logger.warning(
                "LLM provider state unreadable, %s: %r",
                f"keeping {provider}'s last known state" if last else f"treating {provider} as available", exc,
            )
        return last if last is not None else ProviderState(provider)
    _remember(provider, state, now=now, generation=generation)
    return state


def _remember(provider: str, state: ProviderState, *, now: float, generation: Optional[str]) -> None:
    with _lock:
        _cache[provider] = (now, generation, state)
        _last[provider] = state


def write(
    provider: str,
    *,
    empty: bool,
    reason: Optional[str] = None,
    check_result: Optional[str] = None,
    check_by: Optional[str] = None,
    next_check_at: Optional[datetime] = None,
    since: Optional[datetime] = None,
) -> ProviderState:
    """Set a whole-key state. ``empty``: the key found empty — ``empty_since`` is
    ``since`` when given, else the first one kept, else now; not ``empty``: available. ``check_result``: a check's outcome and
    ``check_by`` who ran it, stamped with now in ``last_check_*``."""
    from app.models.llm_provider_state import LlmProviderState

    now = datetime.now(timezone.utc)
    db = _session()
    try:
        row = db.get(LlmProviderState, provider, with_for_update=True)
        if row is None:
            row = LlmProviderState(provider=provider)
            db.add(row)
        if empty:
            if since is not None:
                row.empty_since = since
            elif row.empty_since is None:
                row.empty_since = now
            if reason:
                row.reason = reason[:200]
        else:
            row.empty_since = None
            row.reason = None
        if check_result is not None:
            row.last_check_at = now
            row.last_check_result = check_result[:200]
            row.last_check_by = (check_by or "")[:200] or None
        row.next_check_at = next_check_at
        db.commit()
        state = _row_state(provider, row)
    finally:
        db.close()
    forget_cache(provider)
    with _lock:
        _last[provider] = state
    return state


def forget_cache(provider: Optional[str] = None) -> None:
    """Drop ``provider``'s cached state, or every one (tests; a process that must read
    the row now). ``provider``: its last known state stays, a database error's answer;
    every one (tests): that too."""
    with _lock:
        if provider is None:
            _cache.clear()
            _last.clear()
        else:
            _cache.pop(provider, None)
