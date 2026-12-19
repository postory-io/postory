"""Whether an account may start anything right now: in the open edition, always."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Optional

from app.models.user import User


class AccessState(str, Enum):
    ACTIVE = "active"
    TRIALING = "trialing"
    LAPSED = "lapsed"


class SubscriptionRequired(Exception):
    """An account with no plan asked for more than a draft. Never raised here; the
    handlers that answer it are the same in every edition."""

    http_status = 403
    code = "subscription_required"

    def __init__(self, message: Optional[str] = None) -> None:
        self.message = message or "This account can't do that."
        super().__init__(self.message)

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "state": AccessState.LAPSED.value,
            "upgrade_message": self.message,
            "message": self.message,
        }


def access_state(user: User, now: Optional[datetime] = None) -> AccessState:
    return AccessState.ACTIVE


def is_trialing(user: User) -> bool:
    return False


def is_read_only(user: User, now: Optional[datetime] = None) -> bool:
    return False


def has_write_access(user: User, now: Optional[datetime] = None) -> bool:
    return True


def require_write_access(user: User, now: Optional[datetime] = None) -> None:
    return None


def connection_maintenance_eligible(user: User, now: Optional[datetime] = None) -> bool:
    """Background work keeps every account's connections alive."""
    return True
