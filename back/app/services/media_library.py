"""User-owned gallery assets and reusable references from posts and chats.

A per-owner lock serializes quota reservations and asset writes. After successful
confirmation a post points at the canonical gallery object; its upload object
is reclaimed after commit. User-initiated saves pin a file against normal expiry."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Literal, Optional
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy import and_, or_, select, text
from sqlalchemy.orm import Session

from app.config import settings
from app.models.chat_attachment import ChatAttachment
from app.models.scheduled_post import ScheduledPost
from app.models.publish_task import PublishTask
from app.models.media_asset import MediaAsset, MediaObjectRetirement
from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.user import User
from app.services import plan_limits, r2_storage
from app.services.element_files import elements_using
from app.services.skill_covers import skills_using
from app.services.coded_http_error import CodedHTTPException
from app.services.media_image_size import stored_image_size
from app.services.media_library_folders import folder_sort_order, require_folder
from app.services.media_types import extension_for, renamed_file

logger = logging.getLogger(__name__)

#: Every network takes 1000 characters of alt (X and Threads cap there; the
#: registry's ``MediaRules.alt_text_max`` holds each network's own number).
ALT_TEXT_MAX = 1000
LIBRARY_PAGE_MAX = 60
#: Files one bulk delete takes (``POST /api/media-library/delete``).
BULK_DELETE_MAX = 100
#: How a file arrived (``MediaAsset.source``): a Media-page upload, a composer post file,
#: a Postory Agent chat photo, an AI image, an MCP or REST v1 file, a chat connector's file.
SOURCES = ("upload", "post", "chat", "ai", "api", "connector")
Source = Literal["upload", "post", "chat", "ai", "api", "connector"]


def clean_alt(value: Optional[str]) -> Optional[str]:
    """Stored form of an alt text: trimmed, empty → None. The boundary (the
    request model's ``max_length``) refuses one over ``ALT_TEXT_MAX``."""
    if value is None:
        return None
    value = value.strip()
    if len(value) > ALT_TEXT_MAX:
        raise ValueError(f"alt text over {ALT_TEXT_MAX} characters")
    return value or None


def _fill_asset_alt(asset: Optional[MediaAsset], alt_text: Optional[str]) -> None:
    """A post's alt becomes its library file's only while the file has none:
    the file's own alt (``set_asset_alt``) is what every new attachment starts
    with, and one post's caption never overwrites it."""
    if asset is not None and asset.deleted_at is None and alt_text and not asset.alt_text:
        asset.alt_text = alt_text


def set_alt_text(db: Session, media: PostMedia, alt_text: Optional[str]) -> None:
    """Set one attachment's alt (and its library file's, while that has
    none). The caller commits."""
    from app.services import post_generation_receipts as receipts

    change = receipts.begin(db, media.post_id)
    media.alt_text = clean_alt(alt_text)
    receipts.end(db, change)
    if media.asset_id is not None:
        _fill_asset_alt(db.get(MediaAsset, media.asset_id), media.alt_text)


# ─── room ───────────────────────────────────────────────────────────────────


def _live(db: Session, user_id: UUID):
    return db.query(MediaAsset).filter(
        MediaAsset.user_id == user_id, MediaAsset.deleted_at.is_(None), MediaAsset.status == "uploaded",
    )


def storage_key_matches(key):
    """SQL predicate for original bytes or a verified rendition owned by MediaAsset."""
    rendition = select(MediaObjectRetirement.r2_key).where(
        MediaObjectRetirement.legacy_asset_id == MediaAsset.id,
        MediaObjectRetirement.r2_key == key,
        MediaObjectRetirement.r2_key == MediaAsset.r2_key + ".chat-safe-" + MediaObjectRetirement.verified_sha256,
    ).correlate_except(MediaObjectRetirement).exists()
    return or_(MediaAsset.r2_key == key, MediaAsset.r2_key + ".chat-safe" == key, rendition)


def asset_for_storage_key(db: Session, user_id: UUID, key: str) -> MediaAsset | None:
    return _live(db, user_id).filter(storage_key_matches(key)).one_or_none()


def library_usage(db: Session, user: User) -> dict:
    """What the library holds against its room. ``files`` and ``bytes`` count
    confirmed files and pending direct-upload reservations; ``max_bytes`` is
    None when the user is not limited (enforcement off)."""
    files, used = plan_limits.library_used(db, user.id)
    cap = plan_limits.library_bytes_limit(db, user)
    return {
        "files": files,
        "bytes": used,
        "max_bytes": cap,
        "over_limit": cap is not None and used > cap,
    }


def _lock_library(db: Session, user_id: UUID) -> None:
    """Serialise room checks for one user until the transaction ends."""
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"media_library:{user_id}"})


