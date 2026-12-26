"""What a chat message and a written post cost by model: nothing here, the providers bill this install's own keys."""

from __future__ import annotations

from typing import Optional


def default_slug() -> Optional[str]:
    """No model prices a turn."""
    return None


def message_credits(slug: Optional[str] = None) -> float:
    return 0.0


def post_credits(slug: Optional[str] = None) -> float:
    return 0.0


def price_list() -> list[dict]:
    return []


__all__ = ["default_slug", "message_credits", "post_credits", "price_list"]
