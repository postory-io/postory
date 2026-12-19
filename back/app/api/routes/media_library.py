"""The user's media library: list, save, delete, attach.

Login session only. Thin handlers over ``services/media_library.py``, which
says why a library file and a post's attachment are always separate objects.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.api.routes.media import StudioMediaEditToken, _media_to_response
from app.database import get_db
from app.middleware.rate_limit import limiter
from app.models.media_asset import MediaAsset
from app.models.media_folder import MediaFolder
from app.models.user import User
from app.schemas.media_library import (
    AttachFromLibraryRequest,
    BulkDeleteRequest,
    BulkDeleteResponse,
    CreateMediaFolderRequest,
    LibraryAssetUpdateRequest,
    MediaAssetAi,
    MediaAssetAiDetail,
    MediaAssetDetail,
    MediaAssetElement,
    MediaAssetResponse,
    MediaFolderRef,
    MediaFolderCounts,
    MediaFolderResponse,
    MediaLibraryPage,
    MediaLibraryUsage,
    LibraryUploadRequest,
    LibraryUploadResponse,
    LibraryVideoFrameRequest,
    MultipartUploadParts,
    MediaAssetPost,
    MediaImpact,
    MediaLibrarySettings,
    MediaLibrarySettingsUpdate,
    MediaRetention,
    MediaRetentionUpdate,
    MoveMediaAssetsRequest,
    RenameMediaFolderRequest,
    ReorderMediaAssetsRequest,
    SaveToLibraryRequest,
)
from app.schemas.post_media import PostMediaResponse
from app.services import media_library as service
from app.services import media_library_list as listing
from app.services import element_files, media_ai_inputs, media_retention, media_library_attach
from app.services import media_library_folders as folders
from app.services import media_upload_events as upload_events
from app.services import video_frames
from app.services import media_library_uploads as uploads
from app.services.delivery_rearm import release_for_owner_edit
from app.services.posts import refuse_if_mid_publish

router = APIRouter(tags=["Media"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


def _asset_response(
    asset: MediaAsset, used_in_posts: int = 0, *, duplicate: bool = False, auto_delete_at: Optional[datetime] = None,
    posts: Optional[list[dict]] = None, ai: Optional[dict] = None,
) -> MediaAssetResponse:
    return MediaAssetResponse(
        id=asset.id,
        url=asset.public_url,
        media_type=asset.media_type,
        mime_type=asset.mime_type,
        file_size=asset.file_size,
        file_name=asset.file_name,
        folder_id=asset.folder_id,
        width=asset.width,
        height=asset.height,
        duration_seconds=asset.duration_seconds,
        alt_text=asset.alt_text,
        created_at=asset.created_at,
        last_used_at=asset.last_used_at,
        used_in_posts=used_in_posts,
        posts=[MediaAssetPost(**post) for post in posts or []],
        source=asset.source,
        duplicate=duplicate,
        keep_in_library=asset.keep_in_library,
        auto_delete_at=auto_delete_at,
        ai=MediaAssetAi(model_id=ai["model_id"], model_name=ai["model_name"]) if ai else None,
    )


def _counted(db: Session, asset: MediaAsset, *, duplicate: bool = False) -> MediaAssetResponse:
    """One file with the number of posts holding it, its cleanup date and its AI model."""
    used = service.usage_counts(db, [asset.id]).get(asset.id, 0)
    owner = db.get(User, asset.user_id)
    deletes = media_retention.auto_delete_dates(db, owner, [asset.id]).get(asset.id) if owner else None
    ai = listing.ai_of(db, asset.user_id, [asset.id]).get(asset.id)
    return _asset_response(asset, used, duplicate=duplicate, auto_delete_at=deletes, ai=ai)


@router.get("/media-library", response_model=MediaLibraryPage)
def list_media_library(
    current_user: CurrentUser,
    db: DbSession,
    q: Annotated[Optional[str], Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=service.LIBRARY_PAGE_MAX)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    folder: Annotated[UUID | Literal["root"] | None, Query(description="Folder id or 'root' for unfiled assets. Omit to list all assets.")] = None,
    type: Annotated[Optional[Literal["image", "video", "audio"]], Query(description="Images, videos or audio only.")] = None,
    used_in: Annotated[
        Optional[list[Literal["draft", "scheduled", "published", "unused"]]],
        Query(description="Files on a post of this status, or in no post; repeat for any of several."),
    ] = None,
    account_id: Annotated[
        Optional[list[UUID]], Query(description="Files on a post of this connected account; repeat for any of several.")
    ] = None,
    source: Annotated[
        Optional[list[Literal["upload", "post", "chat", "ai", "api", "connector"]]],
        Query(description="How the file arrived; repeat for any of several."),
    ] = None,
    sort: Annotated[
        Literal["newest", "oldest", "recently_used", "largest", "name"],
        Query(description="Newest is a folder's manual order inside a folder."),
    ] = "newest",
    session_id: Annotated[
        Optional[str], Query(max_length=128, description="Only the files this chat made (not ones attached to it).")
    ] = None,
) -> MediaLibraryPage:
    """The library, newest first (or ``sort``); ``q`` filters by file name, the
    other filters combine (several values of one: any of them). Each file
    carries up to 10 of the posts it is on and, an AI image, its model (``ai``)."""
    page = service.list_assets(
        db, current_user, q=q, limit=limit, offset=offset, folder=folder, media_type=type,
        used_in=used_in, account_ids=account_id, sources=source, sort=sort, with_posts=True,
        session_id=session_id,
    )
    ids = [asset.id for asset, _ in page["items"]]
    deletes = media_retention.auto_delete_dates(db, current_user, ids)
    ai = listing.ai_of(db, current_user.id, ids)
    return MediaLibraryPage(
        items=[
            _asset_response(
                asset, used, auto_delete_at=deletes.get(asset.id), posts=page["posts"].get(asset.id),
                ai=ai.get(asset.id),
            )
            for asset, used in page["items"]
        ],
        total=page["total"],
        usage=MediaLibraryUsage(**page["usage"]),
    )


@router.get("/media-library/retention", response_model=MediaRetention)
def get_retention(current_user: CurrentUser) -> MediaRetention:
    """The media auto-delete periods (Media settings)."""
    return MediaRetention(**media_retention.Periods.of(current_user).days())


@router.get("/media-library/retention/preview", response_model=MediaImpact)
def preview_retention(
    kind: Literal["drafts", "published", "library"], days: Annotated[int, Query(ge=0, le=365)],
    current_user: CurrentUser, db: DbSession,
) -> MediaImpact:
    """What setting one period (``kind``) to ``days`` deletes now."""
    try:
        MediaRetentionUpdate.model_validate({kind: days})
    except ValidationError as exc:
        raise RequestValidationError(exc.errors()) from None
    return MediaImpact(**media_retention.preview(db, current_user, kind, days))


@router.put("/media-library/retention", response_model=MediaRetention)
def set_retention(data: MediaRetentionUpdate, current_user: CurrentUser, db: DbSession) -> MediaRetention:
    """Change the periods sent; answers all three."""
    service._lock_library(db, current_user.id)
    periods = media_retention.save(current_user, **data.model_dump(exclude_none=True))
    db.commit()
    return MediaRetention(**periods.days())


@router.get("/media-library/settings", response_model=MediaLibrarySettings)
def get_library_settings(current_user: CurrentUser, db: DbSession) -> MediaLibrarySettings:
    """Where new files from posts, chat, AI and the API land (Media settings)."""
    return MediaLibrarySettings(default_folder_id=service.default_folder_id(db, current_user))


@router.patch("/media-library/settings", response_model=MediaLibrarySettings)
def set_library_settings(
    data: MediaLibrarySettingsUpdate, current_user: CurrentUser, db: DbSession,
) -> MediaLibrarySettings:
    """Change the fields sent; a folder not the caller's answers 404 ``media_folder_not_found``."""
    if "default_folder_id" in data.model_fields_set:
        folders.require_folder(db, current_user.id, data.default_folder_id)
        current_user.media_default_folder_id = data.default_folder_id
        db.commit()
    return MediaLibrarySettings(default_folder_id=service.default_folder_id(db, current_user))


