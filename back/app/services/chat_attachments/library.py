"""Share gallery media with chats. Images use a metadata-free rendition when needed.
Explicit saves pin the original gallery file against ordinary retention."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.chat_attachment import ChatAttachment
from app.models.media_asset import MediaAsset, MediaObjectRetirement
from app.models.post_media import PostMedia
from app.models.user import User
from app.services import media_library, r2_storage
from app.services.chat_attachments import documents, uploads
from app.services.chat_attachments.sanitize import FORMATS, PhotoRejected, sanitize
from app.services.media import MAX_IMAGE_SIZE
from app.services.media_quota import check_upload_quota
from app.services.media_types import ALLOWED_IMAGE_TYPES

_EXTENSIONS = {mime: ext for mime, ext in FORMATS.values()}


def from_library(db: Session, user: User, asset_id: UUID, *, audio: bool = False) -> ChatAttachment:
    """Add an owned gallery file to the chat. Videos share the original and photos retain a safe rendition.
    ``audio``: an audio file is linked the way a video is (the composer's "+"), of any type Media takes:
    what only an AI video's model cannot read is said when one starts (``videos.references.validate``). Without it (a Elements photo, an AI app's generation input) an
    audio file is refused as before."""
    asset = media_library.owned_asset(db, user.id, asset_id)
    if asset.media_type == "video" or (audio and asset.media_type == "audio"):
        # The gallery already verified and charged for the bytes. A chat link is only a reference.
        media_library._lock_library(db, user.id)
        asset = media_library.owned_asset(db, user.id, asset_id)
        row = ChatAttachment(id=uuid4(), user_id=user.id, source_asset_id=asset.id,
                             r2_key=asset.r2_key, incoming_key="", public_url=asset.public_url,
                             mime_type=asset.mime_type, file_size=asset.file_size, width=asset.width,
                             height=asset.height, status="uploaded")
        db.add(row)
        db.commit()
        db.refresh(row)
        return row
    if asset.media_type != "image" or asset.mime_type not in ALLOWED_IMAGE_TYPES:
        raise uploads.refuse("chat_photo_type")
    if asset.file_size > MAX_IMAGE_SIZE:
        raise uploads.refuse("chat_photo_too_large")
    # The pending cap is read-then-write: serialised with the presigns.
    media_library._lock_library(db, user.id)
    reused = _reuse_rendition(db, user, asset)
    if reused is not None:
        return reused
    check_upload_quota(db, user, asset.file_size)
    return _render_in(db, user, asset)


def _reuse_rendition(db: Session, user: User, asset: MediaAsset) -> ChatAttachment | None:
    """An image this user attached before: its safe rendition (or the original, when that was
    already clean) is a library object kept as long as the original, so a new unsent photo is
    a row pointing at it — no copy, no re-encode, no upload quota."""
    prior = db.query(ChatAttachment).filter(
        ChatAttachment.user_id == user.id, ChatAttachment.source_asset_id == asset.id,
        ChatAttachment.status == "uploaded", ChatAttachment.mime_type.in_(ALLOWED_IMAGE_TYPES),
        or_(ChatAttachment.r2_key == asset.r2_key,
            ChatAttachment.r2_key.startswith(asset.r2_key + ".chat-safe", autoescape=True)),
    ).order_by(ChatAttachment.created_at.desc()).first()
    if prior is None:
        return None
    row = ChatAttachment(
        id=uuid4(), user_id=user.id, source_asset_id=asset.id, r2_key=prior.r2_key, incoming_key="",
        public_url=prior.public_url, mime_type=prior.mime_type, file_size=prior.file_size, width=prior.width,
        height=prior.height, original_etag=prior.original_etag, original_size=prior.original_size, status="uploaded",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _render_in(db: Session, user: User, asset: MediaAsset) -> ChatAttachment:
    """The first attach of a library image: its bytes read once, re-encoded without metadata,
    and the result stored as the original's content-addressed rendition (``store_rendition``'s
    layout) — or the original itself when the re-encode is the same bytes. The pending row is
    committed before the storage calls (the presign cap counts it); a refusal forgets it."""
    import hashlib

    attachment_id = uuid4()
    # Never written: kept so the rolling upload quota counts this re-encode as before.
    incoming = uploads.incoming_key(user.id, attachment_id)
    # Placeholder keys of its own (a stuck pending row's sweep deletes both), never the original's.
    placeholder = uploads.final_key(user.id, attachment_id, _EXTENSIONS[asset.mime_type])
    db.add(ChatAttachment(
        id=attachment_id, user_id=user.id, r2_key=placeholder, incoming_key=incoming,
        public_url=media_library._public_url(placeholder), mime_type=asset.mime_type, file_size=asset.file_size,
        status="pending", source_asset_id=asset.id,
    ))
    source_key = asset.r2_key
    db.commit()  # nothing held across the storage calls below
    try:
        sent = r2_storage.read_range(source_key, 0, MAX_IMAGE_SIZE + 1)
        if len(sent) > MAX_IMAGE_SIZE:
            raise PhotoRejected("chat_photo_too_large")
        clean = sanitize(sent, max_bytes=MAX_IMAGE_SIZE)
    except PhotoRejected as exc:
        uploads._drop(db, user.id, attachment_id, [])
        raise uploads.refuse(exc.code) from None
    except Exception:
        uploads._drop(db, user.id, attachment_id, [])
        raise
    digest = hashlib.sha256(clean.data).hexdigest()
    if clean.data == sent:
        key = source_key
    else:
        key = f"{source_key}.chat-safe-{digest}"
        try:
            if not r2_storage.head_object(key):
                r2_storage.upload_bytes(key, clean.data, clean.mime_type)
        except Exception:
            uploads._drop(db, user.id, attachment_id, [])
            raise
    media_library._lock_library(db, user.id)
    asset = media_library.owned_asset(db, user.id, asset.id)
    row = uploads.owned(db, user.id, attachment_id, lock=True)
    if key != asset.r2_key:
        # The original owns the lifetime of its derived renditions (``store_rendition``).
        db.merge(MediaObjectRetirement(r2_key=key, legacy_asset_id=asset.id, verified_sha256=digest))
    row.r2_key, row.public_url = key, media_library._public_url(key)
    row.mime_type, row.file_size = clean.mime_type, len(clean.data)
    row.width, row.height = clean.width, clean.height
    row.original_etag, row.original_size = hashlib.md5(sent, usedforsecurity=False).hexdigest(), len(sent)
    row.status = "uploaded"
    db.commit()
    db.refresh(row)
    return row


def from_post_media(db: Session, user: User, media: PostMedia) -> ChatAttachment:
    """An image on a post as an unsent chat photo of its own, copied from the post's object
    like a library image (the chat image turn's base, ``images/chat_turn``: a replace of
    that image deletes it, the photo stays). No upload quota: it is our copy of an image
    already stored, not a new upload."""
    if media.media_type != "image" or media.mime_type not in ALLOWED_IMAGE_TYPES or media.mime_type not in _EXTENSIONS:
        raise uploads.refuse("chat_photo_type")
    if media.file_size > MAX_IMAGE_SIZE:
        raise uploads.refuse("chat_photo_too_large")
    return _copy_in(db, user, source_key=media.r2_key, mime_type=media.mime_type, file_size=media.file_size,
                    source_asset_id=media.asset_id)


def from_foreign_image(db: Session, user: User, asset: MediaAsset) -> ChatAttachment:
    """Another account's library image (a site example's start frame or reference, MARKETING
    "Use this example") as this user's own unsent chat photo: a server-side copy of its object,
    re-encoded like an upload, linked to no file of theirs. Like :func:`from_post_media`, no
    upload quota: our copy of an image already stored."""
    if asset.media_type != "image" or asset.mime_type not in ALLOWED_IMAGE_TYPES or asset.mime_type not in _EXTENSIONS:
        raise uploads.refuse("chat_photo_type")
    if asset.file_size > MAX_IMAGE_SIZE:
        raise uploads.refuse("chat_photo_too_large")
    return _copy_in(db, user, source_key=asset.r2_key, mime_type=asset.mime_type, file_size=asset.file_size,
                    source_asset_id=None)


def _copy_in(db: Session, user: User, *, source_key: str, mime_type: str, file_size: int,
             source_asset_id: UUID | None) -> ChatAttachment:
    """The pending row, committed before the storage calls, the server-side copy to its
    incoming key, then ``confirm_upload``'s re-encode."""
    attachment_id = uuid4()
    incoming = uploads.incoming_key(user.id, attachment_id)
    final = uploads.final_key(user.id, attachment_id, _EXTENSIONS[mime_type])
    db.add(ChatAttachment(
        id=attachment_id, user_id=user.id, r2_key=final, incoming_key=incoming,
        public_url=media_library._public_url(final), mime_type=mime_type, file_size=file_size,
        status="pending", source_asset_id=source_asset_id,
    ))
    db.commit()  # nothing held across the storage calls below
    try:
        r2_storage.copy_object(source_key, incoming)
    except Exception:
        uploads._drop(db, user.id, attachment_id, [incoming])
        raise
    return uploads.confirm_upload(db, user, attachment_id)


