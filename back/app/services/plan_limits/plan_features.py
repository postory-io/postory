"""How much of each counted feature one account holds: the same for all, and nothing an account keeps is capped (the
server's owner runs it on their own machine). A cap is still a number, as every surface reads one."""

from __future__ import annotations

from typing import Optional

from app.models.user import User

from .errors import LimitExceeded

#: What "no cap" reads as where a surface shows how many there may be: far past what anyone keeps.
NO_CAP = 1_000_000
_CAPS = {"feeds": NO_CAP, "webhooks": NO_CAP, "elements": NO_CAP, "analytics_days": 365, "video_resolution": 1080}
#: What an account keeps: never refused for how many it has.
_KEPT = ("feeds", "webhooks", "elements")


def cap(user: Optional[User], metric: str) -> int:
    return _CAPS[metric]


def require(user: User, flag: str) -> None:
    return None


def require_up_to(user: User, metric: str, wanted: int, *, used: Optional[int] = None) -> None:
    """``wanted`` of ``metric`` fits what this server runs for one account."""
    if metric in _KEPT:
        return
    limit = cap(user, metric)
    if wanted > limit:
        raise LimitExceeded(
            code="plan_limit", metric=metric, current=wanted if used is None else used, limit=limit, plan="free",
            upgrade_message=f"The most there can be is {limit}.",
        )


def require_video_resolution(user: User, resolution: Optional[str]) -> None:
    return None