@router.post("/media-library/delete/preview", response_model=MediaImpact)
def preview_deletion(data: BulkDeleteRequest, current_user: CurrentUser, db: DbSession) -> MediaImpact:
    assets = service._live(db, current_user.id).filter(MediaAsset.id.in_(data.asset_ids)).all()
    return MediaImpact(**media_retention.impact(db, current_user.id, assets))


@router.get("/media-library/folders", response_model=list[MediaFolderResponse])
def list_media_folders(current_user: CurrentUser, db: DbSession) -> list[MediaFolderResponse]:
    """The caller's folders and their parents, independent of file pagination."""
    return [MediaFolderResponse.model_validate(folder) for folder in folders.list_folders(db, current_user.id)]


@router.get("/media-library/folders/counts", response_model=MediaFolderCounts)
def count_media_folders(current_user: CurrentUser, db: DbSession) -> MediaFolderCounts:
    """How many files General and each folder show when opened (their own, not
    their subfolders'), in one query."""
    counts = folders.folder_counts(db, current_user.id)
    root = counts.pop(None, 0)
    return MediaFolderCounts(root=root, folders=counts)


@router.post("/media-library/folders", response_model=MediaFolderResponse, status_code=status.HTTP_201_CREATED)
def create_media_folder(data: CreateMediaFolderRequest, current_user: CurrentUser, db: DbSession) -> MediaFolderResponse:
    """Create a folder at the library root or inside an owned folder."""
    return MediaFolderResponse.model_validate(
        folders.create_folder(db, current_user.id, data.parent_id, data.name),
    )


