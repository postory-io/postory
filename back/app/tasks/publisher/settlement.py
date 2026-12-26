"""What a landed delivery does to the rows behind it.

One question, three answers: is anything still live for this post
(``is_waiting_for_retry``, ``archive_post_if_settled``), what does a finished
direct batch archive (``_finalize_publish_batch``), and how does a direct
delivery's meter row record its outcome (``record_publish_task_outcome``).

The rule every caller here shares: a post is settled — archivable — only when no
schedule row still needs attention.
"""

from datetime import datetime, timezone

from app.services.media import refresh_media_retention_after_publish
from app.services.publish import added_comment
from app.services.publish.settlement import (  # noqa: F401 — compatibility exports
    archive_post_if_settled,
    finalize_publish_batch as _finalize_publish_batch,
    is_waiting_for_retry,
)

from .constants import get_logger
from .credits import charge_publish_credit

logger = get_logger()


def _notify_if_agent_publish(db, pt) -> None:
    """Tell the user when an AI app is what published this.

    Only for a row that carries an ``mcp_grant_id``: a composer publish is
    something the user just did and does not need telling about. Bound to the
    row id as the dedup key, so a Celery retry or a reaper finalisation that
    reaches here twice notifies once.

    Never raises — the post is already live, and ``notify_mcp_publish`` owns
    that contract.
    """
    if getattr(pt, "mcp_grant_id", None) is None:
        return
    from app.models.social_connection import SocialConnection
    from app.services.publish import notify

    handle = (
        db.query(SocialConnection.platform_username)
        .filter(SocialConnection.id == pt.social_connection_id)
        .scalar()
        if pt.social_connection_id
        else None
    )
    notify.notify_mcp_publish(
        db,
        user_id=pt.user_id,
        post_id=pt.post_id,
        dedup_key=pt.id,
        grant_id=pt.mcp_grant_id,
        handle=handle,
        permalink=pt.platform_post_url,
        connection_id=pt.social_connection_id,
        resolved_parts=pt.resolved_parts,
    )


def record_publish_task_outcome(
    db,
    publish_task_id,
    new_status: str,
    error: str | None = None,
    *,
    permalink: str | None = None,
    platform_post_id: str | None = None,
    failure_code: str | None = None,
    media_reason: str | None = None,
    partial: bool = False,
) -> None:
    """Update the PublishTask row. Self-contained (own try/rollback) so a
    metering write never masks the actual publish outcome.

    ``failure_code`` (``services/publish_failure_codes.py``) is written with a
    'failed' status and cleared by any other one, in the same commit;
    ``media_reason`` (why the platform refused the media) goes with it.
    A whole ``success`` drops an earlier try's ``last_error``; a ``partial`` one
    (a chain stopped with its prefix live, ``chain.stop_chain``) keeps the
    error and writes the code that say why the rest never went out — and its
    user is alerted by the stop as a partial failure, not told an AI app
    published.

    A no-op without a row id: a direct publish dispatched before the meter
    existed still runs, it just isn't metered.
    """
    if not publish_task_id:
        return
    from app.models.publish_task import PublishTask
    try:
        pt = (
            db.query(PublishTask)
            .filter(PublishTask.id == publish_task_id)
            .first()
        )
        if pt and added_comment.is_open(pt):
            # The post went out and was reported before: only its added comment ends here.
            stopped = new_status == "failed" or partial
            added_comment.settle(db, pt, failure_code=failure_code if stopped else None, error=error if stopped else None)
            db.commit()
        elif pt:
            pt.status = new_status
            pt.failure_code = failure_code if new_status == "failed" or partial else None
            pt.media_reason = media_reason if new_status == "failed" else None
            if error is not None:
                pt.last_error = error[:1000]
            if permalink is not None:
                pt.platform_post_url = permalink
            if platform_post_id is not None:
                pt.platform_post_id = platform_post_id
            if new_status in ("success", "failed"):
                pt.completed_at = datetime.now(timezone.utc)
                # A terminal row never keeps a part cursor (``chain.py``).
                pt.next_part_at = None
                pt.continuation_claimed_at = None
                pt.continuation_attempts = 0
            if new_status == "success":
                if not partial:
                    pt.last_error = None  # a retry that went out keeps no earlier try's error
                refresh_media_retention_after_publish(db, pt.post_id, pt.completed_at)
            if new_status in ("success", "failed"):
                from app.services.webhooks import events as webhook_events

                # The user's webhooks, in the status's own commit;
                # never raises, never rolls the status back.
                webhook_events.post_outcome_for_task(db, pt)
            if new_status == "failed":
                from app.services import x_post_quota

                x_post_quota.failed(db, *x_post_quota.source_of(pt), x_post_quota.accepted_parts(pt))
            if new_status == "success":
                # Its Auto-plug watch, in the same commit (never fails it).
                from app.services.plugs.runs import start_for_delivery

                start_for_delivery(db, pt)
            db.commit()
            if new_status == "success":
                charge_publish_credit(db, pt.user_id, publish_task_id=pt.id)
                if not (partial and pt.failure_code):
                    _notify_if_agent_publish(db, pt)
            if pt.batch_id and new_status in ("success", "failed"):
                _finalize_publish_batch(
                    db, pt.batch_id, pt.post_id, pt.user_id
                )
    except Exception:
        db.rollback()
        logger.error(
            "Failed to update PublishTask %s -> %s", publish_task_id, new_status,
            exc_info=True,
        )
