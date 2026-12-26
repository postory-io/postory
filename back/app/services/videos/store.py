"""Where a finished AI video lands (``pipeline.finalize``): the media library, or its post.

**The library** (:func:`in_library`): the web's own direct-upload path, so the file's
facts come free — ``media_library_uploads.request_upload`` (``source="ai"``, kept, in
the folder asked; one deleted meanwhile: the root) → ``r2_storage.upload_fileobj`` from
the downloaded temp file → ``confirm_upload``, which reads R2's real size and the MP4's
duration, size and frame rate (the pattern of ``mcp/generation_media._store_video``).
No upload quota, as for an AI image (a clip the user paid for is no upload); the
library's room is checked (none: ``library_full``, nothing charged).

**Durable**: both helpers commit inside, so the file's id is fixed before either runs —
the row's ``stored_asset_id``, committed by the caller — and ``request_upload`` is given
it: a replay after any of its commits (a dead worker taken over, two polls at once)
finds that row and reuses it, never makes a second file nor a second pending
reservation eating the library's room. A file whose bytes were already in the library
answers as that file (its twin), as every upload does.

``fence(db)`` is the caller's check that the generation is still its own (raises when
another worker took it over or it was closed); it runs before each write.

**A post** (:func:`on_post`, S2): through the web's own media rules, as an AI image —
``media_claim.claim_row`` (``video/mp4``, born on its part, or ``unplaced`` for a part only
the composer has) + ``store_and_confirm`` (the MP4's facts, fast-start queued, the library
copy linked as an image's is: ``source="ai"``, not kept on its own) + ``register_media``.
The row's id is the generation's ``stored_media_id``, so a replay finds the row (pending:
the object put again and confirmed; uploaded: nothing redone). Before the row is claimed —
under the post's lock, in the claim's own transaction — the post must still be there and
editable, its part (``target_segment_id``) too, the video a regenerate replaces still on
it, and the part's networks must take one more video with that one left out
(:func:`media_rules_refusal`, the request's check again, on the real size). Any of those
gone, or the claim refused: the clip goes into the library instead (:func:`in_library`),
``placed`` false with its ``place_reason``, decided once (committed before the library
helper runs) so a replay never flips it. A regenerate (``replace_media_id``) swaps only
after the new video is stored: it takes the old one's part and place and the old one comes
off the post (the library keeps it), the swap and ``placed`` in one commit; the old one
removed meanwhile, or the swap failing: the new one comes off the post and stays in the
library (kept), the original untouched.

**A chat** (:func:`in_chat`, S3): the clip as a library file (:func:`in_library`, not kept on
its own — a chat's file, as a chat image's library copy) and a sent chat attachment of its
chat pointing at that file (``source_asset_id``, its ``r2_key`` — no second object, as a
library video picked into a chat is), its id the generation's ``stored_attachment_id`` so
a replay finds it. Its number ("Video N") and its message come with the chat's next read or
write (``images.chat_turn.late``). A post on a chat's board (the post card's menu, the
composer, MCP …) makes its video that chat's video too (:func:`link_post_chat`, in the
charge's own transaction): the post decides, as for an AI image (``images.post_chat``).
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from typing import Callable, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.media_asset import MediaAsset
from app.models.media_folder import MediaFolder
from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.user import User
from app.models.video_generation import VideoGeneration
from app.services.videos.generate import VideoFailure

logger = logging.getLogger(__name__)

MIME = "video/mp4"
EDITABLE = ("draft", "scheduled", "session_shadow", "archived")


@dataclass(frozen=True)
class Landed:
    """Where the clip landed: its library file, for a post its media and ``placed``, for a
    chat its attachment."""

    asset_id: object
    media_id: object = None
    placed: Optional[bool] = None
    reason: Optional[str] = None
    attachment_id: object = None


def file_name(generation_id, model: Optional[str] = None) -> str:
    """``ai-video-<id8>.mp4``; an edit's (``videos.edit``, no model made it) ``edited-video-<id8>.mp4``; an upscale's
    (``videos.upscale``) ``video-1080p-<id8>.mp4``."""
    from app.services.videos.models import EDIT_MODEL, changer_of, upscaler_of

    if upscaler_of(model) is not None:
        return f"video-1080p-{str(generation_id)[:8]}.mp4"
    if changer_of(model) is not None:  # something changed in a clip (``videos.change``)
        return f"changed-video-{str(generation_id)[:8]}.mp4"
    return f"{'edited' if model == EDIT_MODEL else 'ai'}-video-{str(generation_id)[:8]}.mp4"


def md5_of(path: str) -> str:
    digest = hashlib.md5(usedforsecurity=False)
    with open(path, "rb") as fh:
        while chunk := fh.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _refusal(exc: Exception) -> VideoFailure:
    """A storage helper's refusal as the generation's failure code."""
    from app.services.plan_limits import LimitExceeded, SubscriptionRequired

    if isinstance(exc, SubscriptionRequired):
        return VideoFailure("library_full")
    if isinstance(exc, LimitExceeded):
        return VideoFailure("library_full" if exc.code == "media_library_full" else "video_too_large")
    return VideoFailure("storage_unavailable")


def in_library(db: Session, row: VideoGeneration, path: str, size: int,
               fence: Callable[[Session], None], *, keep: bool = True, source: str = "ai") -> MediaAsset:
    """The clip at ``path`` (``size`` bytes) as a file of the user's library; raises VideoFailure.
    ``keep`` False: a chat's file (the library's cleanup periods for chat files apply). ``source``: "ai", or
    an edit of the user's own clips' "upload" (no AI label, ``tiktok_delivery.holds_ai_video``)."""
    from app.services import media_library_uploads as uploads
    from app.services import r2_storage
    from app.services.plan_limits import LimitExceeded, SubscriptionRequired

    generation_id, user_id, asset_id = row.id, row.user_id, row.stored_asset_id
    folder_id = row.folder_id
    if asset_id is None:
        raise RuntimeError(f"video generation {generation_id} has no stored_asset_id")
    md5 = md5_of(path)
    fence(db)
    user = db.get(User, user_id)
    if user is None:
        raise VideoFailure("internal_error")
    if folder_id is not None and db.query(MediaFolder.id).filter(
        MediaFolder.id == folder_id, MediaFolder.user_id == user_id,
    ).first() is None:
        folder_id = None  # deleted meanwhile: the root
    try:
        # `original` too: a multipart object's ETag is not its MD5, so the next upload of it is known by this.
        started = uploads.request_upload(
            db, user, file_name(generation_id, row.model), MIME, size, folder_id=folder_id, content_md5=md5,
            original=(md5, size), keep=keep, source=source, asset_id=asset_id, upload_quota=False,
        )
    except (LimitExceeded, SubscriptionRequired, HTTPException, RuntimeError) as exc:
        db.rollback()
        raise _refusal(exc) from exc
    twin = started.get("duplicate")
    if twin is not None:
        return twin
    asset = started.get("existing") or db.get(MediaAsset, asset_id)
    needs_bytes = asset.status == "pending" and asset.deleted_at is None
    key = asset.r2_key
    db.commit()  # nothing open across the PUT
    if needs_bytes:
        try:
            with open(path, "rb") as fh:
                r2_storage.upload_fileobj(key, fh, MIME)
        except Exception as exc:  # noqa: BLE001 - the reservation stays for a replay; no charge
            logger.error("AI video: could not store %s in the library", generation_id, exc_info=True,
                         extra={"failure_kind": "ai_video_storage"})
            raise VideoFailure("storage_unavailable") from exc
    fence(db)
    try:
        stored, _duplicate = uploads.confirm_upload(db, user, asset_id)
    except (LimitExceeded, HTTPException) as exc:
        db.rollback()
        logger.error("AI video: library confirm refused for %s", generation_id, exc_info=True,
                     extra={"failure_kind": "ai_video_storage"})
        raise _refusal(exc) from exc
    return stored


# --------------------------------------------------------------------------- the chat


def _chat_copy(db: Session, row: VideoGeneration, asset: MediaAsset, session_id: str) -> bool:
    """The chat attachment ``stored_attachment_id`` of ``session_id``, pointing at ``asset``
    (inside the caller's transaction); one already there with that id is kept. True when it
    is this generation's."""
    from datetime import datetime, timedelta, timezone

    from sqlalchemy.dialects.postgresql import insert as pg_insert

    from app.models.chat_attachment import ChatAttachment
    from app.services.chat_attachments.binding import SENT_PHOTO_DAYS

    attachment_id = row.stored_attachment_id
    if attachment_id is None:
        raise RuntimeError(f"video generation {row.id} has no stored_attachment_id")
    now = datetime.now(timezone.utc)
    db.execute(
        pg_insert(ChatAttachment.__table__)
        .values(
            id=attachment_id, user_id=row.user_id, session_id=session_id, source_asset_id=asset.id,
            r2_key=asset.r2_key, incoming_key="", public_url=asset.public_url, mime_type=asset.mime_type,
            file_size=asset.file_size, width=asset.width, height=asset.height, status="uploaded",
            sent_at=now, expires_at=now + timedelta(days=SENT_PHOTO_DAYS),
        )
        .on_conflict_do_nothing(index_elements=["id"])
    )
    owner = db.query(ChatAttachment.user_id, ChatAttachment.session_id).filter(
        ChatAttachment.id == attachment_id).one()
    return str(owner.user_id) == str(row.user_id) and owner.session_id == session_id


def in_chat(db: Session, row: VideoGeneration, path: str, size: int,
            fence: Callable[[Session], None], *, source: str = "ai") -> Landed:
    """The clip as a library file of a chat and a sent video of that chat; raises VideoFailure."""
    asset = in_library(db, row, path, size, fence, keep=False, source=source)
    fence(db)
    if not row.session_id or not _chat_copy(db, row, asset, row.session_id):
        db.rollback()
        raise VideoFailure("internal_error")
    db.commit()
    return Landed(asset.id, attachment_id=row.stored_attachment_id)


def link_post_chat(db: Session, row: VideoGeneration) -> Optional[object]:
    """A post's video as a video of the chat whose board holds that post (``images.post_chat``:
    the newest such chat), in a savepoint of the caller's transaction: the attachment's id, or
    None — no such chat, no library file, or any failure (the video is on its post and charged
    whatever happens here)."""
    from app.services.images.post_chat import chat_of_post

    if row.post_id is None or row.asset_id is None:
        return None
    try:
        with db.begin_nested():
            found = chat_of_post(db, row.user_id, row.post_id)
            asset = db.get(MediaAsset, row.asset_id) if found is not None else None
            if asset is None or not _chat_copy(db, row, asset, found[0]):
                return None
            return row.stored_attachment_id
    except Exception:  # noqa: BLE001 - the video stays on its post, charged once
        logger.error("AI video: generation %s not linked to its post's chat", row.id, exc_info=True,
                     extra={"failure_kind": "ai_video_post_chat"})
        return None


# --------------------------------------------------------------------------- the post


class _Candidate:
    """The clip as the media rules read it before its row exists."""

    media_type = "video"
    mime_type = MIME

    def __init__(self, file_size: int = 0, duration_seconds: Optional[float] = None) -> None:
        self.file_size = file_size
        self.duration_seconds = duration_seconds


def part_number(post: Post, segment_id) -> Optional[int]:
    """``segment_id``'s 1-based part (None: part 1), or None when the post has no such part."""
    if segment_id is None:
        return 1
    ids = [s.id for s in sorted(post.segments or [], key=lambda s: s.position)]
    return ids.index(segment_id) + 2 if segment_id in ids else None


def media_rules_refusal(db: Session, post: Post, segment_id, unplaced: bool, *, leave_out=None,
                        file_size: int = 0, seconds: Optional[float] = None):
    """The draft's networks' media rule with one more video on the part (``leave_out``, the
    video a regenerate replaces, not counted) — the check ``attach_media_from_library`` and an
    AI image's MCP start make (``media_url_rules``): the ``McpFailure`` it raises, or None.
    A part only the composer has holds nothing saved yet: the clip alone is judged."""
    from app.mcp.errors import McpFailure
    from app.services.posts.media_from_url import _existing_part_media
    from app.services.posts.media_url_rules import _check_x_rule, rule_targets

    alone = unplaced and segment_id is None
    part = 1 if alone else part_number(post, segment_id)
    held = [] if alone else _existing_part_media(db, post, part)
    items = [*(m for m in held if m.id != leave_out), _Candidate(file_size, seconds)]
    try:
        _check_x_rule(items, "" if part == 1 else f" (part {part})", part, rule_targets(db, post),
                      post_id=post.id)
    except McpFailure as exc:
        return exc
    return None


def _decide_library(db: Session, generation_id, reason: str, asset: Optional[MediaAsset] = None) -> None:
    """``placed`` false, once and committed: what a replay reads before anything else."""
    values = {"placed": False, "place_reason": reason}
    if asset is not None:
        asset.keep_in_library = True  # the user's paid clip, on no post now: kept
        values["asset_id"] = asset.id
    db.query(VideoGeneration).filter(VideoGeneration.id == generation_id).update(
        values, synchronize_session=False)
    db.commit()
    logger.info("AI video: generation %s goes to the library (%s)", generation_id, reason)


def _claim(db: Session, row: VideoGeneration, user: User, size: int) -> Optional[str]:
    """The post row claimed (committed) under the post's lock, or why it cannot be."""
    from app.mcp.errors import McpFailure
    from app.services.delivery_rearm import release_for_owner_edit
    from app.services.plan_limits import LimitExceeded, SubscriptionRequired
    from app.services.posts import refuse_if_mid_publish
    from app.services.posts.locking import lock_post
    from app.services.posts.media_claim import claim_row

    post = db.query(Post).filter(Post.id == row.post_id, Post.user_id == user.id).first() if row.post_id else None
    if post is None or post.status not in EDITABLE or not lock_post(db, user.id, post.id):
        return "post_unavailable"
    db.refresh(post)
    segment_id, unplaced = row.target_segment_id, bool(row.target_unplaced)
    if segment_id is not None and part_number(post, segment_id) is None:
        return "part_gone"
    if row.replace_media_id is not None and db.query(PostMedia.id).filter(
        PostMedia.id == row.replace_media_id, PostMedia.post_id == post.id, PostMedia.user_id == user.id,
    ).first() is None:
        return "replace_gone"
    if media_rules_refusal(db, post, segment_id, unplaced, leave_out=row.replace_media_id, file_size=size,
                           seconds=row.duration_s) is not None:
        return "media_rules"
    try:
        refuse_if_mid_publish(db, [post.id], user.id)
        release_for_owner_edit(db, user_id=user.id, post_id=post.id)
        claim_row(db, user, post, file_name=file_name(row.id), mime_type=MIME, file_size=size,
                  segment_id=segment_id, commit=True, unplaced=unplaced, media_id=row.stored_media_id)
    except McpFailure as exc:
        if exc.code == "storage_unavailable":
            raise VideoFailure("storage_unavailable") from exc
        return "post_unavailable"
    except (HTTPException, LimitExceeded, SubscriptionRequired):
        logger.info("AI video: post upload refused for %s", row.id, exc_info=True)
        return "post_unavailable"
    return None


def _swap(db: Session, user: User, new_id, old_id, generation_id) -> str:
    """The new video takes ``old_id``'s part and place, the old one comes off the post
    (the library keeps it) and ``placed`` is written, in one commit: ``done``; ``gone`` when
    the old one was removed meanwhile, ``failed`` on an error (nothing changed then)."""
    from app.services import media_library, r2_storage
    from app.services import post_generation_receipts as receipts
    from app.services.media_types import is_library_key
    from app.services.posts.media_locking import owned_media

    try:
        post_id = db.get(PostMedia, new_id).post_id
        old = db.query(PostMedia).filter(
            PostMedia.id == old_id, PostMedia.post_id == post_id, PostMedia.user_id == user.id).first()
        if old is None:
            db.commit()
            return "gone"
        media_library.register_media(db, old)  # the library keeps it (a no-op when it is there)
        old = owned_media(db, user.id, old_id)  # the post's lock, re-read under it
        if old is None or old.post_id != post_id:
            db.commit()
            return "gone"
        change = receipts.begin(db, post_id)
        fresh = db.get(PostMedia, new_id)
        fresh.position, fresh.segment_id, fresh.unplaced = old.position, old.segment_id, old.unplaced
        old_key = old.r2_key
        db.delete(old)
        receipts.end(db, change)
        db.query(VideoGeneration).filter(VideoGeneration.id == generation_id).update(
            {"placed": True, "place_reason": None}, synchronize_session=False)
        db.commit()
    except Exception:  # noqa: BLE001 - the new video is stored; it goes to the library instead
        db.rollback()
        logger.error("AI video: could not replace media %s with %s", old_id, new_id, exc_info=True,
                     extra={"failure_kind": "ai_video_replace"})
        return "failed"
    if not is_library_key(old_key):
        try:
            r2_storage.delete_object(old_key)
        except Exception:  # noqa: BLE001 - the row is gone; an orphan object only costs storage
            logger.error("AI video: could not delete replaced object %s", old_key, exc_info=True,
                         extra={"failure_kind": "ai_video_replace"})
    return "done"


def _off_post(db: Session, user_id, media_id) -> None:
    """The new video taken off its post again (its library file stays); best effort."""
    from app.services import media as media_service

    try:
        if db.query(PostMedia.id).filter(PostMedia.id == media_id).first() is not None:
            media_service.delete_media(db, user_id, media_id)
    except Exception:  # noqa: BLE001 - the clip is stored and charged; a stray copy on the post is logged
        db.rollback()
        logger.error("AI video: could not take media %s off its post", media_id, exc_info=True,
                     extra={"failure_kind": "ai_video_replace"})


def _in_library_instead(db: Session, row: VideoGeneration, path: str, size: int,
                        fence: Callable[[Session], None]) -> Landed:
    """A post's clip that did not stay on it, as a library file (``placed`` already false)."""
    db.refresh(row)
    reason = row.place_reason
    if row.asset_id is not None:  # it was on the post: its library copy, kept, is the result
        _off_post(db, row.user_id, row.stored_media_id)
        fence(db)
        asset = db.query(MediaAsset).filter(
            MediaAsset.id == row.asset_id, MediaAsset.deleted_at.is_(None), MediaAsset.status == "uploaded",
        ).first()
        if asset is not None:
            return Landed(asset.id, None, False, reason)
    asset = in_library(db, row, path, size, fence)
    return Landed(asset.id, None, False, reason)


def on_post(db: Session, row: VideoGeneration, path: str, size: int,
            fence: Callable[[Session], None]) -> Landed:
    """The clip at ``path`` onto its post (or the library instead); raises VideoFailure."""
    from app.mcp.errors import McpFailure
    from app.services import media_library, r2_storage
    from app.services.posts.media_claim import store_and_confirm

    generation_id, user_id, media_id = row.id, row.user_id, row.stored_media_id
    if media_id is None:
        raise RuntimeError(f"video generation {generation_id} has no stored_media_id")
    fence(db)
    if row.placed is False:
        return _in_library_instead(db, row, path, size, fence)
    user = db.get(User, user_id)
    if user is None:
        raise VideoFailure("internal_error")
    if db.get(PostMedia, media_id) is None:
        reason = _claim(db, row, user, size)
        if reason is not None:
            db.rollback()
            fence(db)
            _decide_library(db, generation_id, reason)
            return _in_library_instead(db, row, path, size, fence)
    media = db.get(PostMedia, media_id)
    if media.status == "pending":
        key = media.r2_key
        db.commit()  # nothing open across the PUT

        def put() -> None:
            with open(path, "rb") as fh:
                r2_storage.upload_fileobj(key, fh, MIME)

        fence(db)
        try:
            store_and_confirm(db, user, media, put, "upload", source="ai")
        except Exception as exc:  # noqa: BLE001 - the row is undone (compensate); a replay claims again
            db.rollback()
            if (isinstance(exc, McpFailure) and exc.code == "storage_unavailable") or isinstance(exc, OSError):
                logger.error("AI video: could not store %s on its post", generation_id, exc_info=True,
                             extra={"failure_kind": "ai_video_storage"})
                raise VideoFailure("storage_unavailable") from exc
            logger.info("AI video: post confirm refused for %s", generation_id, exc_info=True)
            fence(db)
            _decide_library(db, generation_id, "post_unavailable")
            return _in_library_instead(db, row, path, size, fence)
        media = db.get(PostMedia, media_id)
    asset = media_library.register_media(db, media, source="ai")
    if asset is not None:
        asset.source = "ai"  # a twin already in the library is this generation's file too
        db.query(VideoGeneration).filter(VideoGeneration.id == generation_id).update(
            {"asset_id": asset.id}, synchronize_session=False)
        db.commit()
    db.refresh(row)
    if row.placed is True:
        return Landed(row.asset_id, media_id, True)
    fence(db)
    if row.replace_media_id is None:
        db.query(VideoGeneration).filter(VideoGeneration.id == generation_id).update(
            {"placed": True, "place_reason": None}, synchronize_session=False)
        db.commit()
        return Landed(row.asset_id, media_id, True)
    swapped = _swap(db, user, media_id, row.replace_media_id, generation_id)
    if swapped == "done":
        return Landed(row.asset_id, media_id, True)
    fence(db)
    asset = db.get(MediaAsset, row.asset_id) if row.asset_id is not None else None
    _decide_library(db, generation_id, "replace_gone" if swapped == "gone" else "replace_failed", asset)
    return _in_library_instead(db, row, path, size, fence)
