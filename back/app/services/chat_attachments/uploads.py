"""Presign and confirm a chat photo.

The browser PUTs to ``chat-incoming/{user_id}/{id}`` (presigned for 15 minutes).
The confirm reads at most ``MAX_IMAGE_SIZE`` bytes of it, re-encodes them without
metadata (``sanitize``), writes ``{user_id}/chat/{id}.{ext}`` and deletes the
incoming object. No transaction stays open across a storage call: the row is
read and released first, then locked again only to write the result. The sent
bytes' MD5 and size stay on the row (``original_etag``): the library knows the
photo by the file the user picked, not by its re-encode.

Quota: the rolling byte quota and the pending-presign cap count chat rows too
(``media_quota``).
"""

from __future__ import annotations

import hashlib
import logging
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.chat_attachment import ChatAttachment
from app.models.user import User
from app.services import r2_storage
from app.services.chat_attachments import documents
from app.services.chat_attachments.sanitize import FORMATS, PhotoRejected, sanitize
from app.services.coded_http_error import CodedHTTPException
from app.services.media import MAX_IMAGE_SIZE
from app.services.media_library import _lock_library, _public_url
from app.services.media_quota import check_chat_document_bytes, check_upload_quota
from app.services.media_types import ALLOWED_IMAGE_TYPES
from app.services.r2_storage import STAGING_PREFIX as INCOMING_PREFIX, staging_key as incoming_key

logger = logging.getLogger(__name__)

PRESIGN_SECONDS = 15 * 60
_EXTENSIONS = {mime: ext for mime, ext in FORMATS.values()}


def final_key(user_id, attachment_id, extension: str) -> str:
    return f"{user_id}/chat/{attachment_id}.{extension}"


#: A document's refusals (``documents.DocumentRejected``), each the page's words for it.
DOCUMENT_REFUSALS = {
    "chat_document_type": (status.HTTP_422_UNPROCESSABLE_CONTENT, "Only PDF, DOCX, TXT or Markdown documents can be attached."),
    "chat_document_too_large": (status.HTTP_413_CONTENT_TOO_LARGE, "This document is larger than 10 MB."),
    "chat_document_too_many_pages": (status.HTTP_422_UNPROCESSABLE_CONTENT, "This PDF has more than 30 pages."),
    "chat_document_too_long": (status.HTTP_422_UNPROCESSABLE_CONTENT, "This document is too long (about 30 pages of text at most)."),
    "chat_document_no_text": (status.HTTP_422_UNPROCESSABLE_CONTENT, "No text found in this document. A scanned PDF can't be read yet."),
    "chat_document_unreadable": (status.HTTP_422_UNPROCESSABLE_CONTENT, "This document could not be read. It may be damaged or password-protected."),
}


def refuse(code: str) -> HTTPException:
    """The refusal for a photo or a document we do not keep; ``code`` is what the page words."""
    if code in DOCUMENT_REFUSALS:
        status_code, words = DOCUMENT_REFUSALS[code]
        return CodedHTTPException(status_code, words, code=code)
    if code == "chat_photo_type":
        return CodedHTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Only JPEG, PNG, WebP or GIF images can be attached. Convert HEIC photos to JPEG first.",
            code=code,
        )
    if code == "chat_photo_too_large":
        return CodedHTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE, "This photo is larger than 8 MB.", code=code,
        )
    if code == "chat_photo_too_many_pixels":
        return CodedHTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "This photo has too many pixels (40 megapixels at most).", code=code,
        )
    if code == "chat_photo_too_many_frames":
        return CodedHTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "This GIF is too long (60 frames and 100 megapixels in all at most).",
            code=code,
        )
    if code == "chat_photo_timeout":
        return CodedHTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "This photo took too long to process.", code=code,
        )
    return CodedHTTPException(
        status.HTTP_422_UNPROCESSABLE_CONTENT, "This file could not be read as an image.", code="chat_photo_unreadable",
    )


def request_upload(db: Session, user: User, file_name: str, mime_type: str, file_size: int) -> dict:
    """A pending photo or document and its presigned PUT URL (to the incoming key, 15 minutes)."""
    document = documents.is_document(mime_type)
    if not document and mime_type not in ALLOWED_IMAGE_TYPES:
        raise refuse("chat_photo_type")
    if file_size > (documents.MAX_DOCUMENT_SIZE if document else MAX_IMAGE_SIZE):
        raise refuse("chat_document_too_large" if document else "chat_photo_too_large")
    # The pending cap is read-then-write: serialise one user's presigns.
    _lock_library(db, user.id)
    from app.services import plan_limits
    check_upload_quota(db, user, file_size)
    plan_limits.check_library_room(db, user, file_size)
    if document:
        check_chat_document_bytes(db, user, file_size)
    attachment_id = uuid4()
    incoming = incoming_key(user.id, attachment_id)
    extension = documents.DOCUMENT_EXTENSIONS[mime_type] if document else _EXTENSIONS[mime_type]
    final = final_key(user.id, attachment_id, extension)
    # Generate before writing: a missing storage credential leaves no reservation.
    upload_url = r2_storage.generate_presigned_upload_url(incoming, mime_type, expires_in=PRESIGN_SECONDS)
    db.add(ChatAttachment(
        id=attachment_id, user_id=user.id, r2_key=final, incoming_key=incoming, public_url=_public_url(final),
        mime_type=mime_type, file_size=file_size, status="pending",
        file_name=((file_name or "").strip()[:255] or None) if document else None,
    ))
    db.commit()
    return {"attachment_id": attachment_id, "upload_url": upload_url}


