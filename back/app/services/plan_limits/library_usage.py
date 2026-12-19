"""What a user's media library holds, the same count in every edition."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.chat_attachment import ChatAttachment
from app.models.media_asset import MediaAsset
from app.models.post_media import PostMedia

#: A hidden safety cap on the number of files, whatever the room; never shown.
LIBRARY_MAX_FILES = 10_000
#: The asset states that hold room: a confirmed file and a reservation.
LIBRARY_COUNTED_STATUSES = ("uploaded", "pending")


def library_used(db: Session, user_id: UUID) -> tuple[int, int]:
    """``(files, bytes)`` the user's library holds, reservations included."""
    files, used = (
        db.query(func.count(MediaAsset.id), func.coalesce(func.sum(MediaAsset.file_size), 0))
        .filter(
            MediaAsset.user_id == user_id,
            MediaAsset.deleted_at.is_(None),
            MediaAsset.status.in_(LIBRARY_COUNTED_STATUSES),
        )
        .one()
    )
    for model in (PostMedia, ChatAttachment):
        pending, reserved = db.query(func.count(model.id), func.coalesce(func.sum(model.file_size), 0)).filter(
            model.user_id == user_id, model.status == "pending",
            *([ChatAttachment.source_asset_id.is_(None)] if model is ChatAttachment else []),
        ).one()
        files += pending
        used += reserved
    return int(files), int(used)