def picked(row: ChatAttachment) -> media_library.Identity | None:
    """The file the user sent, before the re-encode: what the library's dedup matches."""
    return (row.original_etag, row.original_size) if row.original_etag and row.original_size else None


def _file_name(row: ChatAttachment) -> str:
    """What the library lists it as: when it was attached, and its type."""
    stamp = (row.sent_at or row.created_at or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H.%M.%S")
    return f"Chat photo {stamp}.{_EXTENSIONS.get(row.mime_type, 'jpg')}"


def save_to_library(db: Session, user: User, attachment_id: UUID) -> tuple[MediaAsset, bool]:
    """Put a chat photo in the library: ``(asset, duplicate)``; 429 ``media_library_full`` without room."""
    row = uploads.owned(db, user.id, attachment_id)
    now = datetime.now(timezone.utc)
    if (row.status != "uploaded" or (not row.source_asset_id and row.expires_at is not None and row.expires_at <= now)
            or documents.is_document(row.mime_type)):  # a document is material, never a library file
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Photo not found")
    result = link_chat_file(db, user, row, explicit=True)
    db.commit()
    return result


def store_rendition(db: Session, asset: MediaAsset, source: str, size: int) -> str:
    """Reuse immutable bytes for this original. Callers hold the owner's gallery lock."""
    from botocore.exceptions import ClientError

    legacy_key = asset.r2_key + ".chat-safe"
    if source == legacy_key:
        return source  # Keep URLs issued for the earlier, single-rendition layout.
    digest = r2_storage.object_sha256(source)
    target = f"{legacy_key}-{digest}"
    if source.startswith(legacy_key + "-") and source != target:
        raise RuntimeError("Existing chat rendition differs from its content digest")
    if size == asset.file_size and digest == r2_storage.object_sha256(asset.r2_key):
        return asset.r2_key
    try:
        stored = r2_storage.object_sha256(target)
    except ClientError as exc:
        if exc.response["Error"]["Code"] not in {"404", "NotFound", "NoSuchKey"}:
            raise
        r2_storage.copy_object(source, target)
        stored = r2_storage.object_sha256(target)
    if stored != digest:
        raise RuntimeError("Stored chat rendition differs from its content digest")
    # The chat may be removed and its row pruned before the original goes away.
    # Keep an erasure record with the original for as long as these bytes exist.
    db.merge(MediaObjectRetirement(r2_key=target, legacy_asset_id=asset.id, verified_sha256=digest))
    return target


def link_chat_file(
    db: Session, user: User, row: ChatAttachment, *, explicit: bool, source: media_library.Source = "chat",
) -> tuple[MediaAsset, bool]:
    """Link the sanitized chat rendition to its gallery original under the owner's quota lock;
    a new gallery file is marked ``source`` (a chat photo; an AI image made in the chat: ``ai``)."""
    from app.services.posts.parts import delete_r2_objects_after_commit
    from app.services.media_types import is_library_key

    media_library._lock_library(db, user.id)
    stored = row.r2_key
    if row.source_asset_id:
        asset = media_library.owned_asset(db, user.id, row.source_asset_id)
        if explicit:
            asset.keep_in_library = True
        duplicate = True
    else:
        asset, duplicate = media_library.copy_into_library(
            db, user, source_key=stored, file_size=row.file_size, media_type="image",
            mime_type=row.mime_type, file_name=_file_name(row), width=row.width, height=row.height,
            original=picked(row), explicit=explicit, source=source,
        )
        if explicit:
            row.expires_at = None  # a kept file never goes from the chat by itself (``binding.bind``)
    row.source_asset_id = asset.id
    # A library original with metadata may differ from the sanitized bytes
    # safe for a chat. The original owns the lifetime of its derived renditions.
    if stored != asset.r2_key and not is_library_key(stored):
        key = store_rendition(db, asset, stored, row.file_size)
        row.r2_key, row.public_url = key, media_library._public_url(key)
        delete_r2_objects_after_commit(db, [stored])
    return asset, duplicate
