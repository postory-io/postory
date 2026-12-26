"""Reporting a delivery's terminal outcome — to analytics, and to the user.

Both publish paths and both failure handlers report through here, so the
``post_published`` contract is written once. Callers reach these through the
MODULE (``from . import outcomes`` → ``outcomes.capture_post_published(...)``)
rather than binding the function at import time: that keeps one patch target for
every path, which is what the publisher tests silence.
"""

from app.services.analytics import capture as analytics_capture

from .constants import get_logger

logger = get_logger()


def capture_post_published(
    *,
    user_id,
    post_id,
    platform: str,
    source: str,
    duration_ms: int,
    success: bool,
    error: str | None = None,
    retry_count: int = 0,
    is_auth_error: bool = False,
    permalink: str | None = None,
    scheduled_post_id=None,
    char_count: int | None = None,
    batch_id=None,
    target_count: int | None = None,
    delivery=None,
    failure_code: str | None = None,
    media_reason: str | None = None,
    media_count: int | None = None,
) -> None:
    """Single source of truth for the post_published event.

    Fired only on terminal outcomes (success, hard-fail, exhausted retries) —
    NOT on transient retries. `success` distinguishes the two terminal paths.

    ``delivery`` is the ScheduledPost / PublishTask row when the caller has it:
    ``via_mcp`` and ``mcp_grant_id`` then say whether an AI app queued it.
    ``source`` keeps its meaning (manual / scheduled) so existing insights hold.

    ``failure_code`` (``publish_failure_codes``) and ``media_reason``
    (``MEDIA_REASONS``) are the row's structured why — None on success — so a
    reader never decides by ``error`` text. ``media_count``: how
    many media the send carried (0 = text only; None = unknown).
    """
    from app.services.publish import added_comment
    from app.services.publish.mcp_authorization import is_mcp_delivery

    if success and added_comment.was_reported(delivery):
        return  # a comment added to it went out; the post was counted when it did
    analytics_capture(
        distinct_id=user_id,
        event="post_published",
        properties={
            "post_id": post_id,
            "scheduled_post_id": scheduled_post_id,
            "platform": platform,
            "source": source,
            "success": success,
            "error": (error[:200] if error else None),
            "is_auth_error": is_auth_error,
            "retry_count": retry_count,
            "duration_ms": duration_ms,
            "has_permalink": permalink is not None,
            "char_count": char_count,
            "batch_id": batch_id,
            "target_count": target_count,
            "via_mcp": is_mcp_delivery(delivery) if delivery is not None else None,
            "mcp_grant_id": getattr(delivery, "mcp_grant_id", None),
            "failure_code": None if success else failure_code,
            "media_reason": None if success else media_reason,
            "media_count": media_count,
            "added_comment": added_comment.was_reported(delivery),
        },
    )


def parts_media_count(parts) -> int | None:
    """How many media a delivery's parts carry: ``PlannedPart``s or stored
    ``resolved_parts`` items. None when a part leaves its media to the
    connector (``media_ids`` None) or there are no parts to read."""
    if not parts:
        return None
    total = 0
    for part in parts:
        ids = part.get("media_ids") if isinstance(part, dict) else part[1]
        if ids is None:
            return None
        total += len(ids)
    return total


def delivery_media_count(db, parts, post_id) -> int | None:
    """``media_count`` of a delivery: its parts (or stored snapshot), else the
    post's attached media (a failure before any part was resolved — connection
    gone, out of credits — or a part that leaves its media to the connector).
    Never raises."""
    try:
        count = parts_media_count(parts)
        if count is not None or post_id is None:
            return count
        from app.models.post_media import PostMedia

        with db.no_autoflush:  # a failing send's pending state is not ours to flush
            return db.query(PostMedia).filter(PostMedia.post_id == post_id, PostMedia.unplaced.is_(False)).count()
    except Exception:
        logger.debug("media_count unreadable for post %s", post_id, exc_info=True)
        return None


