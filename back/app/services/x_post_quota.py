"""Posts to X are not counted in the open edition: X bills this install's own app."""

from __future__ import annotations

from decimal import Decimal
from typing import Optional

from sqlalchemy.orm import Session

from app.models.user import User

SCHEDULED_POST = "scheduled_post"
PUBLISH_TASK = "publish_task"
AUTO_REPLY = "auto_reply"


def quota(db: Session, user: User, *_args, **_kwargs) -> None:
    """None: this account's posts are not counted."""
    return None


def held_credits(db: Session, user_id, **_window) -> Decimal:
    return Decimal(0)


def source_of(row) -> tuple[str, str]:
    """``(source, id)`` of a delivery row: a scheduled post or a publish task."""
    from app.models.scheduled_post import ScheduledPost

    return (SCHEDULED_POST if isinstance(row, ScheduledPost) else PUBLISH_TASK), str(row.id)


def accepted_parts(row) -> int:
    """How many parts of a delivery row the network took."""
    return max(int(getattr(row, "published_part_count", 0) or 0), len(getattr(row, "platform_post_ids", None) or ()))


def may_auto_act(db: Session, user_id) -> bool:
    """Whether automatic replies still run for this account."""
    return db.get(User, user_id) is not None


def reserve_auto_reply(db: Session, user_id, run_id, platform: str) -> bool:
    return True


def settle(db: Session, source: str, source_id, accepted_parts: int) -> None:
    return None


def failed(db: Session, source: str, source_id, accepted_parts: Optional[int] = 0) -> None:
    return None
