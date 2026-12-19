"""``/api/v1/media`` — attach an image, a video or an audio file to a draft part.

Two ways in:

* **a file the client holds**: ``POST /media`` (REST-only ``media_presign``)
  checks the draft and the declared file against the same rules a media tool
  runs, claims one pending ``post_media`` row through the web's own
  ``media.request_upload`` (ownership, type, size caps, the per-post count, the
  rolling byte quota) and answers a presigned R2 ``PUT`` URL; the client PUTs
  the bytes there, then ``POST /media/{media_id}/attach`` (``media_attach``)
  confirms the object (R2's real size, not the declared one), re-runs the
  platform rule with the stored row and attaches it to its part. Uploads go
  straight to R2 because nginx caps request bodies at 1 MB outside the MCP
  upload card's path.
* **a public URL**: ``POST /drafts/{post_id}/media/from-url`` is the MCP
  ``attach_media_from_url`` (``services/posts/media_from_url``).
* **the media library**: ``GET /media-library`` (``list_media_library``),
  ``POST /drafts/{post_id}/media/from-library`` (``attach_media_from_library``)
  and ``POST /media-library`` (``save_media_to_library``). The
  rest of the Media page (folders, moves, settings, the direct upload and the
  deletes) is ``media_library.py``.

Both media operations are drafts-scope MEDIA calls, like the MCP media tools:
draft-only (``require_editable``), never on a post mid-publish
(``refuse_if_mid_publish``), the writes kill switch. One upload takes the MEDIA
bucket once, at the presign; the attach takes none.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional
from uuid import UUID

import anyio.to_thread
from fastapi import HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1._common import Answer, cursor_query, limit_query, op, public_router
from app.api.v1_invoke import api_operation, idempotent, invoke, status_for
from app.edition_text import sold
from app.mcp import networks
from app.mcp.auth import resolve_caller
from app.mcp.common import parse_uuid
from app.mcp.errors import McpFailure
from app.mcp.ratelimit import RateClass
from app.mcp.registry import SCOPE_DRAFTS, ToolClass
from app.mcp.tools_media_library import LIST_DEFAULT as LIBRARY_LIST_DEFAULT
from app.services import media_upload_events as upload_events
from app.services.media_library import LIBRARY_PAGE_MAX

router = public_router("Media")

#: How long the presigned PUT URL stays valid.
UPLOAD_URL_TTL_S = 3600
#: What a client may declare; the web's own list (``media_types``).
MimeType = Literal[
    "image/jpeg", "image/png", "image/webp", "image/gif", "video/mp4", "video/quicktime",
    "audio/mpeg", "audio/mp3", "audio/mp4", "audio/x-m4a", "audio/m4a", "audio/wav", "audio/x-wav", "audio/wave",
    "audio/vnd.wave", "audio/ogg", "audio/opus",
]
_EXTENSIONS = {
    "image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif",
    "video/mp4": "mp4", "video/quicktime": "mov",
    "audio/mpeg": "mp3", "audio/mp3": "mp3", "audio/mp4": "m4a", "audio/x-m4a": "m4a", "audio/m4a": "m4a",
    "audio/wav": "wav", "audio/x-wav": "wav", "audio/wave": "wav", "audio/vnd.wave": "wav", "audio/ogg": "ogg",
    "audio/opus": "opus",
}


def _suffix(part: int) -> str:
    return "" if part == 1 else f" (part {part})"


def _open_draft(db, caller, post_id: UUID):
    """The caller's draft, locked, checked as every MCP media write checks it."""
    from app.mcp.drafts_ops import require_editable
    from app.mcp.gates import require_writer
    from app.services import posts as posts_service

    user = require_writer(db, caller)
    post, connection = posts_service.get_post(db, user, post_id, for_update=True)
    require_editable(post)
    posts_service.refuse_if_mid_publish(db, [post.id], user.id)
    return user, post, connection