def _public_url(key: str) -> str:
    return f"{settings.r2_public_url}/{key}" if settings.r2_public_url else ""


def content_etag(head: Optional[dict]) -> Optional[str]:
    """An object's ETag from ``r2_storage.head_object``, quotes stripped."""
    tag = str((head or {}).get("ETag") or "").strip('"')
    return tag or None


#: A file's identity for dedup: its MD5 (R2's ETag of a single-part object) and size.
Identity = tuple[Optional[str], Optional[int]]


def find_duplicate(
    db: Session, user_id: UUID, etag: Optional[str], size: int, *, exclude: Optional[UUID] = None,
    original: Optional[Identity] = None,
) -> Optional[MediaAsset]:
    """The user's confirmed file with the same bytes (ETag and size), if any.
    ``original`` is the file the user picked when the bytes offered differ from
    it (a re-encoded chat photo, a downsized image); every identity offered is
    matched against both what a file stores and what it was picked as
    (``original_etag``). A file uploaded in parts has a part-size-dependent
    ETag, so its twin may go unnoticed and be stored again — never the other
    way round."""
    offered = [(tag, length) for tag, length in ((etag, size), original or (None, None)) if tag and length]
    if not offered:
        return None
    query = _live(db, user_id).filter(or_(*(
        or_(
            and_(MediaAsset.content_etag == tag, MediaAsset.file_size == length),
            and_(MediaAsset.original_etag == tag, MediaAsset.original_size == length),
        )
        for tag, length in offered
    )))
    if exclude is not None:
        query = query.filter(MediaAsset.id != exclude)
    return query.order_by(MediaAsset.created_at, MediaAsset.id).first()


# ─── into the library ───────────────────────────────────────────────────────


def default_folder_id(db: Session, user: User) -> Optional[UUID]:
    """The folder a new file that arrives on its own lands in (Media settings),
    while it is still the user's; None: General."""
    folder_id = user.media_default_folder_id
    if folder_id is None:
        return None
    from app.models.media_folder import MediaFolder

    owned = db.scalar(select(MediaFolder.id).where(MediaFolder.id == folder_id, MediaFolder.user_id == user.id))
    return owned


