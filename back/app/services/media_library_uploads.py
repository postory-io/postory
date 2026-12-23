"""Presign and confirm files directly into the library, without a post.

Pending assets reserve both room and a presign slot but are never listed or
attachable. Confirmation reads R2's real size and is idempotent under a row
lock; a file whose bytes are already in the library (same ETag and size) is
not kept twice — its object is deleted and the confirm answers with the file
already there. The existing hourly pending-upload sweep reclaims abandoned
reservations.

The browser sends the MD5 of the bytes it is about to PUT (``content_md5``: R2's
ETag of a single-part object is exactly that) and, when it downsized an image
first, the picked file's (``original``): a file already in the library answers
the presign as that file, so its bytes are never sent. The
confirm's ETag check stays, for a client that sends no hash.
"""

import io
import logging
from datetime import datetime, timedelta, timezone
from typing import IO
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.media_asset import MediaAsset
from app.models.media_folder import MediaFolder
from app.models.user import User
from app.services import media, media_audio, media_library as library, media_video, plan_limits, r2_storage
from app.services import media_upload_events as upload_events
from app.services.coded_http_error import CodedHTTPException
from app.services.media_library_folders import require_folder
from app.services.media_quota import check_upload_quota
from app.services.media_types import extension_for

logger = logging.getLogger(__name__)


def request_upload(
    db: Session, user: User, file_name: str, mime_type: str, file_size: int, *, folder_id: UUID | None = None,
    content_md5: str | None = None, original: library.Identity | None = None, resumable: bool = False, keep: bool = True,
    source: library.Source = "upload", asset_id: UUID | None = None, upload_quota: bool = True,
) -> dict:
    """``{asset_id, upload_url}`` for a new file; ``{duplicate}`` (the file
    already holding those bytes, its first ``source`` kept) when ``content_md5``
    or ``original`` names one. A file not kept (a composer or chat file) with
    no folder asked lands in the user's default folder.

    ``asset_id``: the caller's own id for the new file (a server-side store that
    fixed it before calling, ``videos/store``). When a file with that id already
    exists — a replay after this call committed — it answers ``{asset_id,
    upload_url: None, existing}`` and reserves nothing again (no second pending
    row, no room taken twice). ``upload_quota=False`` skips the rolling upload
    quota (a file the user paid to generate is no upload; the library's room is
    still checked)."""
    media_type = media.validate_upload_file(user, mime_type, file_size)
    library._lock_library(db, user.id)
    if asset_id is not None:
        prior = db.query(MediaAsset).filter(MediaAsset.id == asset_id).first()
        if prior is not None:
            if prior.user_id != user.id:
                raise ValueError(f"asset id {asset_id} is another user's")
            db.commit()
            return {"asset_id": prior.id, "upload_url": None, "existing": prior}
    twin = library.find_duplicate(db, user.id, content_md5, file_size, original=original)
    if twin is not None:
        if keep:
            twin.keep_in_library = True
        db.commit()
        return {"duplicate": twin}
    if not keep and folder_id is None:
        folder_id = library.default_folder_id(db, user)
    if resumable and content_md5 and file_size > r2_storage.MULTIPART_CHUNK_BYTES:
        prior = db.query(MediaAsset).filter(
            MediaAsset.user_id == user.id, MediaAsset.status == "pending", MediaAsset.deleted_at.is_(None),
            MediaAsset.multipart_id.isnot(None), MediaAsset.content_etag == content_md5,
            MediaAsset.file_size == file_size, MediaAsset.folder_id == folder_id, MediaAsset.mime_type == mime_type,
            MediaAsset.upload_expires_at > datetime.now(timezone.utc),
        ).first()
        if prior:
            if keep:
                prior.keep_in_library = True
            db.commit()
            return {"asset_id": prior.id, "multipart": True}
    # Under the lock a folder delete takes: the folder cannot go before the row is written.
    require_folder(db, user.id, folder_id)
    if upload_quota:
        check_upload_quota(db, user, file_size)
    plan_limits.check_library_room(db, user, file_size)
    asset_id = asset_id or uuid4()
    key = f"{user.id}/library/{asset_id}.{extension_for(mime_type)}"
    picked_etag, picked_size = original or (None, None)
    asset = MediaAsset(
        id=asset_id, user_id=user.id, folder_id=folder_id, r2_key=key, public_url=library._public_url(key),
        media_type=media_type, mime_type=mime_type, file_size=file_size, file_name=file_name,
        status="pending", is_direct_upload=True, keep_in_library=keep, source=source,
        original_etag=picked_etag, original_size=picked_size,
    )
    # Generate before writing: a missing storage credential leaves no reservation.
    multipart = resumable and file_size > r2_storage.MULTIPART_CHUNK_BYTES
    if multipart:
        asset.content_etag = content_md5
        asset.multipart_id = r2_storage.start_multipart(key, mime_type)
        asset.upload_expires_at = datetime.now(timezone.utc) + timedelta(hours=24)
        upload_url = None
    else:
        # The PUT URL stays usable until expiry. Never hand it the shared file's key.
        asset.r2_key = f"chat-incoming/{user.id}/library-{asset.id}"
        upload_url = r2_storage.generate_presigned_upload_url(asset.r2_key, mime_type)
    db.add(asset)
    try:
        db.commit()
    except Exception:
        if multipart:
            r2_storage.abort_multipart(key, asset.multipart_id)
        raise
    return {"asset_id": asset_id, "upload_url": upload_url, **({"multipart": True} if multipart else {})}