def _presign(
    caller, post_id: UUID, part: int, file_name: str, mime_type: str, file_size: int,
    alt_text: Optional[str] = None,
) -> dict:
    from app.database import SessionLocal

    from app.mcp.gates import require_writer

    db = SessionLocal()
    try:
        user = require_writer(db, caller)
        try:
            # Inside: an unknown post (404) or a draft that can't take media is a
            # refusal the per-surface rate counts, like the claim's own.
            user, post, _connection = _open_draft(db, caller, post_id)
            answer = _claim_upload(db, user, post, part, file_name, mime_type, file_size, alt_text)
        except Exception as exc:
            upload_events.requested(
                user_id=user.id, surface=upload_events.SURFACE_API, mime_type=mime_type,
                size_bytes=file_size, outcome=upload_events.OUTCOME_REFUSED, refusal=_refusal(exc),
            )
            raise
        upload_events.requested(
            user_id=user.id, surface=upload_events.SURFACE_API, mime_type=mime_type,
            size_bytes=file_size, outcome=upload_events.OUTCOME_PRESIGNED, upload_id=answer["media_id"],
        )
        return answer
    finally:
        db.close()


def _claim_upload(
    db, user, post, part: int, file_name: str, mime_type: str, file_size: int, alt_text: Optional[str],
) -> dict:
    """One pending row for the declared file on ``post``'s ``part``, and its PUT URL."""
    from app.mcp.media_bodies import video_too_large
    from app.services import r2_storage
    from app.services.media_types import classify_media_type
    from app.services.posts.media_claim import STORAGE_ERRORS, claim_row, compensate, storage_unavailable
    from app.services.posts.media_from_url import _existing_part_media, _resolve_part, _safe_file_name
    from app.services.posts.media_video_caps import _too_large_for, _video_limit
    from app.services.posts.media_url_rules import _Candidate, _check_x_rule, rule_targets

    media_type = classify_media_type(mime_type)
    platform = rule_targets(db, post)
    segment_id = _resolve_part(post, part)
    # The platform's rule for this part with the declared file in it, before
    # any row or URL exists (the attach re-runs it on the stored row).
    candidate = _Candidate(media_type, mime_type, file_size)
    _check_x_rule([*_existing_part_media(db, post, part), candidate], _suffix(part), part, platform, post_id=post.id)
    if media_type == "video" and file_size > _video_limit(platform):
        raise _too_large_for(video_too_large(_video_limit(platform), file_size), platform)
    row = claim_row(
        db, user, post,
        file_name=_safe_file_name(file_name, "", _EXTENSIONS[mime_type], fallback=media_type),
        mime_type=mime_type, file_size=file_size, segment_id=segment_id, commit=True,
    )
    if alt_text is not None:
        from app.services.media_library import set_alt_text

        set_alt_text(db, row, alt_text)
        db.commit()
    try:
        url = r2_storage.generate_presigned_upload_url(row.r2_key, mime_type, expires_in=UPLOAD_URL_TTL_S)
    except STORAGE_ERRORS as exc:
        compensate(db, row, drop_object=False)
        raise storage_unavailable("presign") from exc
    return {
        "media_id": str(row.id),
        "post_id": str(post.id),
        "part": part,
        "upload": {
            "method": "PUT",
            "url": url,
            "headers": {"Content-Type": mime_type},
            "expires_in": UPLOAD_URL_TTL_S,
        },
        "attach": {"method": "POST", "path": f"/api/v1/media/{row.id}/attach"},
    }


def _part_of(post, segment_id) -> int:
    """The 1-based part a row's ``segment_id`` names (part 1: none)."""
    if segment_id is None:
        return 1
    segments = sorted(getattr(post, "segments", None) or [], key=lambda s: s.position)
    for index, segment in enumerate(segments):
        if segment.id == segment_id:
            return index + 2
    return 1


def _refusal(exc: BaseException) -> BaseException:
    """``exc`` as the upload events name it: our own ``McpFailure`` carries no HTTP
    status, so it is named by the status and code the API answers with."""
    if not isinstance(exc, McpFailure):
        return exc
    return upload_events.tag_refusal(HTTPException(status_for(exc, exc.code)), exc.code)


