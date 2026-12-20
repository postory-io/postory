"""Media service for managing post media uploads."""

import logging
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.config import settings
from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.user import User
from app.services import media_audio, media_video, plan_limits
from app.services import media_upload_events as upload_events
from app.services.media_library_attach import copy_post_media as copy_post_media
from app.services.media_quota import check_upload_quota
from app.services.media_types import (
    MAX_MEDIA_PER_POST,  # noqa: F401 — compatibility export
    ALLOWED_IMAGE_TYPES,  # noqa: F401 — compatibility exports
    ALLOWED_VIDEO_TYPES,  # noqa: F401 — compatibility exports
    is_library_key,
    classify_media_type as _get_media_type,
)
from app.services.r2_storage import (
    delete_object,
    delete_objects,
    generate_presigned_upload_url,
    head_object,
    staging_key,
)

logger = logging.getLogger(__name__)

MAX_IMAGE_SIZE = 8 * 1024 * 1024  # 8 MB
# Video upload cap is plan-dependent (free 100 MB, paid 1 GB) — enforced via
# plan_limits.check_video_size in request_upload, not a fixed constant here.
# Per single post / per thread part the platforms allow at most ~10 (Threads
# carousel). A thread bundles many parts under one post_id, so the post-level
# upload cap is raised; per-part limits are enforced in the composer + connector.
MAX_MEDIA_PER_THREAD_POST = 100
# Keep attachments long enough to remain useful in recent publication history.
# This is plan- and platform-neutral: upload caps stay unchanged, and scheduled
# deliveries still hold media past this window until they reach a terminal state.
RETENTION_DAYS = 30
# ScheduledPost statuses whose delivery still needs the attachment, so its media
# must survive the retention window (a post scheduled further out would otherwise
# publish without its image). Only genuinely settled rows —
# published/cancelled/skipped — release the media so retention applies again
# instead of pinning blobs forever.
#
# `failed` holds too, and must: it has no automatic retry, but it is not terminal
# for the *user*. Publish now accepts a failed row, re-timing it in the composer
# re-arms it to pending, and the post keeps its Scheduled-tab card with both
# actions (post_status.ACTIVE_STATUSES). Excluded here, a delivery that failed
# (expired token, out of credits) lost its image on the next 10-minute sweep past
# expires_at, and the re-armed publish then went out silently text-only.
SCHEDULE_STATUSES_HOLDING_MEDIA = ("pending", "publishing", "reminded", "failed")


def validate_upload_file(user: User, mime_type: str, file_size: int) -> str:
    """The same per-file policy for post and standalone library uploads."""
    media_type = _get_media_type(mime_type)
    if media_type == "image":
        if file_size > MAX_IMAGE_SIZE:
            limit_mb = MAX_IMAGE_SIZE // (1024 * 1024)
            raise upload_events.tag_refusal(HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"File too large. Max {limit_mb}MB for images",
            ), upload_events.TOO_LARGE)
    elif media_type == "audio":
        media_audio.check_audio_size(file_size)
    else:
        plan_limits.check_video_size(user, file_size)
    return media_type


