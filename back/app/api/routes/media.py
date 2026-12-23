"""Media API routes for managing post media uploads."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.middleware.rate_limit import limiter
from app.models.post import Post
from app.models.user import User
from app.schemas.post_media import (
    MediaAltRequest,
    MediaPictureRequest,
    MediaUploadRequest,
    PostMediaResponse,
    PresignedUploadResponse,
    ReorderMediaRequest,
)
from app.schemas.media_swap import MediaSwap
from app.models.post_media import PostMedia
from app.services.media import (
    confirm_upload,
    delete_media,
    get_post_media,
    reorder_media,
    request_upload,
)
from app.services import media_library
from app.services import media_upload_events as upload_events
from app.services.delivery_rearm import release_for_owner_edit
from app.services.posts import refuse_if_mid_publish
from app.services.adk_session import get_session
from app.services.session_edit_lease import async_session_edit_lease

router = APIRouter(prefix="/posts/{post_id}/media", tags=["Media"])
CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


async def _studio_media_edit_token(
    post_id: UUID,
    current_user: CurrentUser,
    session_id: str | None = Query(default=None),
):
    """Studio callers bind a shadow — or the draft a board post was saved as, which
    the card's Edit & Schedule edits — to their session before any media mutation."""
    if session_id is None:
        yield None
        return
    session = await get_session(current_user.id, session_id)
    if not session or not any(
        str(post_id) in (p.get("db_post_id"), p.get("saved_draft_id"))
        for p in list(session.state.get("posts") or []) + list(session.state.get("archived_posts") or [])
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session post not found")
    async with async_session_edit_lease(current_user.id, session_id) as token:
        yield token


StudioMediaEditToken = Annotated[str | None, Depends(_studio_media_edit_token)]


def _refuse_if_media_mid_publish(db: Session, user_id: UUID, media_id: UUID) -> None:
    """409 when the post THIS media hangs on has a delivery in flight.

    The media's OWN post, never the one in the path: the media services resolve
    by media id alone, so guarding on the path id would let a mismatched URL walk
    straight past the guard. A missing / unowned id resolves to nothing and falls
    through to the service's own 404.
    """
    owning_post_id = _owning_post_id(db, user_id, media_id)
    if owning_post_id is not None:
        refuse_if_mid_publish(db, [owning_post_id], user_id)


def _owning_post_id(db: Session, user_id: UUID, media_id: UUID) -> UUID | None:
    return (
        db.query(PostMedia.post_id)
        .filter(PostMedia.id == media_id, PostMedia.user_id == user_id)
        .scalar()
    )


def _release_media_post(db: Session, user_id: UUID, media_id: UUID) -> None:
    """The owner changed this post's media in the web app: its MCP-frozen
    deliveries send the draft as it now stands, not a snapshot naming media
    that may be gone. The service's commit commits it."""
    owning_post_id = _owning_post_id(db, user_id, media_id)
    if owning_post_id is not None:
        release_for_owner_edit(db, user_id=user_id, post_id=owning_post_id)


def _media_to_response(media) -> PostMediaResponse:
    return PostMediaResponse(
        id=media.id,
        public_url=media.public_url,
        media_type=media.media_type,
        mime_type=media.mime_type,
        file_size=media.file_size,
        file_name=media.file_name,
        status=media.status,
        position=media.position,
        uploaded_at=media.uploaded_at,
        expires_at=media.expires_at,
        duration_seconds=media.duration_seconds,
        width=media.width,
        height=media.height,
        frame_rate=media.frame_rate,
        alt_text=media.alt_text,
        asset_id=media.asset_id,
        removed_reason=media.removed_reason,
    )


@router.post("/upload", response_model=PresignedUploadResponse)
# A presigned PUT URL cannot be size-bound at the R2 edge (botocore signs only
# host + content-type; ContentLength in Params is silently dropped), so the
# control on "presign, PUT gigabytes, never confirm" is how many URLs one
# account can mint. 60/minute is far above any real upload flow — the UI caps a
# post at 4 attachments — and turns unlimited orphaned blobs into a bounded
# trickle that the hourly `cleanup_media` sweep reclaims.
# The decorator MUST stay BELOW @router.post or slowapi silently no-ops it.
@limiter.limit("60/minute")
def upload_media(
    request: Request,
    post_id: UUID,
    data: MediaUploadRequest,
    current_user: CurrentUser,
    db: DbSession,
    edit_lease_token: StudioMediaEditToken,
) -> PresignedUploadResponse:
    """Request a presigned URL to upload media directly to R2."""
    # A dispatched publisher reads this post's media set; a new attachment
    # arriving mid-flight either publishes unreviewed or fails the task on an
    # id that did not exist when the snapshot was taken.
    try:
        refuse_if_mid_publish(db, [post_id], current_user.id)
        result = request_upload(
            db, current_user, post_id, data.file_name, data.mime_type, data.file_size, content_md5=data.content_md5,
            segment_id=data.segment_id, unplaced=data.unplaced,
        )
    except Exception as exc:
        upload_events.requested(
            user_id=current_user.id, surface=upload_events.SURFACE_POST, mime_type=data.mime_type,
            size_bytes=data.file_size, outcome=upload_events.OUTCOME_REFUSED, refusal=exc,
        )
        raise
    upload_events.requested(
        user_id=current_user.id, surface=upload_events.SURFACE_POST, mime_type=data.mime_type,
        size_bytes=data.file_size, outcome=upload_events.OUTCOME_PRESIGNED, upload_id=result["media_id"],
    )
    return PresignedUploadResponse(**result)


@router.post("/{media_id}/confirm", response_model=PostMediaResponse)
# Sync on purpose: `confirm_upload` does a blocking boto3 `head_object` against R2
# (botocore defaults to 60s connect/read, with retries) plus a commit. As `async def`
# that whole round-trip ran on the event loop of a single uvicorn worker and stalled
# every other request with it; as a plain `def` FastAPI runs it in the threadpool.
def confirm_media_upload(
    post_id: UUID,
    media_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> PostMediaResponse:
    """Confirm that a media file was uploaded to R2."""
    # A row presigned before the dispatch and confirmed during it changes the
    # post's media set exactly as a fresh upload would: `get_post_media` skips
    # 'pending' rows, so the confirm is the moment the file joins what the
    # publisher reads. The pending row and its object survive the refusal and are
    # reclaimed by the hourly `cleanup_media` sweep if the user never retries.
    try:
        _refuse_if_media_mid_publish(db, current_user.id, media_id)
        _release_media_post(db, current_user.id, media_id)
        media = confirm_upload(db, current_user.id, media_id)
    except Exception as exc:
        _capture_confirm_failure(db, current_user.id, media_id, exc)
        raise
    upload_events.confirmed(
        user_id=current_user.id, surface=upload_events.SURFACE_POST, upload_id=media_id,
        outcome=upload_events.OUTCOME_OK, row=media,
    )
    # Into the user's library (copy-on-attach); never fails the upload.
    media_library.register_media(db, media)
    db.refresh(media)
    return _media_to_response(media)


def _capture_confirm_failure(db: Session, user_id: UUID, media_id: UUID, exc: Exception) -> None:
    """``media_upload_confirmed`` failed — unless the row is already uploaded:
    that is a replayed confirm (422 ``not_pending``), already counted ok."""
    row = upload_events.attempt_row(db, PostMedia, media_id, user_id)
    if row is not None and row.status == "uploaded":
        return
    upload_events.confirmed(
        user_id=user_id, surface=upload_events.SURFACE_POST, upload_id=media_id,
        outcome=upload_events.OUTCOME_FAILED, row=row, failure=exc,
    )


@router.get("", response_model=list[PostMediaResponse])
def list_post_media(
    post_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> list[PostMediaResponse]:
    """Get all media for a post."""
    post = db.query(Post).filter(Post.id == post_id, Post.user_id == current_user.id).first()
    if not post:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")
    media_list = get_post_media(db, post_id)
    return [_media_to_response(m) for m in media_list]


@router.delete("/{media_id}", status_code=status.HTTP_204_NO_CONTENT)
# Sync for the same reason as the confirm above — `delete_media` calls a blocking
# `delete_object` on R2.
def delete_post_media_item(
    post_id: UUID,
    media_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
    edit_lease_token: StudioMediaEditToken,
) -> None:
    """Delete a media item."""
    _refuse_if_media_mid_publish(db, current_user.id, media_id)
    if edit_lease_token and not db.query(PostMedia.id).filter(
        PostMedia.id == media_id, PostMedia.post_id == post_id,
        PostMedia.user_id == current_user.id,
    ).first():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media not found")
    _release_media_post(db, current_user.id, media_id)
    delete_media(db, current_user.id, media_id)


@router.put("/reorder", response_model=list[PostMediaResponse])
def reorder_post_media(
    post_id: UUID,
    data: ReorderMediaRequest,
    current_user: CurrentUser,
    db: DbSession,
    edit_lease_token: StudioMediaEditToken,
) -> list[PostMediaResponse]:
    """Reorder media items for a post."""
    # Reordering part-1 media changes which image the publisher posts first, so
    # it waits a delivery out like any other edit. The path `post_id` IS the
    # owning post here — `reorder_media` verifies ownership of it and only ever
    # touches rows with that `post_id` — so no media lookup is needed.
    refuse_if_mid_publish(db, [post_id], current_user.id)
    release_for_owner_edit(db, user_id=current_user.id, post_id=post_id)
    media_list = reorder_media(db, current_user.id, post_id, data.media_ids)
    return [_media_to_response(m) for m in media_list]


@router.put("/{media_id}/picture", response_model=PostMediaResponse)
def change_post_media_picture(
    post_id: UUID,
    media_id: UUID,
    data: MediaPictureRequest,
    current_user: CurrentUser,
    db: DbSession,
    edit_lease_token: StudioMediaEditToken,
) -> PostMediaResponse:
    """The image shows another library image at once (Put on a background on a chat card); its place,
    its part and its alt text stay. The composer sends the same change with its save (``media_swaps``)."""
    from app.services.posts.locking import lock_post
    from app.services.posts.media_swap import apply_swaps

    _refuse_if_media_mid_publish(db, current_user.id, media_id)
    release_for_owner_edit(db, user_id=current_user.id, post_id=post_id)
    if not lock_post(db, current_user.id, post_id) or (post := db.get(Post, post_id)) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")
    apply_swaps(db, current_user, post, [MediaSwap(media_id=media_id, asset_id=data.asset_id)])
    db.commit()
    media = db.get(PostMedia, media_id)
    db.refresh(media)
    return _media_to_response(media)


@router.patch("/{media_id}", response_model=PostMediaResponse)
def update_post_media_alt(
    post_id: UUID,
    media_id: UUID,
    data: MediaAltRequest,
    current_user: CurrentUser,
    db: DbSession,
    edit_lease_token: StudioMediaEditToken,
) -> PostMediaResponse:
    """Set or clear one attachment's alt text."""
    from app.services.posts.media_locking import owned_media

    _refuse_if_media_mid_publish(db, current_user.id, media_id)
    media = owned_media(db, current_user.id, media_id)
    if media is None or media.post_id != post_id or media.status != "uploaded":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media not found")
    # The alt is part of what goes out: an MCP-frozen delivery sends the post
    # as it now stands, like any other media edit.
    release_for_owner_edit(db, user_id=current_user.id, post_id=post_id)
    media_library.set_alt_text(db, media, data.alt_text)
    db.commit()
    db.refresh(media)
    return _media_to_response(media)