def _attach(caller, media_id: UUID) -> dict:
    from app.database import SessionLocal
    from app.mcp.drafts_ops import draft_body
    from app.mcp.media_bodies import video_too_large
    from app.mcp.media_ops import _media_body
    from app.models.post_media import PostMedia
    from app.services import media as media_service
    from app.services.posts.media_claim import compensate
    from app.services.posts.media_from_url import _existing_part_media
    from app.services.posts.media_video_caps import _too_large_for, _video_limit
    from app.services.posts.media_url_rules import _check_x_rule, rule_targets

    db = SessionLocal()
    try:
        from app.mcp.gates import require_writer

        user = require_writer(db, caller)
        row = (
            db.query(PostMedia)
            .filter(PostMedia.id == media_id, PostMedia.user_id == user.id)
            .first()
        )
        if row is None:
            raise McpFailure("That upload was not found; start again with POST /api/v1/media.", code="media_not_found")
        if row.status != "pending":
            raise McpFailure("That upload is already attached.", code="conflict")
        user_id, media_type = user.id, row.media_type
        try:
            user, post, connection = _open_draft(db, caller, row.post_id)
            part = _part_of(post, row.segment_id)
            # R2's HEAD decides: the object exists, and its real size is within the
            # declared one and the caps (else the blob is dropped). A missing
            # object leaves the row pending so the PUT can be retried.
            row = media_service.confirm_upload(db, user.id, row.id, source="api")
            platform = rule_targets(db, post)
            try:
                others = [m for m in _existing_part_media(db, post, part) if m.id != row.id]
                _check_x_rule([*others, row], _suffix(part), part, platform, post_id=post.id)
                if row.media_type == "video" and row.file_size > _video_limit(platform):
                    raise _too_large_for(video_too_large(_video_limit(platform), row.file_size), platform)
            except Exception:
                compensate(db, row)
                raise
        except Exception as exc:
            upload_events.confirmed(
                user_id=user_id, surface=upload_events.SURFACE_API, upload_id=media_id,
                outcome=upload_events.OUTCOME_FAILED, failure=_refusal(exc), media_type=media_type,
                row=upload_events.attempt_row(db, PostMedia, media_id, user_id),
            )
            raise
        upload_events.confirmed(
            user_id=user_id, surface=upload_events.SURFACE_API, upload_id=media_id,
            outcome=upload_events.OUTCOME_OK, row=row,
        )
        # Final now: a copy into the user's library (never fails the attach).
        from app.services.media_library import register_media

        register_media(db, row, source="api")
        db.refresh(row)
        body = draft_body(db, post, connection, lean=True)
        body["media"] = _media_body(row, part)
        return body
    finally:
        db.close()


@api_operation(
    scope=SCOPE_DRAFTS, tool_class=ToolClass.MEDIA, rate_class=RateClass.MEDIA,
    title="Start a media upload",
)
async def media_presign(
    post_id: str, file_name: str, mime_type: str, file_size: int, part: int = 1,
    alt_text: Optional[str] = None,
) -> dict:
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(
        _presign, caller, parse_uuid(post_id, "post_id"), int(part), file_name, mime_type, int(file_size),
        alt_text,
    )


@api_operation(
    scope=SCOPE_DRAFTS, tool_class=ToolClass.MEDIA, rate_class=RateClass.NONE,
    title="Attach an uploaded file",
)
async def media_attach(media_id: str) -> dict:
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(_attach, caller, parse_uuid(media_id, "media_id"))


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


_PART = "The 1-based thread part to attach to (default 1); the part must exist."
_ALT = networks.fill("Alt text for screen readers, up to 1000 characters; sent with the post on {networks_with:alt_text}.")
_FOLDER = (
    "A media-library folder: its `id` or name (from `folders` in `GET /media-library`), or `root` for files "
    "in no folder."
)