def _declared_parts(size: int):
    chunk = r2_storage.MULTIPART_CHUNK_BYTES
    return {i + 1: min(chunk, size - start) for i, start in enumerate(range(0, size, chunk))}


def upload_parts(db: Session, user: User, asset_id: UUID) -> dict:
    asset = db.query(MediaAsset).filter(
        MediaAsset.user_id == user.id, MediaAsset.id == asset_id, MediaAsset.status == "pending",
        MediaAsset.deleted_at.is_(None), MediaAsset.multipart_id.isnot(None),
        MediaAsset.upload_expires_at > datetime.now(timezone.utc),
    ).with_for_update().first()
    if asset is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Upload reservation not found")
    key, upload_id = asset.r2_key, asset.multipart_id
    expected = _declared_parts(asset.file_size)
    asset.upload_expires_at = datetime.now(timezone.utc) + timedelta(hours=24)
    db.commit()
    # A lost confirm response may follow a completed storage operation.
    if r2_storage.head_object(key):
        received = list(expected)
    else:
        stored = r2_storage.multipart_parts(key, upload_id)
        received = [n for n, size in expected.items() if stored.get(n, {}).get("Size") == size]
    return {
        "part_size": r2_storage.MULTIPART_CHUNK_BYTES, "received": received,
        "upload_urls": {n: r2_storage.presign_part(key, upload_id, n, size)
                        for n, size in expected.items() if n not in received},
    }


def _complete_parts(asset: MediaAsset) -> dict | None:
    obj = r2_storage.head_object(asset.r2_key)
    if obj is not None or not asset.multipart_id:
        return obj
    if asset.upload_expires_at <= datetime.now(timezone.utc):
        raise HTTPException(status.HTTP_410_GONE, "Upload reservation expired")
    stored = r2_storage.multipart_parts(asset.r2_key, asset.multipart_id)
    expected = _declared_parts(asset.file_size)
    if any(stored.get(n, {}).get("Size") != size for n, size in expected.items()):
        raise HTTPException(status.HTTP_409_CONFLICT, "Some upload parts are missing")
    r2_storage.finish_multipart(asset.r2_key, asset.multipart_id, [stored[n] for n in expected])
    return r2_storage.head_object(asset.r2_key)


def _picked(asset: MediaAsset) -> library.Identity | None:
    return (asset.original_etag, asset.original_size) if asset.original_etag else None


def _replayed_duplicate(db: Session, asset: MediaAsset) -> MediaAsset:
    """A confirm replayed after the first found the file a duplicate: answer
    with the file kept, as the first one did."""
    twin = library.find_duplicate(
        db, asset.user_id, asset.content_etag, asset.file_size, exclude=asset.id, original=_picked(asset),
    )
    if twin is None:
        raise upload_events.tag_refusal(
            HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media not found"), upload_events.NOT_FOUND,
        )
    return twin


