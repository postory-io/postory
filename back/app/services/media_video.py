"""A confirmed video upload: read its facts, and make it fast-start.

Uploads go straight from the browser to R2 (presigned PUT), so
the API never holds the bytes. At ``media.confirm_upload`` :func:`inspect_upload`
walks the object's top-level box headers and fetches only its ``moov`` by range
(a handful of small GETs), stores the duration, displayed size and frame rate
on the row — the Threads pre-flight reads them
(``publish_media_preflight.collect_threads_media_issues``) — and, when the moov
sits after the mdat, queues :func:`make_faststart` on the worker.

The remux streams the object to a temp file and back (the moov alone in
memory; ``video_container.faststart``), without re-encoding, under the same key,
so every URL already handed out keeps working. A file already fast-start is
never rewritten. A file with no whole moov anywhere (text named .mp4, a video cut
short) plays nowhere: :func:`inspect_upload` raises :class:`UnreadableVideo` and the
confirm refuses it (``media.checked_video``). Any other file we cannot
read, and a storage error, fails no upload: NULL facts, the original bytes, the
reason logged.
"""

from __future__ import annotations

import logging
import os
import tempfile
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.post_media import PostMedia
from app.services import r2_storage
from app.services.video_container import (
    MAX_MOOV_BYTES,
    NoMovieError,
    VideoContainerError,
    faststart,
    locate_moov,
    read_video_facts,
)

logger = logging.getLogger(__name__)


class UnreadableVideo(Exception):
    """The stored bytes hold no movie: no MP4/MOV at all, or one cut short."""


def inspect_upload(media: PostMedia, total_size: int) -> bool:
    """Store the video's facts on ``media``; True when it needs a fast-start remux.

    The caller commits. Bytes that hold no movie raise :class:`UnreadableVideo`; any
    other failure leaves the facts NULL and returns False.
    """
    if media.media_type != "video" or total_size <= 0:
        return False
    try:
        layout = locate_moov(
            lambda offset, length: r2_storage.read_range(media.r2_key, offset, length),
            total_size,
        )
        if layout.moov.size > MAX_MOOV_BYTES:
            raise VideoContainerError("moov too large to read")
        moov = r2_storage.read_range(media.r2_key, layout.moov.offset, layout.moov.size)
        facts = read_video_facts(moov)
    except NoMovieError as exc:
        logger.info("Video %s: holds no movie (%s)", media.id, exc)
        raise UnreadableVideo(str(exc)) from exc
    except VideoContainerError as exc:
        logger.info("Video %s: facts not read (%s)", media.id, exc)
        return False
    except Exception:
        logger.warning("Video %s: facts not read", media.id, exc_info=True)
        return False
    media.duration_seconds = facts.duration_seconds
    media.width = facts.width
    media.height = facts.height
    media.frame_rate = facts.frame_rate
    return layout.needs_faststart


def queue_faststart(media_id: UUID) -> None:
    """Queue the remux; a broker failure is logged, never raised to the upload."""
    try:
        from app.tasks.media_faststart import faststart_video

        faststart_video.delay(str(media_id))
    except Exception:
        logger.warning("Video %s: fast-start not queued", media_id, exc_info=True)


def _live_row(db: Session, media_id: UUID) -> PostMedia | None:
    db.expire_all()
    media = db.get(PostMedia, media_id)
    if media is None or media.status != "uploaded" or media.media_type != "video":
        return None
    return media


def ensure_faststart(media_id: UUID, r2_key: str) -> bool:
    """Before a send whose network refuses a moov-at-end video (Threads): read the
    stored object's layout and, when its moov still sits after its mdat, remux it
    now. True when it was rewritten.

    The upload's queued remux covers a new file; this covers one it left as
    uploaded — a lost or failed queue, or a file stored before a remux bug was
    fixed (past 8 MB the remux read a short file and gave up, and
    Threads refused the video). A few ranged GETs when the file is already
    fast-start. Its own session: the caller's send holds no transaction to
    share. Never raises: a file it cannot read or rewrite goes as it is, and
    the network says why.
    """
    try:
        head = r2_storage.head_object(r2_key)
        total = int((head or {}).get("ContentLength") or 0)
        if total <= 0:
            return False
        layout = locate_moov(lambda offset, length: r2_storage.read_range(r2_key, offset, length), total)
        if not layout.needs_faststart:
            return False
    except VideoContainerError as exc:
        logger.info("Video %s: layout not read before send (%s)", media_id, exc)
        return False
    except Exception:
        logger.warning("Video %s: layout not read before send", media_id, exc_info=True)
        return False
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        return make_faststart(db, media_id)
    except Exception:
        logger.warning("Video %s: fast-start before send failed, sent as uploaded", media_id, exc_info=True)
        return False
    finally:
        db.close()


def make_faststart(db: Session, media_id: UUID) -> bool:
    """Rewrite the row's object with its moov first. True when it was rewritten.

    The row is re-read before the upload and after it: a media deleted while
    the remux ran must not leave a re-created blob behind with no row to find
    it by, so a row gone by the end deletes the object again.
    """
    media = _live_row(db, media_id)
    if media is None:
        return False
    from app.services.media_types import is_library_key
    r2_key, mime_type, asset_id = media.r2_key, media.mime_type, media.asset_id
    shared = is_library_key(r2_key)
    db.commit()
    with tempfile.TemporaryFile() as src, tempfile.TemporaryFile() as dst:
        r2_storage.download_fileobj(r2_key, src)
        # The size, never the cursor: past 8 MB the parts are written as each
        # arrives, so the position ends wherever the last one finished.
        total = src.seek(0, os.SEEK_END)
        try:
            changed = faststart(src, dst, total)
        except VideoContainerError as exc:
            logger.info("Video %s: kept as uploaded, fast-start skipped (%s)", media_id, exc)
            return False
        if not changed:
            return False
        if shared:
            from app.models.media_asset import MediaAsset
            asset = db.query(MediaAsset).filter(MediaAsset.id == asset_id, MediaAsset.deleted_at.is_(None),
                                                MediaAsset.r2_key == r2_key).with_for_update().first()
            if asset is None:
                return False
        elif _live_row(db, media_id) is None:
            return False
        dst.seek(0)
        r2_storage.upload_fileobj(r2_key, dst, mime_type)
        if shared:
            from app.services.media_library import content_etag
            if not asset.original_etag:
                asset.original_etag, asset.original_size = asset.content_etag, asset.file_size
            asset.content_etag = content_etag(r2_storage.head_object(r2_key))
            db.commit()
            return True
    if _live_row(db, media_id) is None:
        r2_storage.delete_object(r2_key)
        return False
    logger.info("Video %s: moved moov before mdat (fast-start)", media_id)
    return True
