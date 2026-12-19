"""Posts waiting on a channel paused by a plan: no plan pauses one here."""

from datetime import datetime

from sqlalchemy.orm import Session


def fail_posts_held_too_long(db: Session, now: datetime) -> int:
    return 0
