"""In-memory progress of one connection refresh, for a caller that shows it.

A long refresh would otherwise sit at its first stage for its whole length,
which can be most of a minute on a large account. A caller wraps the refresh in ``track()``; the refresh
reports into it with no new argument on any connector signature:

- the stage: every connector sets ``SocialConnection.processing_stage`` as it
  goes (``fetching_posts`` first); a listener on that attribute records the
  value in memory, so it is seen even when the connector coalesces its commits;
- the per-media calls: ``threads_fetch.fetch_media_insights`` plans and ticks
  each insights call (``kind`` = post / reply).

Outside ``track()`` every hook is a no-op, so the connect and "Refresh data"
flows behave exactly as before. The tracker lives in a ContextVar, which asyncio
copies into every task the refresh starts (the same object, so counts are shared).
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Iterator

from sqlalchemy import event

from app.models.social_connection import SocialConnection


@dataclass
class RefreshProgress:
    #: True once the connector set any stage (``fetching_posts`` is the first).
    posts_started: bool = False
    #: insights calls planned / finished, by kind ("post", "reply").
    planned: dict[str, int] = field(default_factory=dict)
    done: dict[str, int] = field(default_factory=dict)


_current: ContextVar[RefreshProgress | None] = ContextVar("refresh_progress", default=None)


@contextmanager
def track() -> Iterator[RefreshProgress]:
    progress = RefreshProgress()
    token = _current.set(progress)
    try:
        yield progress
    finally:
        _current.reset(token)


def plan(kind: str, count: int) -> None:
    progress = _current.get()
    if progress is not None and count:
        progress.planned[kind] = progress.planned.get(kind, 0) + count


def advance(kind: str) -> None:
    progress = _current.get()
    if progress is not None:
        progress.done[kind] = progress.done.get(kind, 0) + 1


@event.listens_for(SocialConnection.processing_stage, "set")
def _on_stage_set(_target, value, _old, _initiator) -> None:
    progress = _current.get()
    if progress is not None and value:
        progress.posts_started = True
