"""Per-user upload quota for presigned R2 uploads.

Split out of ``media.py`` at the 500-line ceiling. Every path that puts new bytes
in R2 for a user calls :func:`check_upload_quota` before it writes a row: the
composer's presign (``media.request_upload``), a direct library upload
(``media_library_uploads.request_upload``), a gallery file attached to a post
(``media_library_attach.attach_from_library``), an attach by URL
(``posts/media_from_url``) and a chat photo (``chat_attachments/uploads``).

**Why a quota exists at all.** A presigned PUT is a promise the client can keep
however it likes: R2 cannot bind a byte size onto the URL, so the *declared*
``file_size`` the route validates is advisory until ``confirm_upload`` re-reads
the real ``ContentLength``. A client that presigns and simply **never confirms**
is never corrected — the blob just sits in the bucket until
``cleanup_pending_uploads`` sweeps it, up to an hour later.

So the two halves stop different things:

* :data:`MAX_PENDING_UPLOADS_PER_USER` is the only bound available *at presign
  time*, because size cannot be enforced there. It caps how many un-confirmed
  blobs one account can have in flight.
* the rolling byte quota bounds honest volume for a plan that sets one (none
  does today: ``daily_upload_bytes`` is None everywhere, the gallery's room is
  the bound) — and it meters the truth, because ``confirm_upload`` writes R2's
  real size back onto the row.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import exists, func
from sqlalchemy.orm import Session

from app.models.chat_attachment import ChatAttachment
from app.models.image_generation import ImageGeneration
from app.models.post_media import PostMedia
from app.models.media_asset import MediaAsset
from app.models.user import User
from app.plans import get_plan
from app.services import plan_limits

UPLOAD_QUOTA_WINDOW = timedelta(hours=24)
# Outstanding un-confirmed presigns. The composer uploads at most
# MAX_MEDIA_PER_POST in a batch, a few at once, and confirms each as it lands, so a
# real session never approaches this; a scripted presign loop hits it on request 31.
MAX_PENDING_UPLOADS_PER_USER = 30
# Only presigns young enough to still be un-swept count against that cap. Matches
# the 1-hour cutoff `cleanup_pending_uploads` applies, so a user is never wedged
# by orphans the sweeper is already responsible for (or by a sweeper that is late).
PENDING_UPLOAD_WINDOW = timedelta(hours=1)


#: Chat documents one account may upload in :data:`UPLOAD_QUOTA_WINDOW`: 50 at their 10 MB
#: size cap. They hold no library room (never a library file), so without it a presign-PUT-confirm loop
#: stored about 600 MB a minute; real use is a few small files.
CHAT_DOCUMENT_DAILY_BYTES = 500 * 1024 * 1024


def daily_upload_bytes_limit(user: User) -> Optional[int]:
    """Rolling 24h upload allowance in bytes: the plan's ``daily_upload_bytes``
    (None = unlimited — every plan today; the gallery's room is the bound)."""
    return get_plan(user.plan).daily_upload_bytes


def count_upload_bytes_in_window(
    db: Session, user_id: UUID, since: datetime
) -> tuple[int, Optional[datetime]]:
    """Bytes this user has claimed since ``since``, plus the oldest row's timestamp.

    Counts every media row still on the books — including ``pending``, which is
    the whole point: an un-confirmed presign is exactly the blob this quota is
    meant to price. Rows the user deleted are gone from R2 too, so they correctly
    stop counting.
    """
    row = (
        db.query(
            # `greatest(..., 0)` because the column is client-declared until confirm
            # rewrites it; a row written before `MediaUploadRequest` gained its lower
            # bound must not subtract from the meter.
            func.coalesce(func.sum(func.greatest(PostMedia.file_size, 0)), 0),
            func.min(PostMedia.created_at),
        )
        .filter(PostMedia.user_id == user_id, PostMedia.created_at >= since)
        .one()
    )
    library_row = db.query(
        func.coalesce(func.sum(func.greatest(MediaAsset.file_size, 0)), 0), func.min(MediaAsset.created_at),
    ).filter(
        MediaAsset.user_id == user_id, MediaAsset.is_direct_upload.is_(True),
        MediaAsset.created_at >= since, MediaAsset.deleted_at.is_(None),
    ).one()
    # Chat photos: every row, a removed one too — deleting a photo never refills the
    # allowance; its row stays (status removed) past this window (chat_attachments.cleanup).
    # An AI image made for the chat is no upload (an image the user paid for): a row an
    # ``image_generations.chat_attachment_id`` points to stays out (images/store.in_chat).
    generated = exists().where(ImageGeneration.chat_attachment_id == ChatAttachment.id)
    chat_row = db.query(
        func.coalesce(func.sum(func.greatest(ChatAttachment.file_size, 0)), 0), func.min(ChatAttachment.created_at),
    ).filter(ChatAttachment.user_id == user_id, ChatAttachment.created_at >= since, ChatAttachment.incoming_key != "", ~generated).one()
    starts = [value for value in (row[1], library_row[1], chat_row[1]) if value is not None]
    total = int(row[0] or 0) + int(library_row[0] or 0) + int(chat_row[0] or 0)
    return total, min(starts) if starts else None


def check_upload_quota(db: Session, user: User, file_size: int) -> None:
    """Raise when this upload would break the rolling byte quota or the presign cap.

    Skipped entirely when plan enforcement is off (kill switch), matching
    every other ``check_*`` in plan_limits.
    """
    if not plan_limits.enforcement_active(user):
        return

    now = datetime.now(timezone.utc)

    pending = (
        db.query(func.count(PostMedia.id))
        .filter(
            PostMedia.user_id == user.id,
            PostMedia.status == "pending",
            PostMedia.created_at >= now - PENDING_UPLOAD_WINDOW,
        )
        .scalar()
        or 0
    )
    pending += db.query(func.count(MediaAsset.id)).filter(
        MediaAsset.user_id == user.id, MediaAsset.status == "pending",
        MediaAsset.deleted_at.is_(None),
        func.coalesce(MediaAsset.upload_expires_at, MediaAsset.created_at + PENDING_UPLOAD_WINDOW) > now,
    ).scalar() or 0
    pending += db.query(func.count(ChatAttachment.id)).filter(
        ChatAttachment.user_id == user.id, ChatAttachment.status == "pending",
        ChatAttachment.created_at >= now - PENDING_UPLOAD_WINDOW,
    ).scalar() or 0
    if pending >= MAX_PENDING_UPLOADS_PER_USER:
        from app.services import media_upload_events as upload_events

        raise upload_events.tag_refusal(HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                f"Too many uploads still in progress ({pending}). "
                "Finish or cancel them before starting more."
            ),
        ), upload_events.TOO_MANY_PENDING)

    cap = daily_upload_bytes_limit(user)
    if cap is None:
        return
    used, oldest = count_upload_bytes_in_window(db, user.id, now - UPLOAD_QUOTA_WINDOW)
    if used + file_size <= cap:
        return

    plan = get_plan(user.plan)
    gb = 1024 * 1024 * 1024
    cap_str = f"{cap // gb} GB" if cap % gb == 0 else f"{cap // (1024 * 1024)} MB"
    raise plan_limits.LimitExceeded(
        code="upload_bytes_daily_limit",
        metric="upload_bytes_daily",
        current=used,
        limit=cap,
        plan=plan.slug,
        # Rolling window, so the allowance returns as the oldest upload ages out.
        reset_at=(oldest + UPLOAD_QUOTA_WINDOW) if oldest else None,
        upgrade_message=(
            f"You've used your {cap_str} daily upload allowance. "
            "It frees up again as earlier uploads pass 24 hours."
        ),
    )


