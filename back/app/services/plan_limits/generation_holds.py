"""What a user's open AI generations may still take, held out of every spender.

An AI image or video is charged only once it is stored, at most the price it
showed; until then that price is *held*: every spend gate subtracts
:func:`generation_holds` from the balance it reads (``publish_credits_available``,
``check_credit_limit``, ``spendable_credit_balance``, the X data runs' hold), so
credits an image or a video reserved are never spent twice — by a post, a turn, a
slot, a second generation of either kind.

* The AI of the user's own copies of Postory: ``cloud_copies.held_credits``.
* Images: ``images.jobs.held_credits`` (open and not past ``images.jobs.STALE_AFTER``).
* Videos: :func:`video_held_credits` — the shown price of every open row
  (``queued`` / ``running`` / ``finalizing``) whose last step is younger than
  :data:`VIDEO_STALE_AFTER`. Each step has its own clock, all inside it: a queued
  row from its request, a running one from the worker's claim (``started_at``) and
  then its submit (the poll's model-based bound is 5–20 min, a slow model's own up to 55), a finalizing one from its
  claim (taken over after 5 min). A row
  past it is a dead worker's: it holds nothing, and the video pipeline closes it
  and never charges it.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.video_generation import VIDEO_OPEN_STATUSES, VideoGeneration

#: An open video whose last step (request, worker claim, submit, finalize claim) is this old is
#: stale: no live worker can still be on it.
#: Past the longest wait for a clip (HappyWan's 55 minutes, ``pipeline.POLL_DEADLINE``).
VIDEO_STALE_AFTER = timedelta(minutes=75)


def video_last_step():
    """The time of an open video row's last step (its stale clock): a row queued near the line and then
    claimed (``started_at``) is live while its submit runs, never stale (its hold kept, its offer not
    started again)."""
    return func.coalesce(
        VideoGeneration.finalize_claimed_at,
        VideoGeneration.submitted_at,
        VideoGeneration.started_at,
        VideoGeneration.created_at,
    )


def video_held_credits(
    db: Session, user_id, *, since: Optional[datetime] = None, until: Optional[datetime] = None
) -> Decimal:
    """The shown prices of the user's live open video generations."""
    cutoff = datetime.now(timezone.utc) - VIDEO_STALE_AFTER
    total = (
        db.query(func.coalesce(func.sum(VideoGeneration.price_credits), 0))
        .filter(
            VideoGeneration.user_id == user_id,
            VideoGeneration.status.in_(VIDEO_OPEN_STATUSES),
            video_last_step() > cutoff,
            *([VideoGeneration.created_at >= since, VideoGeneration.created_at < until] if since else []),
        )
        .scalar()
    )
    return Decimal(total or 0)


def generation_holds(
    db: Session, user_id, *, since: Optional[datetime] = None, until: Optional[datetime] = None
) -> Decimal:
    """What the user's open AI images, videos and X deliveries may still take (their shown
    prices); ``since`` / ``until``: only those asked for then."""
    from app.services.cloud_copies import held_credits as copy_holds
    from app.services.images.jobs import held_credits
    from app.services.x_post_quota import held_credits as x_post_holds

    window = {"since": since, "until": until}
    return (held_credits(db, user_id, **window) + video_held_credits(db, user_id, **window)
            + x_post_holds(db, user_id, **window) + copy_holds(db, user_id, **window))