def owned(db: Session, user_id, attachment_id: UUID, *, lock: bool = False) -> ChatAttachment:
    query = db.query(ChatAttachment).filter(ChatAttachment.id == attachment_id, ChatAttachment.user_id == user_id)
    row = (query.with_for_update() if lock else query).first()
    if row is None or row.status == "removed":
        from app.services import media_upload_events as upload_events

        raise upload_events.tag_refusal(
            HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Photo not found"), upload_events.NOT_FOUND,
        )
    return row


def _drop(db: Session, user_id, attachment_id: UUID, keys: list[str]) -> None:
    """Forget a refused upload: its objects and its pending row."""
    r2_storage.delete_objects(keys)
    db.query(ChatAttachment).filter(
        ChatAttachment.id == attachment_id, ChatAttachment.user_id == user_id, ChatAttachment.status == "pending",
    ).delete(synchronize_session=False)
    db.commit()


def _read_incoming(key: str, cap: int | None = None, too_large: str = "chat_photo_too_large") -> bytes:
    cap = MAX_IMAGE_SIZE if cap is None else cap
    head = r2_storage.head_object(key)
    if not head:
        raise CodedHTTPException(
            status.HTTP_410_GONE,
            "Upload not found in storage. PUT the file to the upload URL first, then try again.",
            code="upload_not_found",
        )
    size = int(head.get("ContentLength") or 0)
    if size <= 0:
        raise PhotoRejected("chat_photo_unreadable")
    if size > cap:
        raise PhotoRejected(too_large)
    # A ranged read one byte past the cap: an object replaced after the HEAD still
    # cannot bring more than the cap into memory.
    data = r2_storage.read_range(key, 0, cap + 1)
    if len(data) > cap:
        raise PhotoRejected(too_large)
    return data


def confirm_upload(db: Session, user: User, attachment_id: UUID, *, temporary: bool = False) -> ChatAttachment:
    """Make an uploaded photo attachable (idempotent); refuse and forget one we do not keep. ``temporary``: no
    library file is made of it (a video's still for the next message, ``video_frames``)."""
    row = owned(db, user.id, attachment_id)
    if row.status == "uploaded":
        return row
    if documents.is_document(row.mime_type):
        return _confirm_document(db, row)
    incoming, user_id = row.incoming_key, row.user_id
    db.commit()  # nothing held across the storage calls below

    try:
        sent = _read_incoming(incoming)
        clean = sanitize(sent, max_bytes=MAX_IMAGE_SIZE)
    except PhotoRejected as exc:
        _drop(db, user_id, attachment_id, [incoming])
        raise refuse(exc.code) from None
    except HTTPException:
        # Not there (yet): a confirm racing another may find it already moved.
        row = owned(db, user_id, attachment_id)
        if row.status == "uploaded":
            return row
        db.commit()
        raise
    final = final_key(user_id, attachment_id, clean.extension)
    r2_storage.upload_bytes(final, clean.data, clean.mime_type)
    r2_storage.delete_object(incoming)

    row = owned(db, user_id, attachment_id, lock=True)
    if row.status != "uploaded":
        if final != row.r2_key:
            # The declared type was not the real one: the key follows the bytes.
            row.r2_key, row.public_url = final, _public_url(final)
        row.mime_type, row.file_size = clean.mime_type, len(clean.data)
        row.width, row.height = clean.width, clean.height
        # What R2's ETag of the sent file is: the library's dedup knows the photo by it.
        row.original_etag, row.original_size = hashlib.md5(sent, usedforsecurity=False).hexdigest(), len(sent)
        row.status = "uploaded"
        db.flush()
        if not temporary:
            from app.services.chat_attachments.library import link_chat_file
            link_chat_file(db, user, row, explicit=False)
    db.commit()
    db.refresh(row)
    return row


def _confirm_document(db: Session, row: ChatAttachment) -> ChatAttachment:
    """A document's confirm: its text read once (``documents.extract``) and kept on the row, the file
    itself stored as sent (nothing to strip from it, and nobody but its owner reads it). Never a library file."""
    incoming, user_id, attachment_id, mime_type = row.incoming_key, row.user_id, row.id, row.mime_type
    db.commit()  # nothing held across the storage calls below
    try:
        sent = _read_incoming(incoming, documents.MAX_DOCUMENT_SIZE, "chat_document_too_large")
        found = documents.extract(sent, mime_type)
    except (PhotoRejected, documents.DocumentRejected) as exc:
        _drop(db, user_id, attachment_id, [incoming])
        raise refuse(exc.code) from None
    except HTTPException:
        row = owned(db, user_id, attachment_id)
        if row.status == "uploaded":
            return row
        db.commit()
        raise
    final = final_key(user_id, attachment_id, documents.DOCUMENT_EXTENSIONS[mime_type])
    r2_storage.upload_bytes(final, sent, mime_type)
    r2_storage.delete_object(incoming)
    row = owned(db, user_id, attachment_id, lock=True)
    if row.status != "uploaded":
        row.r2_key, row.public_url = final, _public_url(final)
        row.file_size, row.text_content, row.page_count = len(sent), found.text, found.pages
        row.original_etag, row.original_size = hashlib.md5(sent, usedforsecurity=False).hexdigest(), len(sent)
        row.status = "uploaded"
    db.commit()
    db.refresh(row)
    return row
