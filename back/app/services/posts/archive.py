"""Move a post to the archive and back — the one path the web and the MCP tools share.

Moved out of ``api/routes/posts.py`` ``update_post_status`` so the
web's "Move to Archive" and the MCP ``archive_draft`` tool archive through the
same code. Which posts a caller may archive is the CALLER's rule (the web takes
any post; the MCP tool takes drafts only); what archiving DOES is this.
:func:`return_to_draft` is the same route's draft branch (the web's Restore and
Back to Draft; MCP ``restore_draft``), moved here unchanged.
"""

from datetime import datetime, timezone

from sqlalchemy import func

from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.models.user import User

from .guards import refuse_if_mid_publish, refuse_unless_status

# Schedule rows an archive cancels: still queued, still awaiting the user, or
# failed and waiting to be re-armed. Mirrors post_status.ACTIVE_STATUSES minus
# 'publishing', which is refused instead (see archive_post).
ARCHIVE_CANCELS_STATUSES = ("pending", "reminded", "failed")


def archive_post(db: Session, user: User, post: Post, *, expect_status=None) -> Post:
    """Archive ``post`` (already loaded and owned by ``user``). Commits.

    Archiving takes a post out of the queue. The Scheduled tab lists only posts
    in 'scheduled', so a live row left under an archived post is invisible there
    yet still counted by the tab badge — and a pending one would still be
    claimed and published by the scheduler. Cancel every row that could still
    fire or still needs attention; settled rows (published/cancelled/skipped)
    are history and stay. A row mid-publish can't be stopped safely, so the
    archive is refused (409) until it resolves. ``expect_status`` (the
    calendar's draft card): 409 ``post_status_changed`` unless the post, read
    under its lock, still has that status.
    """
    from .crud import get_post

    post, _connection = get_post(db, user, post.id, for_update=True)
    refuse_unless_status(post, expect_status)
    refuse_if_mid_publish(db, [post.id], user.id)
    cancels = db.query(ScheduledPost).filter(
        ScheduledPost.post_id == post.id,
        ScheduledPost.user_id == user.id,
        ScheduledPost.status.in_(ARCHIVE_CANCELS_STATUSES),
    )
    # The archived post sits on the day the user last placed it: a delivery
    # moved in the calendar changes its row, not the post's event_date.
    cancelled_at = cancels.with_entities(func.min(ScheduledPost.scheduled_at)).scalar()
    if cancelled_at is not None:
        post.event_date = cancelled_at
    (
        cancels
        .update(
            {
                ScheduledPost.status: "cancelled",
                ScheduledPost.next_retry_at: None,
                ScheduledPost.cancel_requested_at: None,
            },
            synchronize_session=False,
        )
    )
    post.status = "archived"
    post.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(post)
    return post


def restored_event_date(event_date, dropped_at):
    """The day a post made a draft again sits on (every surface's
    restore — web, MCP, API v1, the Postory Agent).

    Rows dropped: the earliest dropped schedule time — the card stays where the
    user last saw it. Nothing dropped: the post's own day when it is today or
    later (a planned future day is the user's); a past one becomes now, so a
    restored post never lands at a creation date weeks back.
    """
    if dropped_at is not None:
        return dropped_at
    now = datetime.now(timezone.utc)
    if event_date is not None:
        own = event_date if event_date.tzinfo else event_date.replace(tzinfo=timezone.utc)
        if own.date() >= now.date():
            return event_date
    return now


def return_to_draft(db: Session, user: User, post: Post) -> Post:
    """Make ``post`` (loaded and locked by ``user``'s ``get_post(for_update=True)``)
    a draft again. Commits.

    A row mid-publish can't be deleted safely (it would race the Celery
    publisher), and leaving it under a draft means the publisher's reconcile —
    which only runs on 'scheduled' posts — never fires and the post stays an
    editable draft after going live: refused (409) until it resolves.

    Invariant: draft posts have zero schedule rows. Without this, the
    cancel-then-move-to-draft flow leaves cancelled rows behind and the post
    renders twice on the calendar (draft item + cancelled cards). Same filter as
    unschedule_post: published rows and rows holding already-live thread parts
    are kept (deleting them loses history). Nothing is scheduled again.
    """
    from app.services.publish.cancel import rows_to_keep_clause

    refuse_if_mid_publish(db, [post.id], user.id)
    keep = rows_to_keep_clause()
    dropped = db.query(ScheduledPost).filter(
        ScheduledPost.post_id == post.id, ScheduledPost.user_id == user.id, ~keep,
    )
    dropped_at = dropped.with_entities(func.min(ScheduledPost.scheduled_at)).scalar()
    dropped.delete(synchronize_session=False)
    post.event_date = restored_event_date(post.event_date, dropped_at)
    post.status = "draft"
    post.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(post)
    return post