def copy_into_library(
    db: Session, user: User, *, source_key: str, file_size: int, media_type: str, mime_type: str,
    file_name: str, width: Optional[int] = None, height: Optional[int] = None,
    duration_seconds: Optional[float] = None, frame_rate: Optional[float] = None,
    alt_text: Optional[str] = None, explicit: bool = True, original: Optional[Identity] = None,
    source: Source = "post",
) -> tuple[MediaAsset, bool]:
    """Copy one stored object into the library: ``(asset, duplicate)``. A file
    already there (same bytes, or the same ``original`` the user picked) is
    that file, taking no room, keeping its first ``source``; else the object
    is copied, or ``LimitExceeded`` (``media_library_full``) or the storage
    error raises. A new file that arrived on its own (not ``explicit``) lands
    in the user's default folder. An image with no size given gets it from its
    header. Flushes under the library lock; the caller commits."""
    _lock_library(db, user.id)
    etag = content_etag(r2_storage.head_object(source_key))
    now = datetime.now(timezone.utc)
    twin = find_duplicate(db, user.id, etag, file_size, original=original)
    if twin is not None:
        if explicit:
            twin.keep_in_library = True
        twin.last_used_at = now
        _fill_asset_alt(twin, alt_text)
        return twin, True
    plan_limits.check_library_room(db, user, file_size, explicit=explicit)
    if media_type == "image" and not width:
        width, height = stored_image_size(source_key, file_size) or (None, None)
    picked_etag, picked_size = original or (None, None)
    asset_id = uuid4()
    key = f"{user.id}/library/{asset_id}.{extension_for(mime_type)}"
    # A browser's own upload is counted at the size it was checked at, never at what it was written to since.
    if source_key.startswith(r2_storage.STAGING_PREFIX):
        r2_storage.copy_object(source_key, key, at_most=file_size)
    else:
        r2_storage.copy_object(source_key, key)
    asset = MediaAsset(
        id=asset_id, user_id=user.id, r2_key=key, public_url=_public_url(key), media_type=media_type,
        mime_type=mime_type, file_size=file_size, file_name=file_name, width=width, height=height,
        duration_seconds=duration_seconds, frame_rate=frame_rate, alt_text=alt_text,
        keep_in_library=explicit, content_etag=etag, last_used_at=now, original_etag=picked_etag, original_size=picked_size,
        source=source, folder_id=None if explicit else default_folder_id(db, user),
    )
    db.add(asset)
    db.flush()
    return asset, False


def link_post_file(
    db: Session, user: User, media: PostMedia, *, explicit: bool, original: Optional[Identity] = None,
    source: Source = "post",
) -> tuple[MediaAsset, bool]:
    """Publish one gallery reference. Release the old private object only after commit."""
    from app.services.media_types import is_library_key
    from app.services.posts.parts import delete_r2_objects_after_commit

    stored = media.r2_key
    if media.asset_id:
        asset = _live(db, user.id).filter(MediaAsset.id == media.asset_id).with_for_update().first()
        if asset is not None and stored == asset.r2_key:
            if explicit:
                asset.keep_in_library = True
            return asset, False
    asset, duplicate = copy_into_library(
        db, user, source_key=stored, file_size=media.file_size, media_type=media.media_type,
        mime_type=media.mime_type, file_name=media.file_name, width=media.width, height=media.height,
        duration_seconds=media.duration_seconds, frame_rate=media.frame_rate, alt_text=media.alt_text,
        explicit=explicit, original=original, source=source,
    )
    media.asset_id, media.r2_key, media.public_url = asset.id, asset.r2_key, asset.public_url
    if stored != asset.r2_key and not is_library_key(stored):
        delete_r2_objects_after_commit(db, [stored])
    return asset, duplicate


def register_media(
    db: Session, media: Optional[PostMedia], *, original: Optional[Identity] = None, source: Source = "post",
) -> Optional[MediaAsset]:
    if media is None or media.status != "uploaded":
        return None
    asset, _ = link_post_file(db, db.get(User, media.user_id), media, explicit=False, original=original, source=source)
    if original and not asset.original_etag:
        asset.original_etag, asset.original_size = original
    db.commit()
    return asset


def save_to_library(db: Session, user: User, media_id: UUID) -> tuple[MediaAsset, bool]:
    """The explicit form, for any type: put one of the user's attachments in
    the library — ``(asset, duplicate)`` — refusing with ``media_library_full``.
    Idempotent on an attachment already there."""
    media = (
        db.query(PostMedia)
        .filter(PostMedia.id == media_id, PostMedia.user_id == user.id, PostMedia.status == "uploaded")
        .first()
    )
    if media is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media not found")
    result = link_post_file(db, user, media, explicit=True)
    db.commit()
    return result


# ─── read and delete ────────────────────────────────────────────────────────


