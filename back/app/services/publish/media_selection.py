"""Select the complete, owner-bound attachment set a connector must send."""

import logging
from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.post_media import PostMedia
from app.services import publish_failure_codes as failure_codes
from app.services.publish_failure_codes import with_failure_code

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PublishMedia:
    """Plain attachment facts: a prepare commit cannot expire them mid-send."""

    id: UUID
    r2_key: str
    media_type: str
    mime_type: str | None
    file_size: int | None
    alt_text: str | None = None
    #: An audio's name and length: Telegram's music player shows them (``sendAudio``).
    file_name: str | None = None
    duration_seconds: float | None = None


def _snapshots(rows: list[PostMedia], alt_texts: dict | None = None) -> list[PublishMedia]:
    """``alt_texts`` (``{media id: alt or None}``, a confirmed delivery's frozen
    copy) wins over a row's live alt text for every id it holds."""
    frozen = alt_texts or {}
    return [
        PublishMedia(
            row.id, row.r2_key, row.media_type, row.mime_type, row.file_size,
            frozen[str(row.id)] if str(row.id) in frozen else row.alt_text,
            row.file_name, row.duration_seconds,
        )
        for row in rows
    ]


def media_unavailable_error() -> HTTPException:
    """The refusal of a send whose attachment is gone: ``media_unavailable``.

    One copy for every place that finds it — a snapshot naming a deleted row
    (below), and an attachment the retention sweep expired
    (``publish_media_preflight.collect_expired_media_issues``) at the preflight
    and at send time (``publish/delivery.py``).
    """
    return with_failure_code(HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=(
            "An image or video on this post is no longer available, "
            "so nothing was posted. Re-attach it and publish again."
        ),
    ), failure_codes.MEDIA_UNAVAILABLE)


def load_publish_media(
    db: Session,
    user_id: UUID,
    *,
    post_id: UUID | None = None,
    media_ids: list[UUID] | None = None,
    alt_texts: dict | None = None,
) -> list[PublishMedia]:
    """Resolve explicit IDs in caller order, or fall back to a post's media.

    An explicit empty list means text-only. An unavailable explicit attachment
    refuses the entire send: silently dropping it would publish different
    content from the version the owner approved. Session drafts may have a post
    ID with no database row; an existing foreign post is always refused.

    The caller owns this session and transaction. This selector never commits
    or rolls it back. Results contain no attached ORM objects, so the use case
    can finish its preparation transaction before any network call.

    ``alt_texts`` is the alt text the user approved with a confirmed delivery
    (``post_plan.PlannedPart.alt_texts``): sent instead of the live one, so an
    alt edited after the approval does not go out. None reads the live alt.
    """
    if media_ids is not None:
        if not media_ids:
            return []
        rows = (
            db.query(PostMedia)
            .filter(
                PostMedia.id.in_(media_ids),
                PostMedia.user_id == user_id,
                PostMedia.status == "uploaded",
            )
            .all()
        )
        by_id = {row.id: row for row in rows}
        selected = [by_id[mid] for mid in media_ids if mid in by_id]
        if len(selected) != len(media_ids):
            # A user outcome, not a backend fault: the failed row carries
            # ``media_unavailable`` and the user is told; no error stack.
            logger.warning(
                "Publish: %d of %d media items no longer resolve for post %s",
                len(media_ids) - len(selected), len(media_ids), post_id,
            )
            raise media_unavailable_error()
        return _snapshots(selected, alt_texts)
    if post_id is None:
        return []
    post_owner = db.query(Post.user_id).filter(Post.id == post_id).scalar()
    if post_owner is not None and str(post_owner) != str(user_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")
    rows = (
        db.query(PostMedia)
        .filter(
            PostMedia.post_id == post_id,
            PostMedia.user_id == user_id,
            PostMedia.status == "uploaded",
            PostMedia.unplaced.is_(False),  # on no part yet
        )
        .order_by(PostMedia.position)
        .all()
    )
    return _snapshots(rows)
