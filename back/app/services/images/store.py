"""Where a generated image lands: its post, or its chat (``jobs.run_generation``).

**A post** (:func:`on_post`): through the web's own media rules
(``media_claim.claim_row`` + ``store_and_confirm``) with no alt text, then the
library (``register_media``). With ``replace_media_id`` the new image takes the
place of that media of the same post — its part and position — and the old one
comes off the post (its row under the post's lock, then its object, as
``media.delete_media`` does); the library keeps its copy (the old image is
registered first, in case it never was). One already gone is no error: the new
image is simply added. When the old one was a chat photo (a copy of one, or an image
drawn on a chat's post), the row keeps that photo's key (``replaced_photo_key``) for its chat card
and its new version (``post_chat``). A post on a chat's board: the image is that chat's photo too
(``post_chat.link``, in the run's success write).

**A chat** (:func:`in_chat`): the JPEG is registered under the owner's quota,
then linked to a sent chat attachment in the same transaction.

**The library** (:func:`in_library`): a library file of its own —
the JPEG put at ``{user_id}/library/{id}.jpg``, in the folder asked (one deleted
meanwhile: the root), with no alt — after the library's room check under its
lock (no room: ``library_full``, nothing stored or charged). No upload quota
check, as in a chat: an image the user paid for is no upload.

On every path the gallery file the image became (a twin already there too) is the
generation's ``asset_id`` and is marked ``source = 'ai'`` (:func:`_link_file`): the
gallery's AI chip, its model and prompt read that link.

All three are fenced: the generation must still be this worker's (``running``,
not closed as a timeout since) when the result is written; else nothing stays.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.chat_attachment import ChatAttachment
from app.models.image_generation import ImageGeneration
from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.user import User
from app.services.images import generate

logger = logging.getLogger(__name__)

EDITABLE = ("draft", "scheduled", "session_shadow", "archived")


def _fence(db: Session, generation_id):
    """The row's live columns, locked; ``timeout`` when it is no longer running."""
    current = (
        db.query(ImageGeneration.status, ImageGeneration.target_segment_id, ImageGeneration.replace_media_id,
                 ImageGeneration.target_unplaced)
        .filter(ImageGeneration.id == generation_id)
        .with_for_update()
        .one()
    )
    if current.status != "running":
        raise generate.ImageFailure("timeout")
    return current


def _link_file(db: Session, generation_id, asset) -> None:
    """The gallery file this generation made (a twin already there too) is its ``asset_id``,
    marked ``ai``; inside the caller's transaction."""
    asset.source = "ai"
    db.query(ImageGeneration).filter(ImageGeneration.id == generation_id).update(
        {"asset_id": asset.id}, synchronize_session=False,
    )


def on_post(db: Session, row: ImageGeneration, jpeg: generate.Jpeg) -> PostMedia:
    """The image onto its post, by the web's own rules; raises ImageFailure."""
    from app.mcp.errors import McpFailure
    from app.services import media_library, r2_storage
    from app.services.delivery_rearm import release_for_owner_edit
    from app.services.plan_limits import LimitExceeded
    from app.services.posts import refuse_if_mid_publish
    from app.services.posts.media_claim import claim_row, store_and_confirm

    # Fenced: the generation must still be this worker's, and its part still there —
    # ``segment_id`` turns NULL (part 1) when the part is removed, ``target_segment_id``
    # keeps what was asked. The post's row lock holds a concurrent parts
    # save off until the claim commits.
    current = _fence(db, row.id)
    user = db.get(User, row.user_id)
    post = db.get(Post, row.post_id) if row.post_id else None
    if user is None or post is None or post.status not in EDITABLE:
        raise generate.ImageFailure("post_unavailable")
    db.query(Post.id).filter(Post.id == post.id).with_for_update().one()
    segment_id = current.target_segment_id
    replace_id = current.replace_media_id
    if segment_id is not None and not any(s.id == segment_id for s in post.segments or []):
        raise generate.ImageFailure("post_unavailable")
    generation_id = row.id
    try:
        refuse_if_mid_publish(db, [post.id], user.id)
        release_for_owner_edit(db, user_id=user.id, post_id=post.id)
        media = claim_row(
            db, user, post,
            file_name=f"ai-image-{str(generation_id)[:8]}.jpg",
            mime_type="image/jpeg",
            file_size=len(jpeg.data),
            segment_id=segment_id,
            commit=True,
            unplaced=current.target_unplaced,
        )
        r2_key = media.r2_key
        db.rollback()  # no transaction across the PUT
        store_and_confirm(
            db, user, media, lambda: r2_storage.upload_bytes(r2_key, jpeg.data, "image/jpeg"), "upload",
            source="ai",
        )
    except McpFailure as exc:
        raise generate.ImageFailure(
            "storage_unavailable" if exc.code == "storage_unavailable" else "post_unavailable"
        ) from exc
    except (HTTPException, LimitExceeded) as exc:
        raise generate.ImageFailure("post_unavailable") from exc
    media.width, media.height = jpeg.width, jpeg.height
    db.commit()
    asset = media_library.register_media(db, media, source="ai")
    if asset is not None:
        _link_file(db, generation_id, asset)
        db.commit()
    if replace_id is not None:
        # The chat photo the old one is (a copy of it, or drawn on this chat's post) is named on the row
        # before it comes off: that photo's chat card then reads "replaced on post N" (``sessions/image_offers``).
        from app.services.images import post_chat

        key = post_chat.replaced_photo(db, user.id, post_chat.of_media(db, user.id, replace_id))
        if take_place(db, user, media, replace_id) and key:
            db.query(ImageGeneration).filter(ImageGeneration.id == generation_id).update(
                {"replaced_photo_key": key}, synchronize_session=False,
            )
            db.commit()
    return media