class PresignBody(_Body):
    post_id: Annotated[str, Field(max_length=36)] = Field(
        description="The draft to attach to (its `post_id`); a scheduled, delivered or mid-delivery post is refused.",
    )
    file_name: Annotated[str, Field(min_length=1, max_length=120)] = Field(
        description="The file's name, up to 120 characters (cleaned for storage).",
    )
    mime_type: MimeType = Field(
        description="The file's type, also the `Content-Type` of the `PUT`: JPEG, PNG, WEBP, GIF, MP4, MOV, or MP3, "
        "M4A, WAV or OGG audio.",
    )
    file_size: Annotated[int, Field(gt=0)] = Field(
        description="The file's size in bytes. Images up to 8 MB; videos within the accounts'" + sold(" and the plan's") + " caps; "
        "audio up to 50 MB. The attach checks the stored size again.",
    )
    part: Annotated[Optional[int], Field(default=None, ge=1, le=25)] = Field(None, description=_PART)
    alt_text: Annotated[Optional[str], Field(default=None, max_length=1000)] = Field(None, description=_ALT)


class FromUrlBody(_Body):
    url: Annotated[str, Field(max_length=2048)] = Field(
        description="A public `https://` link to the image, video or audio file itself (not a page showing it), on a "
        "domain name: no IP addresses, logins or private hosts.",
    )
    part: Annotated[Optional[int], Field(default=None, ge=1, le=25)] = Field(None, description=_PART)
    file_name: Annotated[Optional[str], Field(default=None, max_length=120)] = Field(
        None, description="The name to store the file under; omitted, it is taken from the URL.",
    )
    alt_text: Annotated[Optional[str], Field(default=None, max_length=1000)] = Field(None, description=_ALT)


class FromLibraryBody(_Body):
    asset_id: Annotated[str, Field(max_length=36)] = Field(
        description="The library file: an `id` from `GET /media-library`.",
    )
    part: Annotated[Optional[int], Field(default=None, ge=1, le=25)] = Field(None, description=_PART)
    alt_text: Annotated[Optional[str], Field(default=None, max_length=1000)] = Field(
        None, description=_ALT + " Omitted: the library file's own alt.",
    )
    replace_media_id: Annotated[Optional[str], Field(default=None, max_length=36)] = Field(
        None, description="An attachment of this draft (`parts[n].media[].id` from `GET /drafts/{post_id}`) whose part "
        "and position the file takes; it comes off the draft. `part` is then unread.",
    )


class SaveToLibraryBody(_Body):
    media_id: Annotated[str, Field(max_length=36)] = Field(
        description="The draft attachment to save: `parts[n].media[].id` from `GET /drafts/{post_id}`.",
    )
    folder: Annotated[Optional[str], Field(default=None, max_length=100)] = Field(
        None, description=_FOLDER + " Files the saved file there, one already in the library too.",
    )


class AltBody(_Body):
    alt_text: Annotated[Optional[str], Field(default=None, max_length=1000)] = Field(
        None, description="The new alt text, up to 1000 characters; `null` or `\"\"` clears it.",
    )


class UploadAnswer(Answer):
    media_id: str
    upload: dict
    attach: dict


class MediaAnswer(Answer):
    draft: Optional[dict] = None
    media: Optional[dict] = None


class LibraryPage(Answer):
    items: list[dict[str, Any]] = Field(description=(
        "The files. An AI file (`source` ai) adds `ai`, what made it, to make it again: `kind` (image, video), "
        "`model` (the one it is made with now), `model_name`, `prompt` (the user's words), `sent_prompt` (what the "
        "model got, when it differs), `aspect`, `duration_s`, `resolution`, `sound`, `skills` (the "
        "slugs the user picked) and `inputs` (`role`: start, end or reference; `kind`; `id`; `type`; `seconds`; "
        "`asset_id`, the library id `POST /videos` and `POST /images` take, while the file exists; `available`). "
        "Empty values are left out."
    ))
    has_more: Optional[bool] = None
    next_cursor: Optional[str] = None
    total: Optional[int] = None
    usage: Optional[dict[str, Any]] = None
    folders: Optional[list[dict[str, Any]]] = None


