"""The media library's room: the disk or bucket this install was given, so nothing here caps it."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Session

from app.models.user import User

from .library_usage import library_used  # noqa: F401  (read from here by name too)


def library_bytes_limit(db: Session, user: User, now: Optional[datetime] = None) -> Optional[int]:
    """None: no limit."""
    return None


def check_library_room(db: Session, user: User, extra_bytes: int, *, explicit: bool = True) -> None:
    """Always room: the library holds what the server's own storage holds."""
    return None
