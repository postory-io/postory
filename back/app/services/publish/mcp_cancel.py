"""Unqueue direct and scheduled MCP deliveries after a permission change."""
import logging
from datetime import datetime, timezone
from typing import NamedTuple

from sqlalchemy import or_

from app.models.publish_task import PublishTask
from app.services import cloud_copies, publish_failure_codes as failure_codes
from app.services.posts.provenance import COPY_SOURCE
from app.services.publish.cancel import cancel_grant_schedules, grant_queued_schedules

logger = logging.getLogger(__name__)


REASONS = {
    "user": "AI app disconnected before this delivery went out.",
    "client_revoke": "AI app disconnected before this delivery went out.",
    "reconsent": "AI app reconnected. This delivery needs new approval before it can go out.",
    "refresh_reuse": "AI app access revoked after a refresh token was reused.",
    "scope_removed": "AI app publishing permission removed before this delivery went out.",
}
#: The same reasons when a ``pst_`` key held the grant
#: (``mcp_authorization.grant_client_kind``): no AI app, so the row names it.
REASONS_BY_KIND = {
    "api_key": {
        "user": "API key revoked before this delivery went out.",
        "client_revoke": "API key revoked before this delivery went out.",
        "reconsent": "API key replaced. This delivery needs new approval before it can go out.",
        "refresh_reuse": "API key access revoked after a refresh token was reused.",
        "scope_removed": "API key publishing permission removed before this delivery went out.",
    },
}


def cancel_reason(db, grant_id, reason: str) -> str:
    """The cancelled row's sentence for ``reason``, named by who held the grant."""
    from app.services.publish.mcp_authorization import grant_client_kind

    reasons = REASONS_BY_KIND.get(grant_client_kind(db, grant_id), REASONS)
    return reasons.get(reason, reasons["user"])


class GrantCancellation(NamedTuple):
    """What one grant's cancellation took out of the queue."""

    #: Direct publish tasks plus scheduled rows cancelled.
    count: int
    #: The cancelled ``scheduled_posts`` ids, for ``notify_cancelled``.
    scheduled_ids: list


def _queued_tasks(user_id, grant_ids) -> tuple:
    """The direct publish tasks a grant's cancellation fails: still ``pending``."""
    return (
        PublishTask.user_id == user_id,
        PublishTask.mcp_grant_id.in_(grant_ids),
        PublishTask.status == "pending",
    )


def queued_counts(db, user_id, grant_ids) -> dict:
    """Per grant id, how many deliveries ``cancel_grant_deliveries`` would take
    out now: the same filters, counted. Settings names the number before a
    publish-scope drop or a disconnect cancels them. Every id is in the answer
    (0 when nothing is queued)."""
    from sqlalchemy import func

    from app.models.scheduled_post import ScheduledPost

    ids = list(grant_ids)
    counts = dict.fromkeys(ids, 0)
    if not ids:
        return counts
    for model, where in (
        (PublishTask, _queued_tasks(user_id, ids)),
        (ScheduledPost, grant_queued_schedules(user_id, ids)),
    ):
        rows = (
            db.query(model.mcp_grant_id, func.count())
            .filter(*where)
            .group_by(model.mcp_grant_id)
            .all()
        )
        for grant_id, n in rows:
            counts[grant_id] = counts.get(grant_id, 0) + n
    for grant_id, n in cloud_copies.queued_counts(db, user_id, ids).items():
        counts[grant_id] = counts.get(grant_id, 0) + n
    return counts


def cancel_grant_deliveries(
    db, user, grant_id, *, reason="user", commit=True,
) -> GrantCancellation:
    """Cancel what the grant queued — and stop the repeats it set, remove
    its Auto-plugs and turn off the auto-publish feeds it
    armed, so a disconnected app publishes nothing more. The caller notifies after its commit.

    The notice cannot be sent from here: ``notifications.upsert`` commits, and
    most callers run this inside the revoke transaction (``commit=False``).
    So the scheduled row ids come back and the caller passes them to
    ``notify_cancelled`` once the cancellation is durable.
    """
    from app.services.feeds.sources import stop_grant_feeds
    from app.services.plugs.runs import remove_grant_plugs
    from app.services.posts.repeat import stop_grant_series

    # Before the rows: a spawn racing this sees the series stopped, and a copy
    # it made is cancelled below with the grant's other rows; so does a feed
    # draft's schedule (`feeds/drafts._grant_schedule`).
    stop_grant_series(db, user.id, grant_id)
    remove_grant_plugs(db, user.id, grant_id)
    stop_grant_feeds(db, user.id, grant_id)
    # Conditional UPDATE never overwrites a job concurrently claimed by a worker.
    # Claimed workers recheck grant permission before each remaining part.
    tasks = db.query(PublishTask).filter(
        *_queued_tasks(user.id, [grant_id]),
    ).update({
        PublishTask.status: "failed",
        PublishTask.failure_code: failure_codes.AI_APP_REVOKED,
        PublishTask.last_error: cancel_reason(db, grant_id, reason),
        PublishTask.completed_at: datetime.now(timezone.utc),
    }, synchronize_session=False)
    scheduled_ids = cancel_grant_schedules(db, user, grant_id, reason=reason, commit=False)
    scheduled_ids += cloud_copies.cancel_deliveries(db, user, grant_id, reason=reason)
    if commit:
        db.commit()
    else:
        db.flush()
    return GrantCancellation(tasks + len(scheduled_ids), scheduled_ids)


def notify_cancelled(db, grant_id, scheduled_ids) -> int:
    """Tell the user about each queued AI-app post a grant change cancelled.

    Every reason gets the notice: the disconnect may come from inside the AI
    app (RFC 7009 ``/revoke``, a refresh-token replay, a reconnect), where the
    user sees nothing of Postory; Postory's own Disconnect dialog names the
    count first (``mcp_grants._row`` ``queued_schedules``). Same type and ``dedup_key`` (the
    scheduled row id) as the scheduled worker's skip notice, so one row never
    notifies twice. Call after the cancellation commits; also callable alone
    for one grant's already-cancelled rows. Never raises. Returns how many
    rows it notified about.
    """
    if not scheduled_ids:
        return 0
    from app.models.scheduled_post import ScheduledPost
    from app.models.social_connection import SocialConnection
    from app.services.publish import notify

    try:
        rows = (
            db.query(ScheduledPost.id, ScheduledPost.user_id, ScheduledPost.post_id,
                     SocialConnection.platform_username, ScheduledPost.social_connection_id)
            .outerjoin(SocialConnection,
                       SocialConnection.id == ScheduledPost.social_connection_id)
            .filter(or_(ScheduledPost.mcp_grant_id == grant_id, ScheduledPost.created_via == COPY_SOURCE),
                    ScheduledPost.id.in_(list(scheduled_ids)))
            .all()
        )
    except Exception:  # noqa: BLE001 — a notice never fails a revoke
        db.rollback()
        logger.error("Could not read cancelled AI-app schedules (grant=%s)",
                     grant_id, exc_info=True)
        return 0
    for row_id, user_id, post_id, handle, connection_id in rows:
        notify.notify_mcp_schedule_skipped(
            db, user_id=user_id, post_id=post_id, dedup_key=row_id,
            grant_id=grant_id, handle=handle, connection_id=connection_id,
        )
    return len(rows)