def confirm_upload(db: Session, user: User, asset_id: UUID) -> tuple[MediaAsset, bool]:
    """Make a direct upload a library file: ``(asset, duplicate)``. A
    duplicate answers with the user's file already holding those bytes."""
    library._lock_library(db, user.id)
    asset = db.query(MediaAsset).filter(
        MediaAsset.id == asset_id, MediaAsset.user_id == user.id,
    ).with_for_update().first()
    if asset is None or not asset.is_direct_upload:
        raise upload_events.tag_refusal(
            HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media not found"), upload_events.NOT_FOUND,
        )
    if asset.deleted_at is not None:
        return _replayed_duplicate(db, asset), True
    if asset.status == "uploaded":
        return asset, False
    obj = _complete_parts(asset)
    if not obj:
        raise CodedHTTPException(
            status.HTTP_410_GONE,
            "Upload not found in storage. PUT the file to the upload URL first, then try again.",
            code="upload_not_found",
        )
    # Refused before a chat upload is copied: the refusal rolls back, and a
    # delete queued after the commit would leave the object in R2.
    actual_size = int(obj["ContentLength"])
    media._enforce_real_object_size(db, asset, actual_size)
    if actual_size <= 0:
        r2_storage.delete_object(asset.r2_key)
        raise upload_events.tag_refusal(
            HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Uploaded file is empty"),
            upload_events.EMPTY_FILE,
        )
    if asset.media_type == "image":
        asset.width, asset.height = media.checked_image_size(asset.r2_key, actual_size) or (None, None)
    media.checked_video(asset, actual_size)
    if asset.r2_key.startswith("chat-incoming/"):
        from app.services.posts.parts import delete_r2_objects_after_commit

        incoming = asset.r2_key
        canonical = f"{user.id}/library/{asset.id}.{extension_for(asset.mime_type)}"
        r2_storage.copy_object(incoming, canonical, at_most=actual_size)
        obj = r2_storage.head_object(canonical)
        if obj is None:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Stored file could not be verified")
        asset.r2_key = canonical
        asset.public_url = library._public_url(canonical)
        delete_r2_objects_after_commit(db, [incoming])
    if asset.multipart_id and not asset.original_etag:
        asset.original_etag, asset.original_size = asset.content_etag, asset.file_size
    asset.multipart_id = None
    asset.upload_expires_at = None
    asset.file_size = actual_size
    asset.content_etag = library.content_etag(obj)
    twin = library.find_duplicate(db, user.id, asset.content_etag, actual_size, exclude=asset.id, original=_picked(asset))
    if twin is not None:
        if asset.keep_in_library:
            twin.keep_in_library = True
        # The row stays as a deleted file so a replay finds its twin; a
        # storage refusal leaves it pending, and the hourly sweep retries.
        if not r2_storage.delete_objects([asset.r2_key]):
            asset.status = "uploaded"
        asset.deleted_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(twin)
        return twin, True
    asset.status = "uploaded"
    db.commit()
    db.refresh(asset)
    media_audio.queue_audio_facts(asset)  # an audio's length, read on the worker
    return asset, False


