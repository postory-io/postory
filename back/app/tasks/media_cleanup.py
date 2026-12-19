"""Celery task: reclaim orphaned media.

Presigned R2 upload URLs are handed out before the bytes exist, so every one of
them is a promise the client can simply not keep: PUT gigabytes, never call
`/confirm`, and the object sits in the bucket forever attached to a `pending`
row nobody will ever look at again.

`cleanup_pending_uploads` is what reclaims those, and it *had* a scheduler —
`_media_cleanup_loop`, an in-process asyncio task in the FastAPI app that did
`await asyncio.sleep(86400)` **first**. `back` restarts on every deploy, so the
24-hour timer effectively never elapsed and the sweeper had, in practice, never
run. Beat holds a wall-clock cadence that container restarts cannot reset, and
hourly matches the 1-hour pending cutoff the sweeper itself uses.
"""

import logging

from celery import shared_task

from app.database import SessionLocal

logger = logging.getLogger(__name__)


@shared_task(name="app.tasks.media_cleanup.cleanup_media", ignore_result=True)
def cleanup_media() -> None:
    """Expire old media, and reclaim uploads that were presigned but never confirmed."""
    from app.services.chat_attachments.cleanup import cleanup_chat_photos, cleanup_incoming_objects
    from app.services.media import cleanup_expired_media, cleanup_pending_uploads
    from app.services.support_media import cleanup_pending_support_media

    sweeps = (
        cleanup_expired_media,
        cleanup_pending_uploads,
        cleanup_pending_support_media,
        cleanup_incoming_objects,
        cleanup_chat_photos,
    )
    db = SessionLocal()
    try:
        # Each sweep on its own: one that raises must not skip the ones after it.
        for sweep in sweeps:
            try:
                sweep(db)
            except Exception:
                logger.exception("Media cleanup sweep %s failed", sweep.__name__)
                db.rollback()
    finally:
        db.close()
