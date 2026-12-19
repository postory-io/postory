"""An audio file in Media: its cap, and its length read on the worker.

Uploads go straight from the browser to R2, so the API never holds the bytes.
After a confirm (``media.confirm_upload`` for a composer file,
``media_library_uploads.confirm_upload`` for a Media-page one) the length is read
on the worker: :func:`store_audio_facts` downloads the object to a temp file and
``tinytag`` reads it. A path that already holds the bytes (a URL import) reads it
inline with :func:`read_audio_facts` and queues nothing.

**The library file owns the length.** The task writes it on the asset and on every
``post_media`` row of that asset still without one: the composer upload's own row
and any attachment made while the task ran. ``media_library_attach`` copies the
asset's value when it attaches, under the same library lock this task writes
under, re-reading the asset first, so no attachment keeps a NULL the task already
replaced. A post file with no library file gets its own row's length.

Nothing here ever fails an upload: a file that does not read as audio keeps a
NULL length, and the reason is logged.
"""

from __future__ import annotations

import logging
import tempfile
from typing import IO
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.services.media_types import MAX_AUDIO_SIZE

logger = logging.getLogger(__name__)


def check_audio_size(file_size: int) -> None:
    """Audio's one cap on every plan (``media_types.MAX_AUDIO_SIZE``): 413 ``too_large``."""
    from app.services import media_upload_events as upload_events

    if file_size > MAX_AUDIO_SIZE:
        raise upload_events.tag_refusal(HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"File too large. Max {MAX_AUDIO_SIZE // (1024 * 1024)}MB for audio",
        ), upload_events.TOO_LARGE)


def read_audio_facts(fileobj: IO[bytes]) -> float | None:
    """The audio's length in seconds, or None when the bytes do not read as audio.
    Reads from the start and leaves the file rewound; never raises."""
    from tinytag import TinyTag, TinyTagException

    try:
        fileobj.seek(0)
        tag = TinyTag.get(file_obj=fileobj)
    except TinyTagException as exc:
        logger.info("Audio facts not read (%s)", exc)
        return None
    except Exception:
        logger.warning("Audio facts not read", exc_info=True)
        return None
    finally:
        try:
            fileobj.seek(0)
        except Exception:  # noqa: BLE001 - a closed file has nothing to rewind
            pass
    seconds = tag.duration
    return round(float(seconds), 3) if seconds and seconds > 0 else None


def _needs_facts(row) -> bool:
    return getattr(row, "media_type", None) == "audio" and getattr(row, "duration_seconds", None) is None


def _kind_of(row) -> str:
    from app.models.media_asset import MediaAsset

    return "asset" if isinstance(row, MediaAsset) else "media"


def queue_audio_facts(row) -> None:
    """Queue the length read for a committed ``PostMedia`` or ``MediaAsset`` that is
    an audio with no length yet; anything else, or a broker failure, queues nothing."""
    if not _needs_facts(row):
        return
    try:
        from app.tasks.media_audio import read_audio_facts as task

        task.delay(_kind_of(row), str(row.id))
    except Exception:
        logger.warning("Audio %s: length read not queued", row.id, exc_info=True)


def queue_after_commit(db: Session, row) -> None:
    """:func:`queue_audio_facts` once the caller's transaction commits."""
    if not _needs_facts(row):
        return
    from sqlalchemy import event

    kind, row_id = _kind_of(row), row.id

    def _queue(_session) -> None:
        try:
            from app.tasks.media_audio import read_audio_facts as task

            task.delay(kind, str(row_id))
        except Exception:
            logger.warning("Audio %s: length read not queued", row_id, exc_info=True)

    event.listen(db, "after_commit", _queue, once=True)


def _owner(db: Session, kind: str, row_id: UUID):
    """The row that owns the length: the live library file (the asset itself, or a
    post file's asset), else the post file. None when it is gone or not audio."""
    from app.models.media_asset import MediaAsset
    from app.models.post_media import PostMedia

    def live_asset(asset_id):
        return db.query(MediaAsset).filter(
            MediaAsset.id == asset_id, MediaAsset.deleted_at.is_(None), MediaAsset.status == "uploaded",
            MediaAsset.media_type == "audio",
        ).populate_existing().first()

    if kind == "asset":
        return live_asset(row_id)
    media = db.query(PostMedia).filter(
        PostMedia.id == row_id, PostMedia.status == "uploaded", PostMedia.media_type == "audio",
    ).populate_existing().first()
    if media is not None and media.asset_id is not None:
        return live_asset(media.asset_id) or media
    return media


def _write(db: Session, kind: str, row_id: UUID, seconds: float) -> bool:
    """Write the length under the user's library lock on what is still there."""
    from app.models.media_asset import MediaAsset
    from app.models.post_media import PostMedia
    from app.services.media_library import _lock_library

    owner = _owner(db, kind, row_id)
    if owner is None:
        return False
    _lock_library(db, owner.user_id)
    owner = _owner(db, kind, row_id)  # re-read under the lock
    if owner is None:
        db.rollback()
        return False
    if owner.duration_seconds is None:
        owner.duration_seconds = seconds
    if isinstance(owner, MediaAsset):
        db.query(PostMedia).filter(
            PostMedia.asset_id == owner.id, PostMedia.duration_seconds.is_(None),
        ).update({PostMedia.duration_seconds: owner.duration_seconds}, synchronize_session=False)
    db.commit()
    return True


def store_audio_facts(db: Session, kind: str, row_id: UUID) -> float | None:
    """Read an uploaded audio's length and store it (module docstring). The length
    stored, or None (gone meanwhile, unreadable). No transaction stays open across
    the download."""
    from app.services import r2_storage

    db.expire_all()
    owner = _owner(db, kind, row_id)
    if owner is None:
        db.rollback()
        return None
    r2_key, known = owner.r2_key, owner.duration_seconds
    db.commit()
    seconds = known
    if seconds is None:
        with tempfile.TemporaryFile() as handle:
            r2_storage.download_fileobj(r2_key, handle)
            seconds = read_audio_facts(handle)
        if seconds is None:
            logger.info("Audio %s %s: no length read, kept NULL", kind, row_id)
            return None
    return seconds if _write(db, kind, row_id, seconds) else None