def check_chat_document_bytes(db: Session, user: User, file_size: int) -> None:
    """Raise ``upload_bytes_daily_limit`` when one more chat document of ``file_size`` passes
    :data:`CHAT_DOCUMENT_DAILY_BYTES` in the rolling day; a removed one still counts, as in the daily quota."""
    if not plan_limits.enforcement_active(user):
        return
    from app.services.chat_attachments.documents import DOCUMENT_TYPES

    since = datetime.now(timezone.utc) - UPLOAD_QUOTA_WINDOW
    used, oldest = db.query(
        func.coalesce(func.sum(func.greatest(ChatAttachment.file_size, 0)), 0), func.min(ChatAttachment.created_at),
    ).filter(
        ChatAttachment.user_id == user.id, ChatAttachment.created_at >= since,
        ChatAttachment.mime_type.in_(list(DOCUMENT_TYPES)),
    ).one()
    if int(used) + max(int(file_size or 0), 0) <= CHAT_DOCUMENT_DAILY_BYTES:
        return
    raise plan_limits.LimitExceeded(
        code="upload_bytes_daily_limit",
        metric="chat_document_bytes_daily",
        current=int(used),
        limit=CHAT_DOCUMENT_DAILY_BYTES,
        plan=get_plan(user.plan).slug,
        reset_at=(oldest + UPLOAD_QUOTA_WINDOW) if oldest else None,
        upgrade_message=(
            f"You've uploaded {CHAT_DOCUMENT_DAILY_BYTES // (1024 * 1024)} MB of chat documents in the last 24 hours. "
            "It frees up again as earlier ones pass 24 hours."
        ),
    )
