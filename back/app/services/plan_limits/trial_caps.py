"""No trial in this edition, so none of its caps."""

from __future__ import annotations

from typing import Optional

from sqlalchemy.orm import Session

from app.models.user import User


def applies(user: User) -> bool:
    return False


def started(db: Session, user: User) -> tuple[int, int]:
    return 0, 0


def image_cap(user: User) -> Optional[float]:
    return None


def require_image(*_args, **_kwargs) -> None:
    return None


def require_video(*_args, **_kwargs) -> None:
    return None