def _posts_using(db: Session, asset_ids: list[UUID], *, board: bool = False) -> dict[UUID, list[str]]:
    """The posts holding a copy of each file, sorted. An attachment the retention
    sweep removed is no use. A chat board's post (``session_shadow``) counts only
    with ``board``: a delete takes the file off its card in the chat's Posts tab,
    so the delete's question names it (Delete everywhere left a board
    card "Media expired" unasked); the library's usage counts and links leave it
    out (it has no Calendar post to open)."""
    if not asset_ids:
        return {}
    filters = [PostMedia.asset_id.in_(asset_ids), PostMedia.status != "removed"]
    if not board:
        filters.append(Post.status != "session_shadow")
    rows = (
        db.query(PostMedia.asset_id, PostMedia.post_id)
        .join(Post, Post.id == PostMedia.post_id)
        .filter(*filters)
        .distinct()
        .order_by(PostMedia.asset_id, PostMedia.post_id)
        .all()
    )
    used: dict[UUID, list[str]] = {}
    for asset_id, post_id in rows:
        used.setdefault(asset_id, []).append(str(post_id))
    return used


def usage_counts(db: Session, asset_ids: list[UUID]) -> dict[UUID, int]:
    """How many posts hold a copy of each file (``_posts_using``'s rules)."""
    return {asset_id: len(posts) for asset_id, posts in _posts_using(db, asset_ids).items()}


def list_assets(
    db: Session, user: User, *, q: Optional[str], limit: int, offset: int,
    folder: UUID | Literal["root"] | None = None, media_type: Optional[str] = None,
    used_in: Optional[list[str]] = None, account_ids: Optional[list[UUID]] = None,
    sources: Optional[list[str]] = None, sort: str = "newest", with_posts: bool = False,
    session_id: Optional[str] = None,
) -> dict:
    """Newest first (or ``sort``), optionally scoped to a folder or the unfiled
    library root and narrowed by the filters (``media_library_list``). Inside
    a folder, newest is the folder's manual order. ``with_posts``: each file's
    first posts in ``posts`` (one batch for the page). ``session_id``: only the files that chat's image and video
    generations made, never a library file the user attached to it (the post editor's Create image / Create video
    shows them to add to the post)."""
    from app.services import media_library_list as listing
    from app.models.image_generation import ImageGeneration
    from app.models.video_generation import VideoGeneration

    query = _live(db, user.id)
    if session_id:
        images = db.query(ImageGeneration.asset_id).filter(
            ImageGeneration.user_id == user.id, ImageGeneration.session_id == session_id,
            ImageGeneration.asset_id.isnot(None),
        )
        videos = db.query(VideoGeneration.asset_id).filter(
            VideoGeneration.user_id == user.id, VideoGeneration.session_id == session_id,
            VideoGeneration.asset_id.isnot(None),
        )
        query = query.filter(MediaAsset.id.in_(images.union(videos).subquery().select()))
    if folder == "root":
        query = query.filter(MediaAsset.folder_id.is_(None))
    elif folder is not None:
        require_folder(db, user.id, folder)
        query = query.filter(MediaAsset.folder_id == folder)
    if q and q.strip():
        needle = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.filter(MediaAsset.file_name.ilike(f"%{needle}%", escape="\\"))
    query = listing.apply_filters(
        db, query, user.id, media_type=media_type, used_in=used_in, account_ids=account_ids, sources=sources,
    )
    total = query.count()
    order = listing.order_by(sort, folder_sort_order(MediaAsset) if folder is not None else None)
    rows = (
        query.order_by(*order)
        .offset(offset)
        .limit(min(limit, LIBRARY_PAGE_MAX))
        .all()
    )
    used = usage_counts(db, [r.id for r in rows])
    return {
        "items": [(row, used.get(row.id, 0)) for row in rows],
        "posts": listing.posts_of(db, user.id, [r.id for r in rows]) if with_posts else {},
        "total": total,
        "usage": library_usage(db, user),
    }


def owned_asset(db: Session, user_id: UUID, asset_id: UUID, *, lock: bool = False) -> MediaAsset:
    """The caller's live library file (404 otherwise). ``lock``: read fresh under the library's lock and the
    file's row lock, held to the transaction's end, so a change of its keep serialises with a cleanup's
    decision to delete it (``generation_media._drop_asset``)."""
    query = _live(db, user_id).filter(MediaAsset.id == asset_id)
    if lock:
        _lock_library(db, user_id)
        query = query.with_for_update().populate_existing()
    asset = query.first()
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media not found")
    return asset


