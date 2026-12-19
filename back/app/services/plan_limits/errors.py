"""The limit refusals every edition raises (mapped to HTTP responses by handlers in app/main.py)."""

from __future__ import annotations

from datetime import datetime
from typing import Optional


class LimitExceeded(Exception):
    """A metered cap was reached. Maps to HTTP 429.

    ``reason`` is the structured case a client may branch on (its copy, its
    translation); ``upgrade_message`` is English prose for display only and is
    never matched. Emitted only when set, so a writer without one
    keeps its envelope unchanged.
    """

    http_status = 429

    def __init__(
        self,
        code: str,
        metric: str,
        current: float,
        limit: Optional[float],
        plan: str,
        reset_at: Optional[datetime] = None,
        upgrade_message: Optional[str] = None,
        reason: Optional[str] = None,
        file_bytes: Optional[int] = None,
    ) -> None:
        self.code = code
        self.metric = metric
        self.current = current
        self.limit = limit
        self.plan = plan
        self.reset_at = reset_at
        self.upgrade_message = upgrade_message or "You've reached your plan limit."
        self.reason = reason
        self.file_bytes = file_bytes
        super().__init__(self.upgrade_message)

    def to_dict(self) -> dict:
        body = {
            "code": self.code,
            "metric": self.metric,
            "current": self.current,
            "limit": self.limit,
            "plan": self.plan,
            "reset_at": self.reset_at.isoformat() if self.reset_at else None,
            "upgrade_message": self.upgrade_message,
        }
        if self.file_bytes is not None:
            body["file_bytes"] = self.file_bytes
        if self.reason is not None:
            body["reason"] = self.reason
        return body


class FeatureLocked(Exception):
    """A plan-gated feature is not available on the user's plan. Maps to HTTP 403."""

    http_status = 403

    def __init__(self, metric: str, plan: str, upgrade_message: Optional[str] = None) -> None:
        self.code = "feature_locked"
        self.metric = metric
        self.plan = plan
        self.upgrade_message = upgrade_message or "This feature requires a higher plan."
        super().__init__(self.upgrade_message)

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "metric": self.metric,
            "plan": self.plan,
            "upgrade_message": self.upgrade_message,
        }
