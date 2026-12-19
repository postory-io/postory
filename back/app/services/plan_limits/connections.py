"""Connected channels: as many as the user has, none of them paused."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.user import User


def check_social_account_limit(*_args, **_kwargs) -> None:
    return None


def suspended_connection_ids(db: Session, user: User, **_kwargs) -> set:
    return set()


def paused_connection_ids(db: Session, user_id) -> set:
    return set()


def require_connection_active(db: Session, user: User, connection_id) -> None:
    return None


def suspended_connection_message(user: User) -> str:
    return "This channel is paused."
