"""Spread several posts over an account's free slots.

"Place these in my free slots" used to mean the next instants the pace allows, so
five posts landed ten minutes apart. :func:`spread` walks the same free slots the
queue takes (``queue.SlotQueue``: the user's saved slots, else the account's best
hours from ``posting_slots``' scorer, else 09/13/18 — each free only when the pace
lets a post in AT that instant) and keeps a slot only when it also passes the
spread rule:

* at most ``per_day`` posts of these accounts on one local day (the user's
  calendar timezone), counting the posts already there — dated drafts and queued
  deliveries;
* none within ``min_gap`` (2 hours) of another placed post, of an existing dated
  draft or of a queued delivery of these accounts.

The first account is the one whose slots are walked (a Studio post's main
account); the others' calendars count for the rule. Nothing is written: the
caller saves each post with its time (``Post.event_date`` for a placed draft, no
delivery and no credits) or schedules it.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Optional, Sequence

from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection

#: Posts of one account a placement puts on one local day (default).
DEFAULT_PER_DAY = 1
#: The most a caller may ask for per day.
MAX_PER_DAY = 3
#: No two posts closer than this.
MIN_GAP = timedelta(hours=2)
#: How far ahead a placement looks for free days.
HORIZON_DAYS = 30
#: Delivery statuses that hold a slot.
_HELD = ("pending", "reminded", "publishing")


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def busy_instants(db: Session, user_id, connection_ids: Sequence, start: datetime, end: datetime) -> list[datetime]:
    """The dated drafts and queued deliveries of these accounts in ``[start, end)``,
    each post once.

    A draft is for every account ``post_variants.draft_target_ids`` names — its
    primary and the extra ones a Studio or MCP draft marks in its settings — so
    a draft on X that also targets Bluesky holds the Bluesky slot too. A post
    queued to several of these accounts at one instant is one post there.
    """
    from app.services.post_variants import draft_target_ids

    ids = list(connection_ids)
    if not ids:
        return []
    wanted = {str(value) for value in ids}
    dated = (
        db.query(Post.event_date, Post.social_connection_id, Post.per_connection_settings)
        .filter(
            Post.user_id == user_id,
            Post.status == "draft",
            Post.event_date.isnot(None),
            # An undated draft (event_date is its creation time) holds no slot.
            Post.event_date != Post.created_at,
            Post.event_date >= start,
            Post.event_date < end,
        )
        .all()
    )
    drafts = [row.event_date for row in dated if wanted.intersection(draft_target_ids(row))]
    deliveries = (
        db.query(ScheduledPost.post_id, ScheduledPost.scheduled_at)
        .filter(
            ScheduledPost.user_id == user_id,
            ScheduledPost.social_connection_id.in_(ids),
            ScheduledPost.status.in_(_HELD),
            ScheduledPost.scheduled_at >= start,
            ScheduledPost.scheduled_at < end,
        )
        .distinct()
        .all()
    )
    instants = [*drafts, *(at for _post_id, at in deliveries)]
    return sorted(_utc(at) for at in instants if at is not None)


def spread(
    db: Session,
    connections: Sequence[SocialConnection],
    count: int,
    *,
    per_day: int = DEFAULT_PER_DAY,
    min_gap: timedelta = MIN_GAP,
    now: Optional[datetime] = None,
    horizon_days: int = HORIZON_DAYS,
    after: Optional[datetime] = None,
) -> list[datetime]:
    """Up to ``count`` times (UTC, soonest first) for ``count`` posts on these
    accounts (module docstring), none before ``after`` when given ("starting no
    earlier than Dec 14"; the horizon then counts from it). Fewer when the horizon
    runs out of free days."""
    from app.services.publish.queue import SlotQueue

    if count <= 0 or not connections:
        return []
    per_day = max(1, min(int(per_day or DEFAULT_PER_DAY), MAX_PER_DAY))
    now = _utc(now or datetime.now(timezone.utc))
    main = connections[0]
    after = _utc(after) if after is not None else None
    # Dating: a slots-off account's saved times still suggest dates; a caller that
    # queues a delivery refuses slots off first (``schedule_queue.slots_off_result``).
    queue = SlotQueue(db, main, after=after, now=now, horizon_days=horizon_days, dating=True)
    zone = queue.slots.zone
    base = max(now, after) if after is not None else now
    start = base - timedelta(days=1)
    end = base + timedelta(days=horizon_days + 1)
    busy = busy_instants(db, main.user_id, [c.id for c in connections], start, end)
    per_date = Counter(at.astimezone(zone).date() for at in busy)
    placed: list[datetime] = []
    while len(placed) < count:
        at = queue.take_next()
        if at is None:
            break
        day = at.astimezone(zone).date()
        if per_date[day] >= per_day:
            continue
        if any(abs(at - other) < min_gap for other in (*busy, *placed)):
            continue
        placed.append(at)
        per_date[day] += 1
    return placed


__all__ = ["DEFAULT_PER_DAY", "HORIZON_DAYS", "MAX_PER_DAY", "MIN_GAP", "busy_instants", "spread"]