def request_upload(
    db: Session,
    user: User,
    post_id: UUID,
    file_name: str,
    mime_type: str,
    file_size: int,
    *, content_md5: str | None = None,
    segment_id: UUID | None = None, unplaced: bool = False,
    media_id: UUID | None = None,
) -> dict:
    """Validate and create a pending media row, return presigned upload URL.

    The row is born on its part (``media_library_attach.placement``): part 1, the
    saved part ``segment_id`` names, or ``unplaced`` — a part only the composer
    has, on no part until a save lists it.

    ``media_id``: the row's id, given by a caller that fixed it before calling
    (an AI video's finalisation, ``videos/store.on_post``) — a row of this post
    with that id already there is answered as it is (``"existing"``), so a
    replay makes no second row and runs no rule again."""
    user_id = user.id
    # Validate post ownership and status
    post = db.query(Post).filter(
        Post.id == post_id, Post.user_id == user_id
    ).first()
    if not post:
        raise upload_events.tag_refusal(HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Post not found"
        ), upload_events.POST_NOT_FOUND)
    if post.status not in (
        "draft",
        "scheduled",
        "session_shadow",
        "archived",
    ):
        raise upload_events.tag_refusal(HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Can only upload media to draft, scheduled, or archived posts",
        ), upload_events.POST_NOT_EDITABLE)

    # Validate file type and size. Images have a fixed cap; the video cap is
    # plan-dependent (free 100 MB, paid 1 GB) and raises a structured 429 so the
    # global upgrade dialog fires.
    media_type = validate_upload_file(user, mime_type, file_size)

    # Per-user rolling quota + outstanding-presign cap. After the
    # per-file caps so an oversized single file still gets its own 413/429, and
    # before the row is written so a rejected request mints no presigned URL.

    # Serialise this post's uploads until the commit: two files picked at once
    # are two concurrent requests, and without the lock both read the same max
    # position (both rows landed at 0, their order left to chance) and both pass
    # the count cap. attach_from_library takes the same lock.
    from app.services.posts.locking import lock_post

    if not lock_post(db, user_id, post_id):
        raise upload_events.tag_refusal(HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Post not found"
        ), upload_events.POST_NOT_FOUND)
    if media_id is not None:
        existing = db.query(PostMedia).filter(PostMedia.id == media_id).first()
        if existing is not None:
            if existing.post_id != post_id or existing.user_id != user_id:
                raise RuntimeError(f"media id {media_id} is another post's")
            return {"media_id": existing.id, "upload_url": None, "r2_key": existing.r2_key,
                    "public_url": existing.public_url, "existing": existing}

    from app.services import post_generation_receipts as receipts
    receipts.begin(db, post_id)  # a generation's run changes drafts alone
    from app.services.media_library_attach import placement
    segment_id, unplaced = placement(post, segment_id, unplaced)

    from app.services.media_library import _lock_library, find_duplicate
    _lock_library(db, user_id)
    if content_md5:
        asset = find_duplicate(db, user_id, content_md5, file_size)
        if asset is not None:
            # Bytes already in the library: a new attachment of that file, no
            # PUT, no confirm, no room. Always a NEW row — every request is its
            # own attachment. Handing back an existing row of this post gave the
            # same file in part 1 and part 2 one shared row, and the save kept it
            # in the later part only.
            from app.services.media_library_attach import attach_from_library
            item = attach_from_library(
                db, user, post_id, asset.id, file_name=file_name, segment_id=segment_id, unplaced=unplaced,
            )
            return {"media_id": item.id, "r2_key": item.r2_key, "public_url": item.public_url,
                    "upload_url": None, "attached": item}
    check_upload_quota(db, user, file_size)
    plan_limits.check_library_room(db, user, file_size)

    # Check count
    existing_count = (
        db.query(PostMedia)
        .filter(
            PostMedia.post_id == post_id,
            PostMedia.status.in_(["pending", "uploaded"]),
        )
        .count()
    )
    # A thread groups many parts under one post_id (and is_thread isn't set
    # until save), so this is just an abuse ceiling — per-part/platform limits
    # are enforced in the composer and the connector.
    if existing_count >= MAX_MEDIA_PER_THREAD_POST:
        raise upload_events.tag_refusal(HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Maximum {MAX_MEDIA_PER_THREAD_POST} media per post",
        ), upload_events.POST_MEDIA_FULL)

    # Create pending media row
    media_id = media_id or uuid4()
    # The PUT URL stays usable for its hour after the confirm, so it never names a
    # key that lasts: the swept staging prefix, which confirm copies out of into
    # the library (``link_post_file``). A replayed PUT is deleted within the hour.
    r2_key = staging_key(user_id, f"post-{media_id}")
    public_url = f"{settings.r2_public_url}/{r2_key}" if settings.r2_public_url else ""

    # Position = next available
    max_pos = (
        db.query(PostMedia.position)
        .filter(
            PostMedia.post_id == post_id,
            PostMedia.status.in_(["pending", "uploaded"]),
        )
        .order_by(PostMedia.position.desc())
        .first()
    )
    position = (max_pos[0] + 1) if max_pos else 0

    media = PostMedia(
        id=media_id,
        post_id=post_id,
        segment_id=segment_id,
        unplaced=unplaced,
        user_id=user_id,
        r2_key=r2_key,
        public_url=public_url,
        media_type=media_type,
        mime_type=mime_type,
        file_size=file_size,
        file_name=file_name,
        status="pending",
        position=position,
    )
    db.add(media)
    db.commit()

    upload_url = generate_presigned_upload_url(r2_key, mime_type)

    return {
        "media_id": media_id,
        "upload_url": upload_url,
        "r2_key": r2_key,
        "public_url": public_url,
    }


