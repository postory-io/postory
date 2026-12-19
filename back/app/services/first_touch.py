"""Where a visitor came from before signing up: not kept in the open edition."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional


def current() -> Optional[dict[str, str]]:
    return None


def stamp(row: Any) -> None:
    return None


def stamp_and_commit(db: Any, row: Any) -> None:
    return None


def event_props(stored: Optional[dict[str, Any]], live: Optional[dict[str, Any]] = None, *,
                at: Optional[datetime] = None) -> dict[str, str]:
    return {}
