"""Expired and abandoned media cleanup, with aggregate locks before R2 writes.

Public wrappers remain in media.py, and its patched storage/config names are
read at call time so route, task and test callers keep the same behavior.
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import exists, or_
from sqlalchemy.orm import Session

from app.services.media_types import is_library_key
from app.models.post import Post
from app.models.media_asset import MediaAsset
from app.models.post_media import PostMedia
from app.models.scheduled_post import ScheduledPost
from app.services.posts.media_locking import locked_candidates


def cleanup_expired_media(db: Session) -> int:
    """Mark expired uploaded media as removed, delete from R2.

    Media still needed to deliver a schedule is skipped (see
    ``SCHEDULE_STATUSES_HOLDING_MEDIA``) — otherwise a post scheduled further out
    than the retention window would publish with its attachment already deleted.
    Media of a running repeat series' origin is skipped too: every occurrence
    copies it (``posts/repeat.py``), so it lives while the series does.
    Skipped rows keep their past ``expires_at``, so the next sweep after the
    schedule reaches a terminal state (or the series ends) reclaims them.
    """
    from app.services import media as media_service
    from app.services.media_library import storage_key_matches

    now = datetime.now(timezone.utc)
    still_scheduled = exists().where(
        ScheduledPost.post_id == PostMedia.post_id,
        ScheduledPost.status.in_(media_service.SCHEDULE_STATUSES_HOLDING_MEDIA),
    )
    running_series = exists().where(
        Post.id == PostMedia.post_id,
        Post.repeat_interval.isnot(None),
        or_(Post.repeat_until.is_(None), Post.repeat_until > now),
    )
    query = (
        db.query(PostMedia)
        .filter(
            PostMedia.status == "uploaded",
            PostMedia.expires_at < now,
            ~exists().where(MediaAsset.id == PostMedia.asset_id, MediaAsset.user_id == PostMedia.user_id,
                            MediaAsset.deleted_at.is_(None), MediaAsset.status == "uploaded",
                            storage_key_matches(PostMedia.r2_key)),
            ~still_scheduled,
            ~running_series,
        )
    )
    expired = locked_candidates(db, query)
    from app.services.media_retention import sweep_gallery
    if not expired:
        return sweep_gallery(db, now)

    r2_keys = [m.r2_key for m in expired if not is_library_key(m.r2_key)]
    media_service.delete_objects(r2_keys)

    for m in expired:
        m.status = "removed"

    db.commit()
    media_service.logger.info("Cleaned up %d expired media items", len(expired))
    return len(expired) + sweep_gallery(db, now)


def retire_detached_objects(db: Session) -> None:
    from botocore.exceptions import ClientError
    from app.models.chat_attachment import ChatAttachment
    from app.models.media_asset import MediaObjectRetirement as Retirement
    from app.services import r2_storage

    rows = db.query(Retirement).filter(
        or_(Retirement.legacy_asset_id.is_(None),
            ~exists().where(MediaAsset.id == Retirement.legacy_asset_id, MediaAsset.deleted_at.is_(None))),
        ~exists().where(MediaAsset.r2_key == Retirement.r2_key, MediaAsset.deleted_at.is_(None)),
        ~exists().where(PostMedia.r2_key == Retirement.r2_key, PostMedia.status != "removed"),
        ~exists().where(ChatAttachment.r2_key == Retirement.r2_key, ChatAttachment.status != "removed"),
    ).order_by(Retirement.created_at).limit(200).with_for_update(skip_locked=True).all()
    if rows:
        verified = []
        for row in rows:
            if row.verified_sha256:
                try:
                    actual = r2_storage.object_sha256(row.r2_key)
                except ClientError as exc:
                    if exc.response["Error"]["Code"] not in {"404", "NotFound", "NoSuchKey"}:
                        raise
                else:
                    if actual != row.verified_sha256:
                        continue
            verified.append(row)
        failed = set(r2_storage.delete_objects([row.r2_key for row in verified]))
        for row in verified:
            if row.r2_key not in failed:
                db.delete(row)
    db.commit()


#: How long a file on a part only the composer had (``PostMedia.unplaced``) waits
#: for the save that places it: past a long edit session, short of a forgotten tab.
UNPLACED_TTL = timedelta(hours=24)


def cleanup_unplaced_media(db: Session) -> int:
    """Drop ``unplaced`` rows no save placed within ``UNPLACED_TTL``.

    The row goes; its object is only queued for retirement, which
    ``retire_detached_objects`` deletes once no live row, library file or chat
    photo holds that key — the library copy ``confirm_upload`` made is never lost.
    """
    from sqlalchemy.dialects.postgresql import insert
    from app.models.media_asset import MediaObjectRetirement

    cutoff = datetime.now(timezone.utc) - UNPLACED_TTL
    stale = locked_candidates(db, db.query(PostMedia).filter(
        PostMedia.unplaced.is_(True), PostMedia.created_at < cutoff,
    ))
    if not stale:
        return 0
    keys = {m.r2_key for m in stale if m.r2_key}
    if keys:
        db.execute(insert(MediaObjectRetirement).values([{"r2_key": k} for k in keys]).on_conflict_do_nothing())
    for m in stale:
        db.delete(m)
    db.commit()
    return len(stale)


def cleanup_pending_uploads(db: Session) -> int:
    """Remove pending uploads older than 1 hour, and unplaced files no save placed."""
    from app.services import media as media_service
    from app.services.media_library_uploads import cleanup_pending

    unplaced_count = cleanup_unplaced_media(db)
    retire_detached_objects(db)
    library_count = cleanup_pending(db) + unplaced_count

    cutoff = datetime.now(timezone.utc) - timedelta(hours=1)
    query = (
        db.query(PostMedia)
        .filter(
            PostMedia.status == "pending",
            PostMedia.created_at < cutoff,
        )
    )
    stale = locked_candidates(db, query)
    if not stale:
        return library_count

    r2_keys = [m.r2_key for m in stale]
    media_service.delete_objects(r2_keys)

    for m in stale:
        db.delete(m)

    db.commit()
    media_service.logger.info("Cleaned up %d stale pending uploads", len(stale))
    return len(stale) + library_count