def _enforce_real_object_size(db: Session, media: PostMedia, actual_size: int) -> None:
    """Reject a confirm whose blob in R2 is bigger than the declared ``file_size``.

    ``request_upload`` validates a *client-supplied* size (images: 8 MB, videos: the
    plan cap), so a client that declares 1 byte and then PUTs 900 MB would otherwise
    slip past both caps. R2's ``ContentLength`` is the only trustworthy size, so it
    is re-validated here against the same limits.

    On a violation the blob is dropped and the row is left ``pending`` (invisible to
    ``get_post_media`` and swept by ``cleanup_pending_uploads`` within the hour), so
    the client can retry from a fresh presign. Videos over the plan cap raise the
    structured 429 so the upgrade dialog fires; anything else is a plain 413.
    """
    if actual_size <= media.file_size:
        return

    delete_object(media.r2_key)
    logger.error(
        "Media %s confirmed at %d bytes but declared %d — rejecting upload",
        media.id, actual_size, media.file_size,
    )
    if media.media_type == "video":
        user = db.query(User).filter(User.id == media.user_id).first()
        if user is not None:
            plan_limits.check_video_size(user, actual_size)
    elif media.media_type == "audio":
        media_audio.check_audio_size(actual_size)
    elif actual_size > MAX_IMAGE_SIZE:
        limit_mb = MAX_IMAGE_SIZE // (1024 * 1024)
        raise upload_events.tag_refusal(HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"File too large. Max {limit_mb}MB for images",
        ), upload_events.TOO_LARGE)
    raise upload_events.tag_refusal(HTTPException(
        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
        detail="Uploaded file is larger than the size declared when the upload started",
    ), upload_events.SIZE_MISMATCH)


def checked_image_size(r2_key: str, total_size: int) -> tuple[int, int] | None:
    """A confirmed image's ``(width, height)`` (None when storage could not be
    read); bytes that do not open as an image delete the object and refuse the
    confirm with ``unreadable_image`` — before anything is copied
    or committed, so the rollback leaves no file and nothing in R2."""
    from app.services import media_image_size
    from app.services.coded_http_error import CodedHTTPException

    try:
        return media_image_size.checked_image_size(r2_key, total_size)
    except media_image_size.UnreadableImage:
        delete_object(r2_key)
        raise CodedHTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "This image file is damaged or not a real image. Try exporting it again.",
            code=upload_events.UNREADABLE_IMAGE,
        ) from None


def checked_video(row, total_size: int) -> bool:
    """A confirmed video's facts stored on ``row`` (a library or post file); True when
    it needs the fast-start remux. Bytes that hold no movie delete the object and
    refuse the confirm with ``unreadable_video``, before anything is
    copied or committed, as :func:`checked_image_size` does. Not a video: False."""
    from app.services.coded_http_error import CodedHTTPException

    try:
        return media_video.inspect_upload(row, total_size)
    except media_video.UnreadableVideo:
        delete_object(row.r2_key)
        raise CodedHTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "This video file is damaged or not a real video. Try exporting it again.",
            code=upload_events.UNREADABLE_VIDEO,
        ) from None