class LibrarySaveAnswer(Answer):
    asset: Optional[dict[str, Any]] = None
    duplicate: Optional[bool] = None
    usage: Optional[dict[str, Any]] = None


@router.post(
    "/media", status_code=201, response_model=UploadAnswer,
    openapi_extra=op("media_presign", errors=(404, 409, 413), idempotent=True),
)
async def post_media(request: Request, caller: ApiCaller, body: PresignBody) -> Response:
    """Start an upload to a draft part: answers a presigned `PUT` URL (send the
    bytes with the given `Content-Type`), then call `attach`. Images: JPEG,
    PNG, WEBP, GIF up to 8 MB; video: MP4 or MOV within the [$plan's and the
    $]accounts' caps; audio: MP3, M4A, WAV or OGG up to 50 MB, alone, only on
    networks that take audio (`max_audios` in the platform rules). `Idempotency-Key` replays the first answer for 24 hours,
    so a retry reserves no second upload."""

    async def answer() -> Response:
        return await invoke("media_presign", caller, status_code=201, **body.model_dump(exclude_none=True))

    return await idempotent(request, caller, answer)


@router.post(
    "/media/{media_id}/attach", response_model=MediaAnswer,
    openapi_extra=op("media_attach", errors=(404, 409, 410, 413)),
)
async def post_media_attach(caller: ApiCaller, media_id: Annotated[str, Path(max_length=36)]) -> Response:
    """Attach an uploaded file to its part once the `PUT` is done."""
    return await invoke("media_attach", caller, media_id=media_id)


@router.post(
    "/drafts/{post_id}/media/from-url", response_model=MediaAnswer,
    openapi_extra=op("attach_media_from_url", errors=(404, 409, 413, 415)),
)
async def post_media_from_url(
    caller: ApiCaller, post_id: Annotated[str, Path(max_length=36)], body: FromUrlBody,
) -> Response:
    """Fetch an image, video or audio file from a public `https://` URL onto a draft part."""
    return await invoke("attach_media_from_url", caller, post_id=post_id, **body.model_dump(exclude_none=True))


@router.delete(
    "/drafts/{post_id}/media/{media_id}", response_model=MediaAnswer,
    openapi_extra=op("remove_media", errors=(404, 409)),
)
async def delete_media(
    caller: ApiCaller,
    post_id: Annotated[str, Path(max_length=36)],
    media_id: Annotated[str, Path(max_length=36)],
) -> Response:
    """Delete one attachment from a draft (the stored file too)."""
    return await invoke("remove_media", caller, post_id=post_id, media_id=media_id)


@router.patch(
    "/drafts/{post_id}/media/{media_id}", response_model=MediaAnswer,
    openapi_extra=op("update_media_alt", errors=(404, 409)),
)
@networks.doc
async def patch_media_alt(
    caller: ApiCaller,
    post_id: Annotated[str, Path(max_length=36)],
    media_id: Annotated[str, Path(max_length=36)],
    body: AltBody,
) -> Response:
    """Set or clear one attachment's alt text (sent on {networks_with:alt_text})."""
    return await invoke("update_media_alt", caller, post_id=post_id, media_id=media_id, alt_text=body.alt_text)


