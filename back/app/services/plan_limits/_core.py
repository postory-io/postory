"""Whether limits apply (never), and the window usage is shown over (the calendar month)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from app.models.user import User
from app.services.access import SubscriptionRequired, require_write_access  # noqa: F401 - re-exported

from .errors import FeatureLocked, LimitExceeded  # noqa: F401 - re-exported

#: How long an unfinished post-assistant request counts as still running.
ASSISTANT_RESERVATION_TTL_SECONDS = 600


def enforcement_active(user: Optional[User]) -> bool:
    return False


def get_billing_period(user: User, now: Optional[datetime] = None) -> tuple[datetime, datetime]:
    """``[start, end)`` of the calendar month (UTC) that holds ``now``."""
    now = now or datetime.now(timezone.utc)
    now = now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    end = start.replace(year=start.year + 1, month=1) if start.month == 12 else start.replace(month=start.month + 1)
    return start, end
