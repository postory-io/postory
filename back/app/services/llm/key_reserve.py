"""Room on the server's OpenRouter key kept for others: this edition keeps none, every picture and video is made while
the key itself pays. A module of this path may hold some accounts back."""

from __future__ import annotations

from sqlalchemy.orm import Session


def withheld(db: Session, user_id) -> bool:
    """Whether this user's picture or video is not started now, though the key could still pay for it."""
    return False
