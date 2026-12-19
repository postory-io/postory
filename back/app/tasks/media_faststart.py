"""Celery task: move a confirmed video's moov before its mdat.

Queued by ``media.confirm_upload`` only for a video whose moov sits at the end
(``services/media_video.py``); Threads refuses those (FAILED_PROCESSING_VIDEO).
Runs on the default worker: the remux streams through two temp files and holds
only the moov in memory, so it needs disk (twice the file), not RAM.
"""

import logging
from uuid import UUID

from celery import shared_task

from app.database import SessionLocal

logger = logging.getLogger(__name__)


@shared_task(name="app.tasks.media_faststart.faststart_video", ignore_result=True)
def faststart_video(media_id: str) -> None:
    from app.services.media_video import make_faststart

    db = SessionLocal()
    try:
        make_faststart(db, UUID(media_id))
    except Exception:
        # A failed remux keeps the original file; Threads then says why at publish.
        logger.warning("Video %s: fast-start failed, kept as uploaded", media_id, exc_info=True)
    finally:
        db.close()
