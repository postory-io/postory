"""No credit ledger in this edition; the lock a generation starts under is kept."""

from __future__ import annotations

from typing import Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.user import User


def acquire_credits_lock(db: Session, user_id) -> None:
    """One generation start at a time per user: the count of what already runs is read under
    it (transaction-scoped)."""
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended('ai_credits:' || :uid, 0))"),
        {"uid": str(user_id)},
    )


def can_purchase(user: User) -> tuple[bool, Optional[str]]:
    return False, None


def trial_open(user: User) -> bool:
    return False


def top_up_line(user: User, goal: str = "", *, forever: bool = True) -> str:
    return ""


def settle_extra_credits(*_args, **_kwargs) -> None:
    return None


def settle_extra_credits_for_user_id(*_args, **_kwargs) -> None:
    return None


def settle_extra_credits_for_user_ids(*_args, **_kwargs) -> None:
    return None


def topped_up_since(db: Session, user_id, since) -> bool:
    return False
