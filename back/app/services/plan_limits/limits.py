"""Every feature is on; the one real cap is the size of a video."""

from __future__ import annotations

from typing import Optional

from app.models.user import User
from app.plans import get_plan

from .errors import LimitExceeded


def has_feature(user: User, flag: str) -> bool:
    return True


def video_size_limit(user: User) -> Optional[int]:
    return get_plan(None).max_video_bytes


def check_video_size(user: User, file_size: int) -> None:
    cap = video_size_limit(user)
    if file_size > cap:
        raise LimitExceeded(
            code="video_size_limit", metric="video_size", current=file_size, limit=cap, plan=get_plan(None).slug,
            upgrade_message=f"Videos must be under {cap // 1024 ** 3} GB.",
        )


def check_scheduled_posts_limit(*_args, **_kwargs) -> None:
    return None


def check_direct_publishes_limit(*_args, **_kwargs) -> None:
    return None
