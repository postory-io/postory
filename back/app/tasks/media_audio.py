"""Celery task: read a confirmed audio's length.

Queued by ``media.confirm_upload`` and ``media_library_uploads.confirm_upload``
for an audio with no length yet (``services/media_audio.py``). Runs on the
default worker: the object streams to a temp file and ``tinytag`` reads its
headers, so it needs disk for the file (50 MB at most), not RAM.
"""

import logging
from uuid import UUID

from celery import shared_task

from app.database import SessionLocal

logger = logging.getLogger(__name__)


@shared_task(name="app.tasks.media_audio.read_audio_facts", ignore_result=True)
def read_audio_facts(kind: str, row_id: str) -> None:
    from app.services.media_audio import store_audio_facts

    db = SessionLocal()
    try:
        store_audio_facts(db, kind, UUID(row_id))
    except Exception:
        # The file stays as uploaded with no length; nothing else depends on it.
        logger.error("Audio %s %s: length not read, kept NULL", kind, row_id, exc_info=True)
    finally:
        db.close()