@router.get("/media-library", response_model=LibraryPage, openapi_extra=op("list_media_library", errors=(404,)))
async def get_media_library(
    caller: ApiCaller,
    q: Annotated[Optional[str], Query(max_length=120, description="Only files whose name contains this.")] = None,
    folder: Annotated[Optional[str], Query(max_length=100, description="Only files in this folder. " + _FOLDER)] = None,
    type: Annotated[Optional[Literal["image", "video", "audio"]], Query(description="Images, videos or audio only.")] = None,
    used_in: Annotated[
        Optional[list[Literal["draft", "scheduled", "published", "unused"]]],
        Query(description="Files on a post of this status, or in no post; repeat for any of several."),
    ] = None,
    connection_ids: Annotated[Optional[list[Annotated[str, Field(max_length=36)]]], Query(
        max_length=50,
        description="Files on a post of this account (a `connection_id` from `GET /accounts`); repeat for any of "
        "several. Another user's account is `404 not_found`.",
    )] = None,
    source: Annotated[
        Optional[list[Literal["upload", "post", "chat", "ai", "api", "connector"]]],
        Query(description="How the file arrived (`ai`: generated; `connector`: from a tool connector in the chat); "
              "repeat for any of several."),
    ] = None,
    sort: Annotated[
        Optional[Literal["newest", "oldest", "recently_used", "largest", "name"]],
        Query(description="Order; omitted: newest. Newest is a folder's manual order inside a folder."),
    ] = None,
    limit: Annotated[Optional[int], limit_query(LIBRARY_PAGE_MAX, LIBRARY_LIST_DEFAULT, "files")] = None,
    cursor: Annotated[Optional[str], cursor_query(512)] = None,
) -> Response:
    """The user's media library, newest first (or `sort`): each file's `id`
    (what `from-library` takes), name, type (image, video, audio), size,
    `duration_seconds` (video, audio), alt, `source` (how it arrived: upload,
    post, chat, ai, api, connector) and how many posts hold a copy, its
    `folder` (absent = none), `keep_in_library` (false = came with a post or
    chat) and `auto_delete_at` (when the cleanup deletes it; absent = it will
    not now), plus `usage` (`files`, `bytes`, `max_bytes`: null = no limit)
    and, on the first page, the user's `folders`. `q` filters by file name,
    `folder` by folder, `type`, `used_in`, `connection_ids` and `source` by
    kind, use, account and origin; the filters combine, several values of one
    match any of them. Page with `cursor` under the same filters and `sort`.
    The first page adds `settings` (`default_folder`, null = General;
    `retention` days, 0 = never). An AI file adds `ai`: its model, words,
    settings, skills and inputs, to make it again (see `items`). Delete files
    with `POST /media-library/delete`."""
    return await invoke(
        "list_media_library", caller, q=q, folder=folder, type=type, used_in=used_in, connection_ids=connection_ids,
        source=source, sort=sort, limit=limit, cursor=cursor,
    )


@router.post(
    "/drafts/{post_id}/media/from-library", response_model=MediaAnswer,
    openapi_extra=op("attach_media_from_library", errors=(404, 409, 413)),
)
async def post_media_from_library(
    caller: ApiCaller, post_id: Annotated[str, Path(max_length=36)], body: FromLibraryBody,
) -> Response:
    """Copy a media-library file onto a draft part (the library keeps it). The
    same file already on that part answers that attachment with `duplicate:
    true`, its alt unchanged even when `alt_text` is given. Without `alt_text`
    the attachment takes the file's own alt. With `replace_media_id` the file
    takes that attachment's place (`media.replaced`); `404 media_not_found`
    when it is not on this draft."""
    return await invoke(
        "attach_media_from_library", caller, post_id=post_id, **body.model_dump(exclude_none=True),
    )


@router.post(
    "/media-library", response_model=LibrarySaveAnswer,
    openapi_extra=op("save_media_to_library", errors=(404,), responses={"429": {
        "description": "No room in the media library (`media_library_full`: `metric`, `current`, `limit`), "
        "or rate limit spent; see Retry-After",
        "content": {"application/problem+json": {"schema": {"$ref": "#/components/schemas/Problem"}}},
    }}),
)
async def post_media_library(caller: ApiCaller, body: SaveToLibraryBody) -> Response:
    """Save a draft attachment (`media_id`, image, video or audio) to the media
    library. `duplicate: true`: its bytes joined a file already there, taking
    no room; an attachment already in the library answers its file with
    `duplicate: false`. No room: `429 media_library_full` with `metric`,
    `current` and `limit`."""
    return await invoke("save_media_to_library", caller, **body.model_dump(exclude_none=True))
