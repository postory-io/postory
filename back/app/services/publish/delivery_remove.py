"""Remove a dead delivery — a cancelled, failed or skipped ``ScheduledPost`` row —
for good: the calendar's remove (``DELETE /api/v1/scheduled-posts/{id}``) and the
public API's ``POST /api/v1/deliveries/{id}/remove`` run this
one writer. A permanent delete is the user's own act: the API may, MCP and the
Postory Agent may not; they cancel with ``cancel_scheduled``.

Moved verbatim from ``api/routes/scheduled_posts.delete_scheduled_post``; the
web's answers (404, 400, 409 ``thread_part_live``) are unchanged, and the 400
gains a ``code`` (``delivery_not_removable``) and the row's ``delivery_status`` beside its
``detail`` so the API branches on the code.
"""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.services import delivery_rearm
from app.services.coded_http_error import CodedHTTPException
from app.services.post_status import reconcile_post_scheduled_status
from app.services.publish.cancel import lock_for_cancel
from app.services.publish.locks import lock_post_delivery

#: The statuses a delivery may be removed in; any other is still queued, in
#: flight or delivered.
REMOVABLE_STATUSES = ("cancelled", "failed", "skipped")
#: The 400 code of a delivery in another status (its ``status`` names it).
NOT_REMOVABLE = "delivery_not_removable"


def _not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Scheduled post not found")


def remove_delivery(db: Session, user, scheduled_post_id) -> dict:
    """Delete one of ``user``'s cancelled, failed or skipped deliveries and
    reconcile its post. Commits. Answers ``post_id`` and the post's
    ``post_status`` after the reconcile (None when the post is gone)."""
    sp = (
        db.query(ScheduledPost)
        .filter(
            ScheduledPost.id == scheduled_post_id,
            ScheduledPost.user_id == user.id,
        )
        .first()
    )
    if not sp:
        raise _not_found()
    # The status the delete is gated on, re-read under the delivery lock a Retry
    # or move takes and the row lock the scheduler's claim takes: a failed row
    # read a moment ago may be pending again, and deleting it drops a schedule
    # the user never confirmed removing. The post row before both — the delete
    # reconciles the post below, and a publish of it holds that row while it
    # waits for the delivery lock (`lock_post_delivery`).
    if not lock_post_delivery(db, user.id, sp.post_id, sp.social_connection_id):
        raise _not_found()
    sp = lock_for_cancel(db, user, scheduled_post_id)
    if not sp:
        raise _not_found()

    if sp.status not in REMOVABLE_STATUSES:
        raise CodedHTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot delete a scheduled post with status '{sp.status}'. "
            "Only cancelled, failed, or skipped posts can be deleted.",
            code=NOT_REMOVABLE,
            fields={"delivery_status": sp.status},
        )
    # A failed thread row that already landed part 1 is the only record of those
    # live parts (platform_post_ids + the cursor). Dropping it leaves them on the
    # platform with nothing pointing at them, and a later publish re-posts part 1.
    delivery_rearm.require_removable(sp)

    post_id = sp.post_id
    dropped_at = sp.scheduled_at
    db.delete(sp)
    db.flush()

    # Reconcile the parent post: if removing this row leaves a "scheduled" post
    # with no rows that still justify the scheduled state, move it back to Drafts
    # (or Archived if something already published) instead of leaving it
    # stranded in Scheduled with no badge.
    reconcile_post_scheduled_status(db, post_id)

    # If the post dropped back to Drafts, anchor it at the removed schedule's
    # time — its event_date may be weeks old (set at creation), which would
    # make the draft card reappear on a long-past date and look like it
    # vanished from the timeline.
    post = db.query(Post).filter(Post.id == post_id).first()
    if post is not None and post.status == "draft":
        post.event_date = dropped_at

    db.commit()
    return {"post_id": post_id, "post_status": post.status if post is not None else None}


__all__ = ["NOT_REMOVABLE", "REMOVABLE_STATUSES", "remove_delivery"]
