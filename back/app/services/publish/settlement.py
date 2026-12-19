"""Post/archive settlement shared by workers and connection lifecycle services."""

from datetime import datetime, timezone

from app.models.post import Post
from app.services.analytics import capture as analytics_capture
from app.services.networks.registry import PROVIDERS
from app.services.post_status import has_active_delivery


def archive_post_if_settled(db, post_id, user_id) -> bool:
    """Archive a post that has just gone out — unless a schedule row still needs
    attention (pending / publishing / failed / reminded).

    A mixed delivery plan schedules its future rows before dispatching the
    immediate publish, and "Post now, keep deliveries" does the same from a
    card. The post must stay in Scheduled while any of those rows is live: the
    Scheduled tab lists only ``posts.status = 'scheduled'``, so an archived post
    with a live row is invisible there yet still fires and still counts on the
    badge. The scheduled publisher reconciles and archives it after the final
    delivery. Returns True when the post is (now) archived.
    """
    if has_active_delivery(db, post_id, user_id):
        return False
    post = db.query(Post).filter(Post.id == post_id, Post.user_id == user_id).first()
    if post is None:
        return False
    if post.status != "archived":
        post.status = "archived"
        db.commit()
    return True


def is_waiting_for_retry(sp, now: datetime | None = None) -> bool:
    """True when a 'publishing' row is between transient retries.

    The status alone can't tell "an API call is in flight" from "waiting out a
    retry backoff". ``next_retry_at`` in the future means nothing is being
    sent, so a cancel can take effect immediately instead of being recorded as a
    best-effort request that the retry then publishes anyway.
    """
    if getattr(sp, "status", None) != "publishing":
        return False
    retry_at = getattr(sp, "next_retry_at", None)
    if retry_at is None:
        return False
    if retry_at.tzinfo is None:
        retry_at = retry_at.replace(tzinfo=timezone.utc)
    return retry_at > (now or datetime.now(timezone.utc))


def finalize_publish_batch(db, batch_id, post_id, user_id) -> None:
    """Archive a completed direct batch unless later deliveries remain queued."""
    from app.models.publish_task import PublishTask

    rows = [
        (row.status, row.platform)
        for row in db.query(PublishTask.status, PublishTask.platform)
        .filter(PublishTask.batch_id == batch_id, PublishTask.user_id == user_id)
        .all()
    ]
    statuses = [status for status, _platform in rows]
    if not statuses or any(value not in ("success", "failed") for value in statuses):
        return
    if "success" not in statuses:
        return
    successful_platforms = sorted(
        {
            platform
            for status, platform in rows
            if status == "success"
            and platform in PROVIDERS
        }
    )
    if len(successful_platforms) >= 2:
        analytics_capture(
            distinct_id=user_id,
            event="multi_publish_completed",
            properties={
                "$insert_id": f"multi-publish:{batch_id}",
                "batch_id": batch_id,
                "post_id": post_id,
                "platforms": successful_platforms,
                "success_count": len(successful_platforms),
                "failure_count": statuses.count("failed"),
                "target_count": len(statuses),
            },
        )
    archive_post_if_settled(db, post_id, user_id)


