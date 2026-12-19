"""Nothing here costs credits: the providers bill the keys in this install's own settings."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Session

from app.models.user import User


def credits_remaining(db: Session, user: User, now: Optional[datetime] = None) -> Optional[float]:
    """None: not counted."""
    return None


def check_chat_credits(*_args, **_kwargs) -> None:
    return None


def check_credit_limit(*_args, **_kwargs) -> None:
    return None


def maybe_warn_credit_usage(*_args, **_kwargs) -> None:
    return None
