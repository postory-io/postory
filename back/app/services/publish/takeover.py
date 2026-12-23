"""Publish now on a post already queued for that account: the queued delivery gives way.


:func:`take_over_schedule` runs inside the transaction that inserts (or re-arms) the
``publish_tasks`` row, under the post's row lock and the delivery lock its writer holds
(``publish/locks.py``), so both land in one commit: a refusal or a failed insert rolls the schedule
back into place, and the pair never has two live deliveries nor, for a moment, none.
"""

from __future__ import annotations

from sqlalchemy.orm import Session, lazyload

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.models.user import User
from app.services import publish_failure_codes as failure_codes
from app.services.publish.claims import DeliveryClaim

#: Queued and not sending: what Publish now replaces, a reminder too (it only nudges the user to
#: publish, which is what this is).
REPLACEABLE_STATUSES = ("pending", "reminded")


def holds_live_parts(row: ScheduledPost) -> bool:
    """A queued row that must be resumed, never replaced: parts of its thread are live, or the network
    already holds its upload. A fresh delivery would post them again."""
    from app.services.publish.async_delivery import transfer_committed

    return (row.published_part_count or 0) > 0 or transfer_committed(row)


def take_over_schedule(db: Session, user: User, post_id, connection_id) -> None:
    """Take this account's queued deliveries of the post out of the queue. No commit.

    Raises ``AlreadyPublishing`` when one is being sent now, or must be resumed itself
    (:func:`holds_live_parts`). The rows are read ``FOR UPDATE``, the lock the scheduler's claim takes
    (``cancel.lock_for_cancel``): a claim that won is seen here as ``publishing``.

    The row is deleted and the post's status follows its other rows, as in ``unschedule_post``. On a
    repeating post it stays, ``cancelled`` with the ``published_now`` code: the series takes its time and
    accounts from its rows (``posts/repeat._series_accounts``), and publishing one occurrence early ends
    no series.
    """
    from app.services.post_status import reconcile_post_scheduled_status
    from app.services.publish.direct import AlreadyPublishing

    rows = (
        db.query(ScheduledPost)
        .options(lazyload(ScheduledPost.social_connection), lazyload(ScheduledPost.post))
        .populate_existing()
        .filter(
            ScheduledPost.post_id == post_id,
            ScheduledPost.user_id == user.id,
            ScheduledPost.social_connection_id == connection_id,
            ScheduledPost.status.in_((*REPLACEABLE_STATUSES, "publishing")),
        )
        .order_by(ScheduledPost.scheduled_at.asc(), ScheduledPost.id.asc())
        .with_for_update(of=ScheduledPost)
        .all()
    )
    for row in rows:
        if row.status == "publishing" or holds_live_parts(row):
            raise AlreadyPublishing(row.id, claim=DeliveryClaim(
                kind="schedule", id=row.id, status=row.status, mode=row.mode))
    if not rows:
        return
    post = db.query(Post).filter(Post.id == post_id).one()
    if post.repeat_interval is not None:
        for row in rows:
            row.status = "cancelled"
            row.failure_code = failure_codes.PUBLISHED_NOW
            row.next_retry_at = None
        db.flush()
        return
    slot = rows[0].scheduled_at
    for row in rows:
        db.delete(row)
    db.flush()
    if reconcile_post_scheduled_status(db, post_id, commit=False) and post.status == "draft":
        # Where the user last saw it, should the publish fail (``unschedule_post``).
        post.event_date = slot
        db.flush()


__all__ = ["REPLACEABLE_STATUSES", "holds_live_parts", "take_over_schedule"]