def save_file(
    db: Session, user: User, body: bytes | IO[bytes], *, file_name: str, mime_type: str,
    source: library.Source, folder_id: UUID | None = None, made_from: dict | None = None,
    alt_text: str | None = None,
) -> tuple[MediaAsset, bool]:
    """Save a file the server already holds (bytes, or a seekable spooled file) into
    the user's library, kept: ``(asset, duplicate)``. The upload's own rules judge
    it (type and size, the rolling quota, the library's room — ``media_library_full``);
    the same bytes already there are that file (no room taken, its first ``source``
    kept); a new file lands in ``folder_id`` or where new files land (Media
    settings), named ``file_name``, marked ``source``. An image is checked as one,
    an audio's length read from the bytes. No transaction stays open across the
    upload. ``made_from``: what the file was made from (``MediaAsset.made_from``), given to a file already
    there with the same bytes and none of its own (it came by a sync). ``alt_text``: a new file's. Commits."""
    size = _body_size(body)
    media_type = media.validate_upload_file(user, mime_type, size)
    digest = _body_md5(body)

    def reuse() -> MediaAsset | None:
        twin = library.find_duplicate(db, user.id, digest, size)
        if twin is not None:
            twin.keep_in_library = True
            twin.last_used_at = datetime.now(timezone.utc)
            if made_from is not None and twin.made_from is None:
                twin.made_from = made_from
            db.commit()
        return twin

    library._lock_library(db, user.id)
    twin = reuse()
    if twin is not None:
        return twin, True
    folder_id = folder_id if folder_id is not None else library.default_folder_id(db, user)
    require_folder(db, user.id, folder_id)
    check_upload_quota(db, user, size)
    plan_limits.check_library_room(db, user, size)
    db.rollback()  # no transaction (nor the library lock) across the PUT
    asset_id = uuid4()
    key = f"{user.id}/library/{asset_id}.{extension_for(mime_type)}"
    seconds = None
    if media_type == "audio":  # before the upload: upload_fileobj closes a spooled body (it rewinds it after)
        from app.services.media_audio import read_audio_facts

        seconds = read_audio_facts(io.BytesIO(body) if isinstance(body, bytes) else body)
    if isinstance(body, bytes):
        r2_storage.upload_bytes(key, body, mime_type)
    else:
        body.seek(0)
        r2_storage.upload_fileobj(key, body, mime_type)
    try:
        library._lock_library(db, user.id)
        twin = reuse()
        if twin is not None:
            r2_storage.delete_object(key)
            return twin, True
        if folder_id is not None and db.query(MediaFolder.id).filter(
                MediaFolder.id == folder_id, MediaFolder.user_id == user.id).first() is None:
            folder_id = None  # deleted meanwhile: the root
        plan_limits.check_library_room(db, user, size)
        asset = MediaAsset(
            id=asset_id, user_id=user.id, folder_id=folder_id, r2_key=key, public_url=library._public_url(key),
            media_type=media_type, mime_type=mime_type, file_size=size, file_name=file_name, status="uploaded",
            keep_in_library=True, content_etag=digest, last_used_at=datetime.now(timezone.utc), source=source,
            made_from=made_from, alt_text=alt_text,
        )
        if media_type == "image":
            asset.width, asset.height = media.checked_image_size(key, size) or (None, None)
        elif media_type == "audio":
            asset.duration_seconds = seconds
        else:
            media.checked_video(asset, size)
        db.add(asset)
        db.commit()
    except BaseException:
        db.rollback()
        try:
            r2_storage.delete_object(key)
        except Exception:  # noqa: BLE001 - the original failure is the one to raise
            logger.error("Library save: could not drop object %s", key, exc_info=True)
        raise
    db.refresh(asset)
    return asset, False


def _body_size(body: bytes | IO[bytes]) -> int:
    if isinstance(body, bytes):
        return len(body)
    body.seek(0, 2)
    size = body.tell()
    body.seek(0)
    return size


def _body_md5(body: bytes | IO[bytes]) -> str:
    """The bytes' MD5: what a single-part object's ETag is, so a later browser upload
    of the same file (its ``content_md5``) finds this one."""
    import hashlib

    if isinstance(body, bytes):
        return hashlib.md5(body, usedforsecurity=False).hexdigest()
    body.seek(0)
    digest = hashlib.file_digest(body, "md5").hexdigest()
    body.seek(0)
    return digest


def cleanup_pending(db: Session) -> int:
    """Reclaim pending library files using the post-upload sweep's same TTL."""
    stale = db.query(MediaAsset).filter(
        MediaAsset.status == "pending",
        func.coalesce(MediaAsset.upload_expires_at, MediaAsset.created_at + timedelta(hours=1)) < datetime.now(timezone.utc),
    ).with_for_update(skip_locked=True).all()
    for asset in stale:
        if asset.multipart_id:
            r2_storage.abort_multipart(asset.r2_key, asset.multipart_id)
    failed = r2_storage.delete_objects([asset.r2_key for asset in stale])
    removed = [asset for asset in stale if asset.r2_key not in failed]
    for asset in removed:
        db.delete(asset)
    db.commit()
    return len(removed)