def set_asset_alt(db: Session, user_id: UUID, asset_id: UUID, alt_text: Optional[str]) -> MediaAsset:
    """Set or clear a library file's own alt: what a new attachment starts
    with. Posts already holding a copy keep theirs."""
    asset = owned_asset(db, user_id, asset_id)
    asset.alt_text = clean_alt(alt_text)
    db.commit()
    db.refresh(asset)
    return asset


def rename_asset(db: Session, user_id: UUID, asset_id: UUID, name: str) -> MediaAsset:
    """Give a library file a new name, its extension kept (``media_types.renamed_file``): what the library shows,
    searches and downloads it under. Posts already holding a copy keep theirs. The caller commits."""
    asset = owned_asset(db, user_id, asset_id)
    try:
        asset.file_name = renamed_file(asset.file_name, name)
    except ValueError as exc:
        raise CodedHTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Enter a file name.", code="media_name_required",
        ) from exc
    return asset


def require_unused(db: Session, asset_id: UUID) -> None:
    """409 ``asset_in_use`` (its ``post_ids``, ``elements``, ``skills``) when a post, element or skill
    uses the file: deleting it would take it from them too, which the user confirms first (``force``)."""
    post_ids = _posts_using(db, [asset_id], board=True).get(asset_id, [])
    elements = elements_using(db, [asset_id]).get(asset_id, [])
    skills = skills_using(db, [asset_id]).get(asset_id, [])
    if post_ids or elements or skills:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "asset_in_use",
                "message": "Deleting this file removes it from the posts, elements and skills that use it.",
                "post_ids": post_ids,
                "elements": elements,
                "skills": skills,
            },
        )


def delete_asset(db: Session, user_id: UUID, asset_id: UUID, *, force: bool = False, pending_only: bool = False) -> None:
    """Remove a library file after the user confirms its attachment impact. A storage
    refusal keeps the file live and answers 503 ``media_delete_failed``: the
    row is never marked gone while its object stays."""
    _lock_library(db, user_id)
    # A failed/cancelled direct upload can release its hidden reservation too.
    # Attach still goes through owned_asset, which accepts confirmed files only.
    asset = db.query(MediaAsset).filter(
        MediaAsset.id == asset_id, MediaAsset.user_id == user_id, MediaAsset.deleted_at.is_(None),
    ).with_for_update().first()
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media not found")
    if pending_only and asset.status != "pending":
        return  # A confirm response may have been lost: never cancel a completed upload.
    if not force:
        require_unused(db, asset.id)
    if asset.multipart_id:
        r2_storage.abort_multipart(asset.r2_key, asset.multipart_id)
    if r2_storage.delete_objects([asset.r2_key]):
        db.rollback()
        raise CodedHTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Couldn't delete the file. Try again in a moment.",
            code="media_delete_failed",
        )
    asset.deleted_at = datetime.now(timezone.utc)
    _unlink_attachments(db, [asset.id])
    db.commit()


