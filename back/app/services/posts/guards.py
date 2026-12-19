"""The one guard that stands between an edit and a delivery in flight.

Moved out of ``app/api/routes/posts.py`` and **extended**: it now also
refuses while a ``PublishTask`` for the post is ``pending`` or ``publishing``.

Why the extension is a bug fix, not a new rule. ``PublishTask.post_id`` is
deliberately not a foreign key (direct publish accepts session-only posts that
were never persisted), so nothing in the database stopped a draft from being
edited or deleted out from under a dispatched direct publish. The publisher then
either posted text the user had already replaced, or hit a media id that no
longer resolved. ``ScheduledPost`` was the only table checked, and it covers
only the scheduler's own path.

``pending`` counts as well as ``publishing``: a direct publish is dispatched to
Celery the instant the row is written, so the window in which the row is only
``pending`` is exactly the window in which the worker is about to read the draft.
A scheduled row that is merely ``pending`` is NOT refused — that is a normal
future delivery and editing it is the point of the Scheduled tab.
"""

from fastapi import status
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost

#: PublishTask statuses that mean a worker holds this post. 'failed' releases it.
IN_FLIGHT_PUBLISH_TASK_STATUSES = ("pending", "publishing")


def refuse_unless_status(post: Post, expected) -> None:
    """409 ``post_status_changed`` when the caller's ``expect_status`` no longer holds.

    The calendar acts on what it read: a draft card dragged or archived in a tab
    that has not seen the post scheduled elsewhere must not change the scheduled
    post. Call with ``post`` read under its lock (``get_post(for_update=True)``);
    ``expected`` None checks nothing.
    """
    from app.services.coded_http_error import POST_STATUS_CHANGED, CodedHTTPException

    if expected is None:
        return
    want = getattr(expected, "value", expected)
    if post.status != want:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT,
            "This post changed in the meantime. Reload to see it.",
            code=POST_STATUS_CHANGED,
            fields={"status": post.status},
        )


def refuse_unless_event_date(post: Post, expected) -> None:
    """409 ``post_changed`` when the caller's ``expect_event_date`` no
    longer holds: a draft's calendar Undo or move must not overwrite a date
    another tab set since. Compared to the millisecond (what a browser's Date
    carries); call under the post lock like ``refuse_unless_status``."""
    from app.services.coded_http_error import POST_CHANGED, CodedHTTPException

    if expected is None:
        return
    if post.event_date is None or _to_ms(post.event_date) != _to_ms(expected):
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT,
            "This post changed in the meantime. Reload to see it.",
            code=POST_CHANGED,
            fields={"status": post.status},
        )


def edit_version(post: Post) -> str:
    """A fingerprint of what a composer save writes: the text of every part and
    version, the first comments and the per-account settings.

    A save carries the one it was edited from (``expect_edit_version``) and is
    refused when the post no longer has it: two tabs on one post, the stale
    one's save must not silently overwrite the newer copy.
    Not ``updated_at``: a schedule, a status move, a media upload or a label
    bump it too, and each would refuse the same tab's next save. Media, the
    timeline date and the status are not in it for the same reason.
    """
    import hashlib
    import json

    segments = sorted(getattr(post, "segments", None) or [], key=lambda s: s.position)
    connection_id = getattr(post, "social_connection_id", None)
    payload = {
        "content": post.content,
        "segments": [[s.content, getattr(s, "delay_seconds", None)] for s in segments],
        "settings": getattr(post, "per_connection_settings", None) or {},
        "first_comment": getattr(post, "first_comment", None),
        "first_comment_delay_seconds": getattr(post, "first_comment_delay_seconds", None),
        "social_connection_id": str(connection_id) if connection_id else None,
        "topic_tag": getattr(post, "topic_tag", None),
        "community_id": getattr(post, "community_id", None),
        "share_with_followers": getattr(post, "share_with_followers", None),
        "is_ghost": getattr(post, "is_ghost", None),
    }
    raw = json.dumps(payload, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def refuse_unless_edit_version(post: Post, expected: str | None) -> None:
    """409 ``post_changed`` when the caller's ``expect_edit_version`` no longer
    holds: another tab, an AI app or the API saved this post since the caller
    read it. Call under the post lock like ``refuse_unless_status``; ``expected``
    None checks nothing (MCP, the public API and old clients send none)."""
    from app.services.coded_http_error import POST_CHANGED, CodedHTTPException

    if expected is None:
        return
    if edit_version(post) != expected:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT,
            "This post changed in the meantime. Reload to see it.",
            code=POST_CHANGED,
            fields={"status": post.status},
        )


def _to_ms(value) -> int:
    from datetime import timezone

    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return int(value.replace(microsecond=0).timestamp()) * 1000 + value.microsecond // 1000


def refuse_if_mid_publish(db: Session, post_ids: list, user_id) -> None:
    """409 while any of these posts has a delivery in flight.

    One message for every operation that has to wait a delivery out: save,
    archive, Back to Draft, media changes and permanent delete. A 'publishing'
    row is mid-flight in the Celery publisher and cannot be stopped or deleted
    safely; a 'pending' direct publish is about to read the draft.
    """
    if not post_ids:
        return
    mid_publish = (
        db.query(ScheduledPost.id)
        .filter(
            ScheduledPost.post_id.in_(post_ids),
            ScheduledPost.user_id == user_id,
            ScheduledPost.status == "publishing",
        )
        .first()
    )
    if mid_publish is None:
        mid_publish = (
            db.query(PublishTask.id)
            .filter(
                PublishTask.post_id.in_(post_ids),
                PublishTask.user_id == user_id,
                PublishTask.status.in_(IN_FLIGHT_PUBLISH_TASK_STATUSES),
            )
            .first()
        )
    if mid_publish is not None:
        from app.services.coded_http_error import DELIVERY_PUBLISHING, CodedHTTPException

        raise CodedHTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A delivery is publishing right now. Wait for it to finish, "
            "then try again.",
            code=DELIVERY_PUBLISHING,
        )