def take_place(db: Session, user: User, new: PostMedia, old_id: uuid.UUID) -> bool:
    """``new`` takes ``old_id``'s place on the post; the old one comes off it.
    Best effort past the stored image: a failure leaves both on the post, logged.
    Also an image turn's replace (``chat_turn``), after its copy onto the post. True
    when the old one came off."""
    from app.services import media_library, r2_storage
    from app.services import post_generation_receipts as receipts
    from app.services.posts.media_locking import owned_media

    new_id, post_id = new.id, new.post_id
    try:
        old = db.query(PostMedia).filter(
            PostMedia.id == old_id, PostMedia.post_id == post_id, PostMedia.user_id == user.id,
        ).first()
        if old is None:
            db.commit()
            return False  # already gone: the new image was simply added
        media_library.register_media(db, old)  # the library keeps it (a no-op when it is there)
        old = owned_media(db, user.id, old_id)  # the post's lock, re-read under it
        if old is None or old.post_id != post_id:
            db.commit()
            return False
        change = receipts.begin(db, post_id)
        fresh = db.get(PostMedia, new_id)
        fresh.position, fresh.segment_id, fresh.unplaced = old.position, old.segment_id, old.unplaced
        old_key = old.r2_key
        db.delete(old)
        receipts.end(db, change)
        db.commit()
    except Exception:  # noqa: BLE001 - the new image is stored and will be charged
        db.rollback()
        logger.error(
            "AI image: could not replace media %s with %s", old_id, new_id, exc_info=True,
            extra={"failure_kind": "ai_image_replace"},
        )
        return False
    try:
        from app.services.media_types import is_library_key
        if not is_library_key(old_key):
            r2_storage.delete_object(old_key)
    except Exception:  # noqa: BLE001 - the row is gone; an orphan object only costs storage
        logger.error("AI image: could not delete replaced object %s", old_key, exc_info=True,
                     extra={"failure_kind": "ai_image_replace"})
    return True


def in_chat(db: Session, row: ImageGeneration, jpeg: generate.Jpeg) -> ChatAttachment:
    """The image as a sent photo of its chat, then into the library; raises ImageFailure."""
    from app.services import media_library, r2_storage
    from app.services.chat_attachments import uploads
    from app.services.chat_attachments.binding import SENT_PHOTO_DAYS

    generation_id, user_id, session_id = row.id, row.user_id, row.session_id
    _fence(db, generation_id)
    user = db.get(User, user_id)
    if user is None or not session_id:
        raise generate.ImageFailure("internal_error")
    db.rollback()  # no transaction across the PUT
    attachment_id = uuid.uuid4()
    key = uploads.final_key(user_id, attachment_id, "jpg")
    try:
        r2_storage.upload_bytes(key, jpeg.data, "image/jpeg")
    except Exception as exc:  # noqa: BLE001 - nothing was written; no charge
        logger.error("AI image: could not store chat image %s", generation_id, exc_info=True,
                     extra={"failure_kind": "ai_image_provider"})
        raise generate.ImageFailure("storage_unavailable") from exc
    try:
        _fence(db, generation_id)
        now = datetime.now(timezone.utc)
        photo = ChatAttachment(
            id=attachment_id, user_id=user_id, session_id=session_id, r2_key=key,
            incoming_key=uploads.incoming_key(user_id, attachment_id),
            public_url=media_library._public_url(key), mime_type="image/jpeg", file_size=len(jpeg.data),
            width=jpeg.width, height=jpeg.height, status="uploaded",
            sent_at=now, expires_at=now + timedelta(days=SENT_PHOTO_DAYS),
        )
        db.add(photo)
        db.flush()  # the photo row before the generation points at it
        from app.services.chat_attachments.library import link_chat_file
        asset, _ = link_chat_file(db, user, photo, explicit=False, source="ai")
        db.query(ImageGeneration).filter(ImageGeneration.id == generation_id).update(
            {"chat_attachment_id": attachment_id}, synchronize_session=False,
        )
        _link_file(db, generation_id, asset)
        db.commit()
    except BaseException:
        db.rollback()
        try:
            r2_storage.delete_object(key)
        except Exception:  # noqa: BLE001 - the original failure is the one to raise
            logger.error("AI image: could not drop chat image object %s", key, exc_info=True)
        raise
    return db.get(ChatAttachment, attachment_id)