def _unlink_attachments(db: Session, asset_ids: list[UUID], reason: str | None = None) -> None:
    """Retire references (what was read of a video with them) and pause their queued deliveries; keep published
    evidence intact."""
    if not asset_ids:
        return
    from app.services.publish_failure_codes import MEDIA_UNAVAILABLE
    from app.services.posts.parts import delete_r2_objects_after_commit
    from app.services.media_types import is_library_key
    from app.services.videos.notes import forget

    forget(db, asset_ids)
    posts = db.query(PostMedia).filter(PostMedia.asset_id.in_(asset_ids), PostMedia.status != "removed").all()
    chats = db.query(ChatAttachment).filter(ChatAttachment.source_asset_id.in_(asset_ids),
                                            ChatAttachment.status == "uploaded").all()
    # Legacy independent copies remain usable until the migration links their actual bytes.
    affected = {m.post_id for m in posts if is_library_key(m.r2_key)}
    for media in posts:
        if is_library_key(media.r2_key):
            media.status, media.public_url, media.removed_reason = "removed", "", reason
        media.asset_id = None
    originals = dict(db.query(MediaAsset.id, MediaAsset.r2_key).filter(MediaAsset.id.in_(asset_ids)).all())
    renditions = _rendition_keys(db, originals)
    private_photos = [photo.r2_key for photo in chats if not is_library_key(photo.r2_key)]
    delete_r2_objects_after_commit(db, [*renditions, *private_photos])
    for photo in chats:
        photo.status, photo.public_url = "removed", ""
        photo.expires_at = datetime.now(timezone.utc)
    for model in (ScheduledPost, PublishTask):
        db.query(model).filter(model.post_id.in_(affected), model.status.in_(["pending", "reminded"])).update({
            model.status: "failed", model.failure_code: MEDIA_UNAVAILABLE,
            model.last_error: "Replace the missing media before publishing.",
        }, synchronize_session=False)


def delete_assets(
    db: Session, user_id: UUID, asset_ids: list[UUID], *, force: bool = False, reason: str | None = None,
) -> dict:
    """Delete up to ``BULK_DELETE_MAX`` files in one go, each judged alone:
    ``deleted``, ``in_use`` (``{id, post_ids, elements, skills}``, kept unless ``force``),
    ``failed`` (storage refused it; the file stays live) and ``not_found`` (no
    live file of this user has that id — another user's, unknown or already
    deleted; the single ``DELETE`` answers 404 for it). ``reason`` marks the
    post attachments that lose their file (``PostMedia.removed_reason``)."""
    _lock_library(db, user_id)
    ids = list(dict.fromkeys(asset_ids))
    found = {
        asset.id: asset
        for asset in db.query(MediaAsset)
        .filter(MediaAsset.user_id == user_id, MediaAsset.id.in_(ids), MediaAsset.deleted_at.is_(None))
        .order_by(MediaAsset.id)
        .with_for_update()
        .all()
    }
    posts = {} if force else _posts_using(db, list(found), board=True)
    elements = {} if force else elements_using(db, list(found))
    skills = {} if force else skills_using(db, list(found))
    using = posts.keys() | elements.keys() | skills.keys()
    targets = [found[i] for i in ids if i in found and i not in using]
    refused = set(r2_storage.delete_objects([asset.r2_key for asset in targets]))
    now = datetime.now(timezone.utc)
    removed = [asset for asset in targets if asset.r2_key not in refused]
    for asset in removed:
        asset.deleted_at = now
    _unlink_attachments(db, [asset.id for asset in removed], reason)
    db.commit()
    failed = {asset.id for asset in targets if asset.r2_key in refused}
    return {
        "deleted": [i for i in ids if i in found and i not in using and i not in failed],
        "in_use": [{"id": i, "post_ids": posts.get(i, []), "elements": elements.get(i, []),
                    "skills": skills.get(i, [])}
                   for i in ids if i in using],
        "failed": [i for i in ids if i in failed],
        "not_found": [i for i in ids if i not in found],
    }


def _rendition_keys(db: Session, originals: dict[UUID, str]) -> list[str]:
    from app.models.media_asset import MediaObjectRetirement

    if not originals:
        return []
    keys = {key + ".chat-safe" for key in originals.values()}
    tracked = db.query(MediaObjectRetirement.legacy_asset_id, MediaObjectRetirement.r2_key).filter(
        MediaObjectRetirement.legacy_asset_id.in_(originals),
    )
    keys.update(key for asset_id, key in tracked if key.startswith(originals[asset_id] + ".chat-safe-"))
    return list(keys)


def asset_r2_keys(db: Session, user_id: UUID) -> list[str]:
    """Every library object of a user still stored (account erasure)."""
    originals = dict(db.query(MediaAsset.id, MediaAsset.r2_key).filter(
        MediaAsset.user_id == user_id, MediaAsset.deleted_at.is_(None),
    ).all())
    return list(originals.values()) + _rendition_keys(db, originals)
