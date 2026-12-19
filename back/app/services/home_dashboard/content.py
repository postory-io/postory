"""What the attention strip counts on the scheduling side: failed posts and
overdue reminders.

Projected columns, never entities: touching ``ScheduledPost.post`` would pull
whole ``Post`` rows (and their media and segments) only to count them.
"""

import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.models.user import User
from app.services.delivery_supersede import live_failure_clause

# A publish failure older than this is stale news, not something to badge on
# every visit. Overdue reminders are intentionally not time-bounded.
PUBLISH_FAILURE_WINDOW_DAYS = 7


def scheduled_attention_counts(
    db: Session, user: User, scope_id: Optional[uuid.UUID] = None
) -> tuple[int, int]:
    """Recent scheduled failures and every unresolved overdue reminder.

    The failure number counts POSTS, not delivery rows: the bulletin it feeds
    says "Review N failed posts" and sends the user to a list of posts, so one
    post that failed on three accounts has to read as one thing to fix.

    Scheduled deliveries only. A failed *direct* publish leaves the post
    wherever it was (draft, or a Studio-only post with no posts-page home), so
    it cannot appear on the Scheduled tab this bulletin opens; it has its own
    always-visible "N failed publishes" button and retry dialog instead.

    Overdue reminders are deliberately not time-bounded: a task that became
    overdue last month remains actionable until it is
    rescheduled, published, or cancelled.
    """
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=PUBLISH_FAILURE_WINDOW_DAYS)
    # Replies are excluded: the Scheduled tab this count opens hides them. A
    # failed answer is surfaced per account as ``failed_replies`` instead.
    failed_q = (
        db.query(func.count(func.distinct(ScheduledPost.post_id)))
        .join(Post, Post.id == ScheduledPost.post_id)
        .filter(
            ScheduledPost.user_id == user.id,
            # A failure a later delivery to its account replaced is no work.
            live_failure_clause(),
            ScheduledPost.scheduled_at >= cutoff,
            Post.reply_to_platform_post_id.is_(None),
        )
    )
    overdue_q = db.query(ScheduledPost.id).filter(
        ScheduledPost.user_id == user.id,
        ScheduledPost.mode == "reminder",
        ScheduledPost.status.in_(("pending", "reminded")),
        ScheduledPost.scheduled_at < now,
    )
    if scope_id is not None:
        failed_q = failed_q.filter(ScheduledPost.social_connection_id == scope_id)
        overdue_q = overdue_q.filter(ScheduledPost.social_connection_id == scope_id)
    return int(failed_q.scalar() or 0), overdue_q.count()