def commit_scheduled_outcome(db, sp, *, success: bool) -> None:
    """Commit a ``ScheduledPost``'s terminal status (``published`` / ``failed``)
    together with the user's ``post.published`` / ``post.failed`` webhook event:
    the event exists exactly when the status does, so a worker lost
    after the commit cannot lose it. A failed event write never fails the
    status (``webhooks.events.post_outcome``). A published row starts its
    Auto-plug run here too (``plugs.runs.start_for_delivery``)."""
    from app.services.publish import added_comment
    from app.services.webhooks import events as webhook_events

    if added_comment.is_open(sp):
        # The post went out and was reported before: only its added comment ends here.
        added_comment.settle(db, sp, failure_code=sp.failure_code, error=sp.last_error)
        db.commit()
        return
    webhook_events.post_outcome_for_scheduled(db, sp, success=success)
    if not success:
        from app.services import x_post_quota

        x_post_quota.failed(db, *x_post_quota.source_of(sp), x_post_quota.accepted_parts(sp))
    if success:
        # Its Auto-plug watch starts in the same commit (never fails it).
        from app.services.plugs.runs import start_for_delivery

        start_for_delivery(db, sp)
    db.commit()


def capture_mcp_delivery_skipped(sp, denial: str) -> None:
    """``mcp_delivery_skipped`` — an AI-queued delivery whose time came while its
    grant could no longer publish (revoked, paused, scope dropped, cost changed).
    Not a ``post_published``: nothing was attempted. ``denial`` is
    ``mcp_delivery_denial``'s code; never the row's text."""
    from app.services.publish.mcp_authorization import DENIAL_COST_CHANGED

    cost_changed = denial == DENIAL_COST_CHANGED
    analytics_capture(
        distinct_id=sp.user_id,
        event="mcp_delivery_skipped",
        properties={
            "scheduled_post_id": sp.id,
            "post_id": sp.post_id,
            "mcp_grant_id": getattr(sp, "mcp_grant_id", None),
            "reason": "cost_changed" if cost_changed else "grant_cannot_publish",
        },
    )


def notify_scheduled_failure(
    db,
    sp,
    conn,
    *,
    error: str,
    duration_ms: int,
    is_auth_error: bool = False,
    cta_override: str | None = None,
    cta_label: str | None = None,
    media_reason: str | None = None,
) -> None:
    """Report a terminal scheduled-delivery failure to product analytics and to the user.

    Used by every terminal path, including the ones that return before the
    platform is even called (connection gone, out of credits, unsupported
    platform). Those three used to set ``status='failed'`` and return silently:
    no bell row, no Telegram, no email and no ``post_published(success=False)``
    event, so a post that never went out for want of 3 credits was invisible to
    anyone not looking at the app — while a comment in the code claimed the user
    got "the standard publish-failure notification".
    """
    capture_post_published(
        user_id=sp.user_id,
        post_id=sp.post_id,
        platform=conn.platform if conn is not None else "unknown",
        source="scheduled",
        duration_ms=duration_ms,
        success=False,
        error=error,
        is_auth_error=is_auth_error,
        retry_count=sp.retry_count,
        scheduled_post_id=sp.id,
        char_count=len(sp.post.content) if sp.post and sp.post.content else None,
        delivery=sp,
        # Every caller writes the row's code before reporting.
        failure_code=sp.failure_code,
        media_reason=media_reason,
        media_count=delivery_media_count(db, sp.resolved_parts, sp.post_id),
    )
    # A scheduled post fails while nobody is looking at the app, so without this
    # the failure is invisible until the user notices it never went live.
    from app.services.publish_failure_alert import notify_publish_failure

    notify_publish_failure(
        db,
        user_id=sp.user_id,
        post_id=sp.post_id,
        connection=conn,
        platform=conn.platform if conn is not None else None,
        # The alert words the row's code; ``error`` (raw) goes to product analytics only.
        failure_code=sp.failure_code,
        dedup_key=f"scheduled_post:{sp.id}",
        is_auth_error=is_auth_error,
        cta_override=cta_override,
        cta_label=cta_label,
        media_reason=media_reason,
        # A thread that failed after some parts went live says how many did.
        published_part_count=int(sp.published_part_count or 0),
        part_count=len(list(sp.resolved_parts or [])),
        delivery=sp,
    )
