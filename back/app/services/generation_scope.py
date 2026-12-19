"""Which post generation the code running now belongs to.

A turn an AI app or the API started through ``generate_post`` carries its
``post_generations`` id in its queue payload; the worker binds it around the run
(:func:`bound`), and every write and reservation made inside reads it
(:func:`current`): a draft's receipt, an image's and a format's reservation, the
``max_credits`` gate. Every other turn, request and job has none, and nothing
changes for it. A context variable, as the turn's credit meter is
(``turn_credits.metered``): the run's tasks and ``asyncio.to_thread`` /
``run_off_loop`` threads share it; a thread started off the default executor
(``run_soon_off_loop``) does not, so what it settles names its row.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator, Optional
from uuid import UUID

_GENERATION: ContextVar[Optional[UUID]] = ContextVar("post_generation", default=None)


def parse(value: Any) -> Optional[UUID]:
    """The id as a UUID; None for none or an unreadable one."""
    if value is None or isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except ValueError:
        return None


def current() -> Optional[UUID]:
    return _GENERATION.get()


@contextmanager
def bound(generation_id: Any) -> Iterator[Optional[UUID]]:
    """Run the block as that generation's (None: as none's)."""
    token = _GENERATION.set(parse(generation_id))
    try:
        yield _GENERATION.get()
    finally:
        _GENERATION.reset(token)


__all__ = ["bound", "current", "parse"]