@router.patch("/media-library/folders/{folder_id}", response_model=MediaFolderResponse)
def rename_media_folder(
    folder_id: UUID, data: RenameMediaFolderRequest, current_user: CurrentUser, db: DbSession,
) -> MediaFolderResponse:
    """Rename an owned folder; a sibling of that name answers 409 ``media_folder_exists``."""
    return MediaFolderResponse.model_validate(folders.rename_folder(db, current_user.id, folder_id, data.name))


@router.delete("/media-library/folders/{folder_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_media_folder(folder_id: UUID, current_user: CurrentUser, db: DbSession) -> Response:
    """Delete an owned folder and the folders inside it. Their files are kept
    and go to the library root; no file is deleted and the room is unchanged."""
    folders.delete_folder(db, current_user.id, folder_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/media-library/move", status_code=status.HTTP_204_NO_CONTENT)
def move_media_library_assets(data: MoveMediaAssetsRequest, current_user: CurrentUser, db: DbSession) -> Response:
    """Move already uploaded assets as one operation; a null destination unfiles them."""
    folders.move_assets(db, current_user.id, data.asset_ids, data.folder_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/media-library/reorder", status_code=status.HTTP_204_NO_CONTENT)
def reorder_media_library_assets(data: ReorderMediaAssetsRequest, current_user: CurrentUser, db: DbSession) -> Response:
    """Place the caller's files before or after another file in the same folder."""
    folders.reorder_assets(db, current_user.id, data.folder_id, data.asset_ids, data.anchor_id, data.placement)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/media-library", response_model=MediaAssetResponse)
# A server-side copy of up to a video's size: bounded like an upload presign.
@limiter.limit("60/minute")
def save_media_to_library(
    request: Request, data: SaveToLibraryRequest, current_user: CurrentUser, db: DbSession,
) -> MediaAssetResponse:
    """Put an attachment (any type) in the library; 429 ``media_library_full``
    when it does not fit. A file already there answers ``duplicate``."""
    asset, duplicate = service.save_to_library(db, current_user, data.media_id)
    return _counted(db, asset, duplicate=duplicate)


@router.post("/media-library/{asset_id}/frame", response_model=MediaAssetResponse)
# Decodes a video frame (a second or two of CPU and a ranged read of storage): bounded like the chat's frame.
@limiter.limit("20/minute")
def save_library_video_frame(
    request: Request, asset_id: UUID, data: LibraryVideoFrameRequest, current_user: CurrentUser, db: DbSession,
) -> MediaAssetResponse:
    """The frame of your library video at ``at_seconds`` as a new library file beside it (Save frame, when the
    browser could not take it); the same bytes already there answer ``duplicate``. 404 ``video_not_found``; 422
    ``frame_time_out_of_range`` past the end, ``frame_unreadable``; the upload quota and the library's room as an
    upload."""
    try:
        asset, duplicate, _ = video_frames.frame_to_library(db, current_user, asset_id, data.at_seconds, source="upload")
    except video_frames.FrameRefused as exc:
        raise video_frames.http_refusal(exc) from None
    return _counted(db, asset, duplicate=duplicate)


@router.post(
    "/media-library/{asset_id}/frame/image",
    response_class=Response,
    responses={200: {"content": {"image/png": {}, "image/jpeg": {}}, "description": "The frame's image."}},
)
@limiter.limit("20/minute")
def library_video_frame_image(
    request: Request, asset_id: UUID, data: LibraryVideoFrameRequest, current_user: CurrentUser, db: DbSession,
) -> Response:
    """The frame of your library video at ``at_seconds`` as an image, saved nowhere (Save frame's Download, when the
    browser could not take it). The refusals of ``/frame``."""
    try:
        frame, name, _ = video_frames.frame_of(db, current_user.id, asset_id, data.at_seconds)
    except video_frames.FrameRefused as exc:
        raise video_frames.http_refusal(exc) from None
    file_name = video_frames.frame_file_name(name, frame).encode("ascii", "replace").decode().replace('"', "'")
    return Response(content=frame.data, media_type=frame.mime_type,
                    headers={"Content-Disposition": f'attachment; filename="{file_name}"'})


@router.post("/media-library/upload", response_model=LibraryUploadResponse)
@limiter.limit("60/minute")
def upload_library_media(
    request: Request, data: LibraryUploadRequest, current_user: CurrentUser, db: DbSession,
) -> LibraryUploadResponse:
    """Start a direct library upload without creating a post. With
    ``content_md5`` a file already in the library answers ``duplicate`` (that
    file in ``asset``, no ``upload_url``): nothing is to be sent."""
    original = (data.original_md5, data.original_size) if data.original_md5 and data.original_size else None
    attempt = dict(
        user_id=current_user.id, surface=upload_events.SURFACE_LIBRARY, mime_type=data.mime_type,
        size_bytes=data.file_size,
    )
    try:
        started = uploads.request_upload(
            db, current_user, data.file_name, data.mime_type, data.file_size, folder_id=data.folder_id,
            content_md5=data.content_md5, original=original, resumable=data.resumable, keep=data.keep_in_library,
            source="upload" if data.keep_in_library else (data.source or "post"),
        )
    except Exception as exc:
        upload_events.requested(**attempt, outcome=upload_events.OUTCOME_REFUSED, refusal=exc)
        raise
    twin = started.get("duplicate")
    if twin is not None:
        upload_events.requested(**attempt, outcome=upload_events.OUTCOME_DUPLICATE)
        return LibraryUploadResponse(asset_id=twin.id, duplicate=True, asset=_counted(db, twin, duplicate=True))
    upload_events.requested(**attempt, outcome=upload_events.OUTCOME_PRESIGNED, upload_id=started["asset_id"])
    return LibraryUploadResponse(**started)


@router.get("/media-library/{asset_id}/parts", response_model=MultipartUploadParts)
def library_upload_parts(asset_id: UUID, current_user: CurrentUser, db: DbSession) -> MultipartUploadParts:
    return MultipartUploadParts(**uploads.upload_parts(db, current_user, asset_id))


@router.post("/media-library/{asset_id}/confirm", response_model=MediaAssetResponse)
def confirm_library_upload(asset_id: UUID, current_user: CurrentUser, db: DbSession) -> MediaAssetResponse:
    """Verify the uploaded object and make it available to pick in posts. A
    file already in the library answers with that file (``duplicate``, its own
    id) and keeps no second copy."""
    try:
        asset, duplicate = uploads.confirm_upload(db, current_user, asset_id)
    except Exception as exc:
        upload_events.confirmed(
            user_id=current_user.id, surface=upload_events.SURFACE_LIBRARY, upload_id=asset_id,
            outcome=upload_events.OUTCOME_FAILED, failure=exc,
            row=upload_events.attempt_row(db, MediaAsset, asset_id, current_user.id),
        )
        raise
    # A duplicate answers with the file already kept: the attempt's own size
    # and type are the twin's (same bytes); its time is the attempt row's.
    upload_events.confirmed(
        user_id=current_user.id, surface=upload_events.SURFACE_LIBRARY, upload_id=asset_id,
        outcome=upload_events.OUTCOME_OK, row=asset if not duplicate else _attempt_row(db, asset_id, asset),
        duplicate=duplicate,
    )
    return _counted(db, asset, duplicate=duplicate)


def _attempt_row(db: Session, asset_id: UUID, twin: MediaAsset):
    """The attempt's own row for a confirm answered by its twin (never raises)."""
    try:
        return db.get(MediaAsset, asset_id) or twin
    except Exception:
        return twin


@router.post("/media-library/delete", response_model=BulkDeleteResponse)
def bulk_delete_media_library(
    data: BulkDeleteRequest, current_user: CurrentUser, db: DbSession,
) -> BulkDeleteResponse:
    """Delete several library files; each lands in ``deleted``, ``in_use``
    (posts, elements or skills hold it and ``force`` is off), ``failed`` (storage refused) or
    ``not_found`` (no live file of the caller has that id)."""
    return BulkDeleteResponse(**service.delete_assets(db, current_user.id, data.asset_ids, force=data.force))


@router.get("/media-library/{asset_id}", response_model=MediaAssetDetail)
def get_media_library_item(asset_id: UUID, current_user: CurrentUser, db: DbSession) -> MediaAssetDetail:
    """One of the caller's library files in full, for its preview: every post it is on,
    the elements holding it, its folder (None: General) and, an AI image or video, the model, the prompt asked, its settings and its
    inputs (``media_ai_inputs``: each photo and reference clip, ``available`` False once gone). Another
    user's file, a deleted one or none answers 404."""
    asset = service.owned_asset(db, current_user.id, asset_id)
    used = service.usage_counts(db, [asset.id]).get(asset.id, 0)
    deletes = media_retention.auto_delete_dates(db, current_user, [asset.id]).get(asset.id)
    posts = listing.posts_of(db, current_user.id, [asset.id], per_file=None).get(asset.id, [])
    ai = media_ai_inputs.ai_detail(db, current_user.id, asset.id)
    folder = db.query(MediaFolder.id, MediaFolder.name).filter(
        MediaFolder.id == asset.folder_id, MediaFolder.user_id == current_user.id,
    ).first() if asset.folder_id else None
    return MediaAssetDetail(
        **_asset_response(asset, used, auto_delete_at=deletes).model_dump(exclude={"posts", "ai"}),
        posts=[MediaAssetPost(**post) for post in posts],
        folder=MediaFolderRef(id=folder.id, name=folder.name) if folder is not None else None,
        ai=MediaAssetAiDetail(**ai) if ai else None,
        elements=[
            MediaAssetElement(id=item.id, name=item.name, category=item.category)
            for item in element_files.elements_holding(db, asset.id)
        ],
    )


@router.patch("/media-library/{asset_id}", response_model=MediaAssetResponse)
def update_media_library_item(
    asset_id: UUID, data: LibraryAssetUpdateRequest, current_user: CurrentUser, db: DbSession,
) -> MediaAssetResponse:
    """Change a library file; only the fields sent change. ``file_name`` renames
    it, its extension kept. ``alt_text`` sets or
    clears its alt — what a new attachment of it starts with. ``keep_in_library``
    true moves it into the library (the library period), false back among the
    post files; either way its period counts from now."""
    asset = service.owned_asset(db, current_user.id, asset_id, lock=data.keep_in_library is not None)
    if data.file_name is not None:
        service.rename_asset(db, current_user.id, asset_id, data.file_name)
    if data.keep_in_library is not None:
        media_retention.set_kept(asset, data.keep_in_library)
    if "alt_text" in data.model_fields_set:
        asset = service.set_asset_alt(db, current_user.id, asset_id, data.alt_text)
    else:
        db.commit()
        db.refresh(asset)
    return _counted(db, asset)


@router.delete("/media-library/{asset_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_media_library_item(
    asset_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
    force: bool = False,
    pending_only: bool = False,
) -> Response:
    """Delete a gallery file and retire its attachments in posts and chats.

    A file used by posts, elements or skills returns 409 with ``post_ids``, ``elements``
    and ``skills`` until its deletion is confirmed with force. A storage failure returns 503 and the gallery keeps the file.
    """
    service.delete_asset(db, current_user.id, asset_id, force=force, pending_only=pending_only)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/posts/{post_id}/media/from-library", response_model=PostMediaResponse)
# Limit attachment writes to the same rate as upload requests.
@limiter.limit("60/minute")
def attach_media_from_library(
    request: Request,
    post_id: UUID,
    data: AttachFromLibraryRequest,
    current_user: CurrentUser,
    db: DbSession,
    edit_lease_token: StudioMediaEditToken,
) -> PostMediaResponse:
    """Copy a library file onto a post."""
    refuse_if_mid_publish(db, [post_id], current_user.id)
    release_for_owner_edit(db, user_id=current_user.id, post_id=post_id)
    media = media_library_attach.attach_from_library(
        db, current_user, post_id, data.asset_id, part=data.part, alt_text=data.alt_text,
        segment_id=data.segment_id, unplaced=data.unplaced,
    )
    return _media_to_response(media)