def confirm_upload(
    db: Session, user_id: UUID, media_id: UUID, *, commit: bool = True, source: str = "post",
    duration_seconds: float | None = None,
) -> PostMedia:
    """Confirm upload by checking R2 HEAD, set status to uploaded. Commits
    (``commit=False``: flushes only, for a caller that writes many rows in one
    transaction — the dev calendar seed; a video's faststart is queued once
    that transaction commits). A new library file it makes is marked ``source``
    (``media_library.SOURCES``). An audio's length is read on the worker
    (``media_audio``) unless the caller already read it (``duration_seconds``)."""
    from app.services import post_generation_receipts as receipts
    from app.services.posts.media_locking import owned_media

    media = owned_media(db, user_id, media_id)
    change = receipts.begin(db, media.post_id if media else None)
    if not media:
        raise upload_events.tag_refusal(HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Media not found"
        ), upload_events.NOT_FOUND)
    if media.status != "pending":
        raise upload_events.tag_refusal(HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Media is not in pending state",
        ), upload_events.NOT_PENDING)

    # Verify object exists in R2
    obj = head_object(media.r2_key)
    if not obj:
        from app.services.coded_http_error import CodedHTTPException

        # Every presigned PUT here lives an hour (`generate_presigned_upload_url`'s
        # default, v1 `UPLOAD_URL_TTL_S`): younger than that, the link still
        # works and the file was simply never PUT.
        created = media.created_at
        if created is not None and created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        if created is not None and datetime.now(timezone.utc) < created + timedelta(hours=1):
            raise CodedHTTPException(
                status.HTTP_410_GONE,
                "Upload not found in storage. PUT the file to the upload URL first, then try again.",
                code="upload_not_found",
            )
        raise CodedHTTPException(
            status.HTTP_410_GONE,
            "Upload not found in storage. Presigned URL may have expired.",
            code="upload_link_expired",
        )

    actual_size = obj.get("ContentLength")
    if actual_size is not None:
        actual_size = int(actual_size)
        _enforce_real_object_size(db, media, actual_size)
        # Survived the check, so the blob is no bigger than declared — store the
        # size R2 actually holds. The declared value is client-supplied and is
        # routinely an over-estimate (images are compressed in the browser); the
        # rolling upload quota meters this column, so it has to be the truth.
        media.file_size = actual_size
        if actual_size <= 0:
            # Any type: an empty object is no file to post (the library's own refusal).
            delete_object(media.r2_key)
            raise upload_events.tag_refusal(HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Uploaded file is empty",
            ), upload_events.EMPTY_FILE)
    if media.media_type == "image":
        media.width, media.height = checked_image_size(media.r2_key, media.file_size or 0) or (None, None)

    # A video's duration, size and frame rate for the Threads pre-flight, read
    # from its moov by range; no movie in the file refuses it.
    needs_faststart = checked_video(media, media.file_size)
    if media.media_type == "audio" and duration_seconds is not None:
        media.duration_seconds = duration_seconds

    now = datetime.now(timezone.utc)
    media.status = "uploaded"
    media.uploaded_at = now
    media.expires_at = now + timedelta(days=RETENTION_DAYS)
    from app.services.media_library import link_post_file

    db.flush()  # convert the reservation and record the reusable file in one transaction
    asset, _ = link_post_file(db, db.get(User, user_id), media, explicit=False, source=source)
    _fill_image_size(media, asset)
    receipts.end(db, change)
    if not commit:
        db.flush()
        if needs_faststart:
            from sqlalchemy import event

            media_id_ = media.id
            event.listen(db, "after_commit", lambda _s: media_video.queue_faststart(media_id_), once=True)
        media_audio.queue_after_commit(db, media)
        return media
    db.commit()
    db.refresh(media)
    if needs_faststart:
        media_video.queue_faststart(media.id)
    media_audio.queue_audio_facts(media)
    return media


def _fill_image_size(media: PostMedia, asset) -> None:
    """An image's displayed size on its row from the start, so a card lays it out by
    its shape at first paint: the library file's when it has one (read
    from its header as it was copied in), else read here. Never fails the upload."""
    if media.media_type != "image" or (media.width and media.height):
        return
    from app.services.media_image_size import stored_image_size

    size = (asset.width, asset.height) if asset is not None and asset.width and asset.height else None
    size = size or stored_image_size(media.r2_key, media.file_size or 0)
    if size:
        media.width, media.height = size


def refresh_media_retention_after_publish(
    db: Session,
    post_id: UUID | None,
    published_at: datetime | None = None,
) -> int:
    """Keep uploaded attachments available for 30 days after publication.

    Upload age is the wrong anchor once a post is live: a draft prepared five
    days before publishing used to lose its preview two days later. Active
    schedules already prevent cleanup before delivery; this resets their
    expired timestamp, and also covers direct and manually confirmed publishes.
    Never shortens a longer or indefinite retention window.
    """
    if post_id is None:
        return 0
    stamped = published_at or datetime.now(timezone.utc)
    from app.models.media_asset import MediaAsset
    ids = db.query(PostMedia.asset_id).filter(PostMedia.post_id == post_id, PostMedia.status == "uploaded")
    db.query(MediaAsset).filter(MediaAsset.id.in_(ids), MediaAsset.deleted_at.is_(None),
                               (MediaAsset.last_used_at.is_(None)) | (MediaAsset.last_used_at < stamped)).update(
        {MediaAsset.last_used_at: stamped}, synchronize_session=False,
    )
    expiry = stamped + timedelta(days=RETENTION_DAYS)
    return (
        db.query(PostMedia)
        .filter(
            PostMedia.post_id == post_id,
            PostMedia.status == "uploaded",
            PostMedia.expires_at.isnot(None),
            PostMedia.expires_at < expiry,
        )
        .update({PostMedia.expires_at: expiry}, synchronize_session=False)
    )


