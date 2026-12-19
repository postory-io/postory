"""The one bell notification of a failed Auto-plug (``post_failed`` type).

A fired or not-reached plug is shown on the post and tells no one; a failed
one is told once (dedup on the run), naming the post's account and the reason
(``codes.REASON_TEXT``; the web app words it per locale from
``data.i18n`` ``auto_plug_failed``). Telegram follows ``notifications.upsert``.
Never raises: the run's outcome is already committed.
"""

from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.models.post_plug_run import PostPlugRun
from app.models.social_connection import SocialConnection
from app.services.plugs import codes

logger = logging.getLogger(__name__)


def notify_plug_failed(db: Session, run: PostPlugRun) -> None:
    try:
        from app.services import notifications
        from app.services.publish_failure_alert import handle_prefix_of, platform_label
        from app.utils.posts_list_url import posts_list_post_path

        connection = db.get(SocialConnection, run.social_connection_id)
        label = platform_label(run.platform)
        from app.services.networks.registry import shareable_handle

        raw = shareable_handle(run.platform, connection.platform_username if connection else None)
        handle = str(raw).lstrip("@") if raw else None
        body = codes.reason(run.error_code) or codes.REASON_TEXT[codes.PLATFORM_ERROR]
        prefix = handle_prefix_of(run.platform)
        title = f"Auto-plug failed on {prefix}{handle} ({label})" if handle else f"Auto-plug failed on {label}"
        notifications.upsert(
            db,
            run.user_id,
            type="post_failed",
            dedup_key=f"auto_plug:{run.id}",
            title=title,
            body=body,
            data={
                "post_id": str(run.post_id),
                "platform": run.platform,
                "error": body,
                "is_auth_error": run.error_code == codes.AUTH,
                "social_connection_id": str(run.social_connection_id),
                "social_connection_platform": run.platform,
                "social_connection_username": handle,
                "cta": posts_list_post_path(run.post_id),
                "i18n": notifications.i18n(
                    "auto_plug_failed", platform=label, handle=handle, handle_prefix=prefix,
                    error_code=run.error_code,
                ),
            },
        )
    except Exception:
        db.rollback()
        logger.error("Auto-plug failure notice failed (run=%s)", run.id, exc_info=True)