def in_library(db: Session, row: ImageGeneration, jpeg: generate.Jpeg):
    """The image as a file of the user's media library; raises ImageFailure."""
    from app.models.media_asset import MediaAsset
    from app.models.media_folder import MediaFolder
    from app.services import media_library, r2_storage
    from app.services.plan_limits import LimitExceeded, SubscriptionRequired, check_library_room

    generation_id, user_id = row.id, row.user_id
    _fence(db, generation_id)
    user = db.get(User, user_id)
    if user is None:
        raise generate.ImageFailure("internal_error")
    from hashlib import md5

    size = len(jpeg.data)
    identity = md5(jpeg.data, usedforsecurity=False).hexdigest()

    def reuse():
        asset = media_library.find_duplicate(db, user_id, identity, size)
        if asset is not None:
            asset.keep_in_library = True
            asset.last_used_at = datetime.now(timezone.utc)
            asset.source = "ai"
            row.asset_id = asset.id
        return asset

    media_library._lock_library(db, user_id)
    twin = reuse()
    if twin is not None:
        db.commit()
        return twin
    try:
        check_library_room(db, user, size)
    except (LimitExceeded, SubscriptionRequired) as exc:
        raise generate.ImageFailure("library_full") from exc
    db.rollback()  # no transaction (nor the library lock) across the PUT
    asset_id = uuid.uuid4()
    key = f"{user_id}/library/{asset_id}.jpg"
    try:
        r2_storage.upload_bytes(key, jpeg.data, "image/jpeg")
    except Exception as exc:  # noqa: BLE001 - nothing was written; no charge
        logger.error("AI image: could not store library image %s", generation_id, exc_info=True,
                     extra={"failure_kind": "ai_image_provider"})
        raise generate.ImageFailure("storage_unavailable") from exc
    try:
        _fence(db, generation_id)
        media_library._lock_library(db, user_id)
        twin = reuse()
        if twin is not None:
            r2_storage.delete_object(key)
            db.commit()
            return twin
        check_library_room(db, user, size)
        folder_id = row.folder_id
        if folder_id is not None and db.query(MediaFolder.id).filter(
            MediaFolder.id == folder_id, MediaFolder.user_id == user_id,
        ).first() is None:
            folder_id = None  # deleted meanwhile: the root
        now = datetime.now(timezone.utc)
        asset = MediaAsset(
            id=asset_id, user_id=user_id, folder_id=folder_id, r2_key=key,
            public_url=media_library._public_url(key), media_type="image", mime_type="image/jpeg",
            file_size=size, file_name=f"ai-image-{str(generation_id)[:8]}.jpg",
            width=jpeg.width, height=jpeg.height, status="uploaded",
            content_etag=identity, last_used_at=now, source="ai",
        )
        db.add(asset)
        db.flush()
        db.query(ImageGeneration).filter(ImageGeneration.id == generation_id).update(
            {"asset_id": asset_id}, synchronize_session=False,
        )
        db.commit()
    except BaseException as exc:
        db.rollback()
        try:
            r2_storage.delete_object(key)
        except Exception:  # noqa: BLE001 - the original failure is the one to raise
            logger.error("AI image: could not drop library image object %s", key, exc_info=True)
        if isinstance(exc, (LimitExceeded, SubscriptionRequired)):
            raise generate.ImageFailure("library_full") from exc
        raise
    return db.get(MediaAsset, asset_id)