def delete_media(db: Session, user_id: UUID, media_id: UUID) -> None:
    """Delete a single media item from R2 and DB."""
    from app.services.posts.media_locking import owned_media

    media = owned_media(db, user_id, media_id)
    if media is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Media not found"
        )
    from app.services import post_generation_receipts as receipts

    change = receipts.begin(db, media.post_id)
    if not is_library_key(media.r2_key):
        delete_object(media.r2_key)
    db.delete(media)
    receipts.end(db, change)
    db.commit()


def delete_post_media(db: Session, post_id: UUID) -> None:
    """Delete all media for a post from R2 (DB rows cascade with post)."""
    from app.services.posts.media_locking import lock_posts

    lock_posts(db, [post_id])
    media_rows = db.query(PostMedia).filter(PostMedia.post_id == post_id).all()
    if media_rows:
        r2_keys = [m.r2_key for m in media_rows if not is_library_key(m.r2_key)]
        delete_objects(r2_keys)


# Keeps the IN list below Postgres' 65535 bind-parameter cap; one chunk covers
# every realistic bulk delete.
_MEDIA_LOOKUP_CHUNK = 10_000


def delete_media_for_posts(db: Session, post_ids: list[UUID]) -> None:
    """Delete the R2 blobs of every media row belonging to ``post_ids``.

    One SELECT plus a single batched ``delete_objects`` (which chunks at 1000
    keys per call) for the whole set, instead of ``delete_post_media``'s SELECT +
    HTTPS round-trip per post — clearing 400 archived posts otherwise costs 400
    sequential R2 calls. DB rows cascade away with the posts.

    Takes ids, not a status filter, so the blob set and the row set the caller is
    about to delete are provably the same set. Re-deriving the set from ``status``
    would take a second READ COMMITTED snapshot, and a post that changed status in
    between would either keep live blobs with no DB row left to find them by, or
    lose the blobs of a row that survives.

    ``post_id`` points at the PARENT post for thread parts too (``segment_id``
    distinguishes the part), so this catches every part's blob. Rows already
    marked ``removed`` are included on purpose: ``cleanup_expired_media`` flips
    that flag even for keys R2 reported as failed, so this is the last chance to
    reclaim such a blob before the row cascades away — and the extra keys ride
    along in the same batched call.
    """
    from app.services.posts.media_locking import lock_posts

    lock_posts(db, post_ids)
    r2_keys: list[str] = []
    for i in range(0, len(post_ids), _MEDIA_LOOKUP_CHUNK):
        r2_keys.extend(
            key
            for (key,) in db.query(PostMedia.r2_key)
            .filter(PostMedia.post_id.in_(post_ids[i:i + _MEDIA_LOOKUP_CHUNK]))
            .all() if not is_library_key(key)
        )
    if r2_keys:
        delete_objects(r2_keys)


def reorder_media(
    db: Session, user_id: UUID, post_id: UUID, media_ids: list[UUID]
) -> list[PostMedia]:
    """Update position values for media items."""
    # Verify post ownership
    post = db.query(Post).filter(
        Post.id == post_id, Post.user_id == user_id
    ).first()
    if not post:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Post not found"
        )

    media_rows = (
        db.query(PostMedia)
        .filter(
            PostMedia.post_id == post_id,
            PostMedia.status.in_(["pending", "uploaded"]),
        )
        .all()
    )
    media_map = {m.id: m for m in media_rows}
    from app.services import post_generation_receipts as receipts

    change = receipts.begin(db, post_id)
    for idx, mid in enumerate(media_ids):
        if mid in media_map:
            media_map[mid].position = idx

    receipts.end(db, change)
    db.commit()
    return get_post_media(db, post_id)


def get_post_media(db: Session, post_id: UUID) -> list[PostMedia]:
    """Get uploaded media for a post sorted by position (excludes pending uploads
    and an ``unplaced`` file, which is on no part yet)."""
    return (
        db.query(PostMedia)
        .filter(PostMedia.post_id == post_id, PostMedia.status != "pending", PostMedia.unplaced.is_(False))
        .order_by(PostMedia.position)
        .all()
    )


def cleanup_expired_media(db: Session) -> int:
    from app.services.media_cleanup import cleanup_expired_media as cleanup

    return cleanup(db)


def cleanup_pending_uploads(db: Session) -> int:
    from app.services.media_cleanup import cleanup_pending_uploads as cleanup

    return cleanup(db)
