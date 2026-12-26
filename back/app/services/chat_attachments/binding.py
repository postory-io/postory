"""A turn's photos become its chat's (``dispatch_turn``, after both gates).

``bind`` takes only the caller's own confirmed photos that are still unsent or
already this chat's (a retried send carries the same ids) and stamps them sent:
``expires_at`` is 30 days from ``sent_at``. ``turn_photos_delta`` is the state
the turn writes with them — the registry entries for photos new to this chat
(numbers continue the chat's own) and this turn's ``_pending_turn_meta``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional, Sequence, Union
from uuid import UUID

from fastapi import status
from sqlalchemy.orm import Session

from app.models.chat_attachment import ChatAttachment
from app.services.chat_attachments import registry
from app.services.coded_http_error import CodedHTTPException

#: A sent photo's life (the same as a post's media, ``media.RETENTION_DAYS``).
SENT_PHOTO_DAYS = 30
#: The longest a chat keeps a picture with no library file behind it (a video's still, ``video_frames``), whatever the
#: user's own period for post and chat files, "never" too: nothing else would ever delete it.
TEMPORARY_PHOTO_DAYS = 30


def bind(db: Session, user_id, session_id: str, ids: list[UUID],
         document_ids: Sequence[UUID] = ()) -> list[ChatAttachment]:
    """The photos (and ``document_ids``), in the order sent, bound to ``session_id``; commits. A
    document sent as a photo, or a photo as a document, is refused as unavailable: neither path may take the other."""
    from app.services.chat_attachments.documents import is_document

    documents = set(document_ids)
    wanted = list(dict.fromkeys([*ids, *document_ids]))
    if not wanted:
        return []
    rows = {
        row.id: row for row in db.query(ChatAttachment).filter(
            ChatAttachment.id.in_(wanted), ChatAttachment.user_id == user_id,
        ).with_for_update().all()
    }
    from app.models.media_asset import MediaAsset
    from app.models.user import User
    days = db.get(User, user_id).media_published_retention_days
    now = datetime.now(timezone.utc)
    for photo_id in wanted:
        row = rows.get(photo_id)
        if (row is None or row.status != "uploaded" or row.session_id not in (None, session_id)
                or is_document(row.mime_type) != (photo_id in documents)):
            db.rollback()
            # Not the caller's, not confirmed (or already deleted), or another chat's.
            raise CodedHTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "A document in this message is no longer available. Remove it and try again." if photo_id in documents
                else "A photo in this message is no longer available. Remove it and try again.",
                code="chat_document_unavailable" if photo_id in documents else "chat_photo_unavailable",
            )
    for photo_id in wanted:
        row = rows[photo_id]
        if row.session_id is None:
            row.session_id, row.sent_at = session_id, now
            asset = db.get(MediaAsset, row.source_asset_id) if row.source_asset_id else None
            if asset is not None:
                asset.last_used_at = now
            if asset is None and str(row.mime_type or "").startswith("image/"):
                row.expires_at = now + timedelta(days=min(days or TEMPORARY_PHOTO_DAYS, TEMPORARY_PHOTO_DAYS))
            else:
                row.expires_at = now + timedelta(days=days) if days and not (asset and asset.keep_in_library) else None
    db.commit()
    bound = [rows[photo_id] for photo_id in wanted]
    for row in bound:
        db.refresh(row)  # loaded here, off the event loop, never on a later read
        # A video's or an audio's length and an audio's name are its library file's: the registry
        # entry keeps them (``turn_photos_delta``), so the bubble and the agent know them with no read.
        mime = str(row.mime_type or "")
        if mime.startswith(("video/", "audio/")) and row.source_asset_id:
            asset = db.get(MediaAsset, row.source_asset_id)
            if asset is not None:
                row.media_seconds = asset.duration_seconds
                row.media_name = asset.file_name if mime.startswith("audio/") else None
        db.expunge(row)
    db.commit()  # no transaction stays open into the caller's state write
    return bound


def turn_photos_delta(state: Optional[dict], rows: list[ChatAttachment], client_turn_id: Optional[str],
                      bases: Sequence[tuple[ChatAttachment, Union[str, dict]]] = (),
                      elements: Sequence[tuple[ChatAttachment, dict]] = (), missing: Sequence[dict] = ()) -> dict:
    """The registry (with the photos new to this chat) and this turn's pending meta.

    ``bases`` — the image turn's own photos it draws from (``images.chat_turn.request``):
    a copy of a post image with its post media id (``source_media_id``), a Elements image
    with its mark. ``elements`` — a chat turn's Elements photos with theirs (``element_photos.
    Named.mark``), ``missing`` the marks of the items it names with an image not attached. All are numbered
    after the sent photos and never among the turn's sent ``photos``."""
    delta: dict = {}
    entries = registry.registry(state)
    known = {str(e["id"]) for e in entries}
    # The message's own files first, in the order sent, then its elements photos and image bases (
    # the composer's tiles show these numbers before the send, from ``registry.next_number``).
    next_n = registry.next_number(state)
    added: list[dict] = []
    marks: list[dict] = []
    for row, why in [*((row, None) for row in rows), *elements, *bases]:
        media_id, mark = (why, None) if isinstance(why, str) else (None, why)
        if mark is not None:
            marks.append({"id": str(row.id), **mark, "new": str(row.id) not in known})
        if str(row.id) in known:
            continue
        known.add(str(row.id))
        entry = {
            "n": next_n, "id": str(row.id), "url": row.public_url, "w": row.width, "h": row.height,
            "mime": row.mime_type, "r2_key": row.r2_key,
            "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        }
        if media_id:
            entry["source_media_id"] = media_id
        if mark is not None:
            entry[registry.ELEMENT_KEY] = {"slug": mark["slug"], "name": mark["name"]}
        if getattr(row, "source_asset_id", None):
            # The library file it was copied from: a post image of that file is this photo
            # (``graph/pipeline/post_media.read`` names it by this photo, so an edit replaces it).
            entry["source_asset_id"] = str(row.source_asset_id)
        seconds, name = getattr(row, "media_seconds", None), getattr(row, "media_name", None)
        if isinstance(seconds, (int, float)) and seconds > 0:
            entry["seconds"] = round(float(seconds), 3)
        if isinstance(name, str) and name:
            entry["name"] = name[:200]
        added.append(entry)
        next_n += 1
    if added:
        delta[registry.REGISTRY_KEY] = [*entries, *added]
    meta: dict = {}
    if rows:
        meta["photos"] = [str(row.id) for row in rows]
    if marks:
        meta[registry.ELEMENT_PHOTOS_KEY] = marks
    if missing:
        meta[registry.ELEMENT_MISSING_KEY] = list(missing)
    if client_turn_id:
        meta["client_turn_id"] = client_turn_id
    delta[registry.PENDING_TURN_META_KEY] = meta
    return delta
