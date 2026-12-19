"""``/api/v1/media-library`` — manage the media library as the web Media page
does. ``GET /media-library``, ``POST
/media-library`` and the attach from it are in ``media.py``.

Over the MCP tools (same operation through ``v1_invoke.invoke``):
folders (``save_media_folder``, ``delete_media_folder``), files
(``update_library_media``), Media settings (``update_media_settings``) and a
video's read (``read_video``).

REST-only operations (``@api_operation``):

* a direct upload into the library — ``POST /media-library/upload`` (a presigned
  single ``PUT``; a known ``content_md5`` answers that file, ``duplicate``) and
  ``POST /media-library/{asset_id}/confirm`` — with the app's own quota, room,
  type and size rules (``media_library_uploads``), the upload events on the API
  surface and the MEDIA bucket once, at the presign. An AI app has no bytes to
  PUT: MCP's path is attach_media_from_chat / attach_media_from_url with no
  ``post_id`` (``library_files_ops``); the second is ``POST
  /media-library/from-url`` here too;
* the permanent deletes — ``DELETE /media-library/{asset_id}``, ``POST
  /media-library/delete`` and their preview — and the auto-delete preview
  (the API may delete, MCP and the chat never). On ``/api/v1``
  a shorter auto-delete period and ``keep_in_library: false`` are allowed, as
  in the app (``media_manage_ops.may_delete``).
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional

import anyio.to_thread
from fastapi import Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1._common import Answer, op, public_router
from app.api.routes.v1.media import UPLOAD_URL_TTL_S, MimeType, _refusal
from app.api.v1_invoke import api_operation, idempotent, invoke
from app.edition_doc import ALWAYS_ZERO
from app.edition_text import sold
from app.mcp import media_manage_ops
from app.mcp.auth import resolve_caller
from app.mcp.common import parse_uuid
from app.mcp.ratelimit import RateClass
from app.mcp.registry import SCOPE_DRAFTS, SCOPE_READ, ToolClass

router = public_router("Media")

_FOLDER = "A media-library folder: its `id` or name (from `folders` in `GET /media-library`)"
_FILES = f"Library file ids (`id` from `GET /media-library`), 1-{media_manage_ops.FILES_MAX}."


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


AssetIdList = Annotated[
    list[Annotated[str, Field(max_length=36)]], Field(min_length=1, max_length=media_manage_ops.FILES_MAX),
]


class NewFolderBody(_Body):
    name: Annotated[str, Field(min_length=1, max_length=100)] = Field(description="The folder's name.")
    parent: Annotated[Optional[str], Field(default=None, max_length=100)] = Field(
        None, description=_FOLDER + " to make it inside; omitted or `root`: the top level.",
    )


class RenameFolderBody(_Body):
    name: Annotated[str, Field(min_length=1, max_length=100)] = Field(description="The new name.")


class UpdateFilesBody(_Body):
    asset_ids: AssetIdList = Field(description=_FILES)
    folder: Annotated[Optional[str], Field(default=None, max_length=100)] = Field(
        None, description=_FOLDER + ", or `root` (General, no folder): moves the files there.",
    )
    before: Annotated[Optional[str], Field(default=None, max_length=36)] = Field(
        None, description="Place the files just before this file (another file's id) in its folder.",
    )
    after: Annotated[Optional[str], Field(default=None, max_length=36)] = Field(
        None, description="Place the files just after this file in its folder. Send `before` or `after`, not both.",
    )
    keep_in_library: Optional[bool] = Field(
        None, description="`true`: kept in the library (the library period); `false`: back among the post files "
        "(the drafts and published periods). Either way its period counts from now.",
    )
    file_name: Annotated[Optional[str], Field(default=None, min_length=1, max_length=255)] = Field(
        None, description="One file's new name (one `asset_ids`). Its extension stays, sent or not: `Beach day` on "
        "`IMG_1.jpg` is `Beach day.jpg`. Posts already holding a copy keep theirs.",
    )
    alt_text: Annotated[Optional[str], Field(default=None, max_length=1000)] = Field(
        None, description="One file's own alt text (one `asset_ids`); `null` or `\"\"` clears it. New attachments "
        "take it; posts already holding a copy keep theirs.",
    )


DraftsDays = Optional[Literal[0, 7, 30, 90]]
LibraryDays = Optional[Literal[0, 30, 90, 180, 365]]


class RetentionBody(_Body):
    drafts: DraftsDays = Field(None, description="Post files on drafts: days after the drafts' last edit (0 never).")
    published: DraftsDays = Field(None, description="Post files nothing holds: days after their last use (0 never).")
    library: LibraryDays = Field(None, description="Library files no draft or schedule holds: days after their last "
                                 "use (0 never).")


class SettingsBody(_Body):
    default_folder: Annotated[Optional[str], Field(default=None, max_length=100)] = Field(
        None, description=_FOLDER + ", or `root` (General): where new files from posts, chats, AI images and the "
        "API land.",
    )
    retention: Optional[RetentionBody] = Field(
        None, description="The auto-delete periods to change. A shorter one deletes the files then due at the next "
        "cleanup: see first what it takes with `GET /media-library/retention/preview`.",
    )


class UploadBody(_Body):
    file_name: Annotated[str, Field(min_length=1, max_length=255)] = Field(description="The file's name.")
    mime_type: MimeType = Field(description="The file's type, also the `Content-Type` of the `PUT`.")
    file_size: Annotated[int, Field(gt=0)] = Field(
        description="The file's size in bytes, within the " + sold("plan's ") + "upload and library room; the confirm checks the "
        "stored size again.",
    )
    folder: Annotated[Optional[str], Field(default=None, max_length=100)] = Field(
        None, description=_FOLDER + ", or `root` (General). Omitted: the user's default folder.",
    )
    content_md5: Annotated[Optional[str], Field(default=None, pattern=r"^[0-9a-fA-F]{32}$")] = Field(
        None, description="Hex MD5 of the bytes: a file already in the library answers `duplicate: true` with that "
        "file, and nothing is to be sent.",
    )


class LibraryFromUrlBody(_Body):
    url: Annotated[str, Field(max_length=2048)] = Field(
        description="A public `https://` link to the image, video or audio file itself (not a page showing it), on a "
        "domain name: no IP addresses, logins or private hosts.",
    )
    file_name: Annotated[Optional[str], Field(default=None, max_length=120)] = Field(
        None, description="The name to store the file under; omitted, it is taken from the URL.",
    )
    alt_text: Annotated[Optional[str], Field(default=None, max_length=1000)] = Field(
        None, description="Alt text, images only: what the picture shows.",
    )
    folder: Annotated[Optional[str], Field(default=None, max_length=100)] = Field(
        None, description=_FOLDER + ", or `root` (General). Omitted: the user's default folder.",
    )


class DeleteBody(_Body):
    asset_ids: AssetIdList = Field(description=_FILES)
    force: bool = Field(False, description="Delete files posts, elements or skills hold too (they lose the file). Default: kept, "
                        "listed in `in_use`.")


class PreviewBody(_Body):
    asset_ids: AssetIdList = Field(description=_FILES)


class FolderAnswer(Answer):
    folder: dict[str, Any]
    created: Optional[bool] = None
    already_exists: Optional[bool] = None
    renamed: Optional[bool] = None


class FolderDeleteAnswer(Answer):
    deleted: dict[str, Any]
    folders_deleted: int
    files_moved: int
    note: Optional[str] = None


class FilesAnswer(Answer):
    assets: list[dict[str, Any]]
    changed: list[str]
    note: Optional[str] = None


class SettingsAnswer(Answer):
    default_folder: Optional[dict[str, Any]] = None
    retention: dict[str, int]
    changed: list[str]
    note: Optional[str] = None


class ImpactAnswer(Answer):
    bytes: int
    files: int
    posts: list[dict[str, Any]]
    chats: list[dict[str, Any]]
    elements: list[dict[str, Any]]
    skills: list[dict[str, Any]]
    not_found: Optional[list[str]] = None


class LibraryUploadAnswer(Answer):
    asset_id: Optional[str] = None
    duplicate: bool
    upload: Optional[dict[str, Any]] = None
    confirm: Optional[dict[str, Any]] = None
    asset: Optional[dict[str, Any]] = None


class AssetAnswer(Answer):
    asset: dict[str, Any]
    duplicate: bool


class SavedFileAnswer(Answer):
    status: str
    asset: dict[str, Any]
    library_url: str


class VideoReadAnswer(Answer):
    asset_id: str
    status: Literal["ready", "pending"]
    seconds: float
    credits: float = Field(description=ALWAYS_ZERO)
    note: Optional[str] = None
    summary: Optional[str] = None
    details: Optional[str] = None
    on_screen_text: Optional[str] = None
    transcript: Optional[str] = None
    language: Optional[str] = None
    word_for_word: Optional[bool] = None


class DeletedAnswer(Answer):
    deleted: str


class BulkDeleteAnswer(Answer):
    deleted: list[str]
    in_use: list[dict[str, Any]]
    failed: list[str]
    not_found: list[str]


def _ids(values: list[str]) -> list:
    return [parse_uuid(value, f"asset_ids[{index}]") for index, value in enumerate(values)]


# --------------------------------------------------------------------------- #
# REST-only operations
# --------------------------------------------------------------------------- #
@api_operation(scope=SCOPE_READ, tool_class=ToolClass.READ, title="Preview an auto-delete period")
async def preview_media_retention(kind: str, days: int) -> dict:
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(media_manage_ops.retention_preview, caller, kind, int(days))


@api_operation(scope=SCOPE_READ, tool_class=ToolClass.READ, title="Preview a library delete")
async def preview_library_delete(asset_ids: list) -> dict:
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(media_manage_ops.delete_preview, caller, _ids(asset_ids))


@api_operation(
    scope=SCOPE_DRAFTS, tool_class=ToolClass.DELETE, rate_class=RateClass.DELETE, destructive=True,
    title="Delete a library file",
)
async def delete_library_media(asset_id: str, force: bool = False) -> dict:
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(
        media_manage_ops.delete_one, caller, parse_uuid(asset_id, "asset_id"), bool(force),
    )


@api_operation(
    scope=SCOPE_DRAFTS, tool_class=ToolClass.DELETE, rate_class=RateClass.DELETE, destructive=True,
    title="Delete library files",
)
async def bulk_delete_library_media(asset_ids: list, force: bool = False) -> dict:
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(media_manage_ops.delete_many, caller, _ids(asset_ids), bool(force))


@api_operation(
    scope=SCOPE_DRAFTS, tool_class=ToolClass.MEDIA, rate_class=RateClass.MEDIA, title="Start a library upload",
)
async def library_upload(
    file_name: str, mime_type: str, file_size: int, folder: Optional[str] = None, content_md5: Optional[str] = None,
) -> dict:
    caller = resolve_caller()
    params = {
        "file_name": file_name, "mime_type": mime_type, "file_size": int(file_size), "folder": folder,
        "content_md5": content_md5.lower() if content_md5 else None, "expires_in": UPLOAD_URL_TTL_S,
    }
    return await anyio.to_thread.run_sync(media_manage_ops.upload, caller, params, _refusal)


@api_operation(
    scope=SCOPE_DRAFTS, tool_class=ToolClass.MEDIA, rate_class=RateClass.NONE, title="Confirm a library upload",
)
async def library_upload_confirm(asset_id: str) -> dict:
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(
        media_manage_ops.confirm, caller, parse_uuid(asset_id, "asset_id"), _refusal,
    )


# --------------------------------------------------------------------------- #
# routes
# --------------------------------------------------------------------------- #
FolderPath = Annotated[str, Path(max_length=100, description="The folder's `id` (or its name).")]
AssetPath = Annotated[str, Path(max_length=36)]


@router.post(
    "/media-library/folders", status_code=201, response_model=FolderAnswer,
    openapi_extra=op("save_media_folder", errors=(404,)),
)
async def post_media_folder(caller: ApiCaller, body: NewFolderBody) -> Response:
    """Make a library folder, at the top level or inside `parent`. A folder of
    that name already there answers it with `already_exists: true`."""
    return await invoke("save_media_folder", caller, status_code=201, **body.model_dump(exclude_none=True))


@router.patch(
    "/media-library/folders/{folder}", response_model=FolderAnswer,
    openapi_extra=op("save_media_folder", errors=(404, 409)),
)
async def patch_media_folder(caller: ApiCaller, folder: FolderPath, body: RenameFolderBody) -> Response:
    """Rename a library folder; a sibling of that name is `409 media_folder_exists`."""
    return await invoke("save_media_folder", caller, folder=folder, name=body.name)


@router.delete(
    "/media-library/folders/{folder}", response_model=FolderDeleteAnswer,
    openapi_extra=op("delete_media_folder", errors=(404,)),
)
async def delete_media_folder(caller: ApiCaller, folder: FolderPath) -> Response:
    """Delete a library folder and the folders inside it. Their files are kept
    and move to General: `files_moved` counts them. No file is deleted."""
    return await invoke("delete_media_folder", caller, folder=folder)


@router.patch(
    "/media-library", response_model=FilesAnswer,
    openapi_extra=op("update_library_media", errors=(404,)),
)
async def patch_media_library(caller: ApiCaller, body: UpdateFilesBody) -> Response:
    """Change library files as the Media page does; only what is sent changes,
    every check runs before the first write. `folder` moves them; `before` /
    `after` orders them beside another file of their folder (files elsewhere
    need `folder` too); `keep_in_library`; one file's `file_name` (its
    extension kept) and `alt_text`. Answers
    each file (with `auto_delete_at`) and `changed`."""
    params = body.model_dump(exclude_none=True)
    if "alt_text" in body.model_fields_set and body.alt_text is None:
        params["alt_text"] = ""  # null clears it, as "" does.
    return await invoke("update_library_media", caller, **params)


@router.patch(
    "/media-library/settings", response_model=SettingsAnswer,
    openapi_extra=op("update_media_settings", errors=(404,)),
)
async def patch_media_settings(caller: ApiCaller, body: SettingsBody) -> Response:
    """Media settings: the default folder and the three auto-delete periods.
    A shorter period deletes the files then due at the next cleanup, as in the
    app (`GET /media-library/retention/preview` first). The current settings
    are also on the first page of `GET /media-library` (`settings`)."""
    return await invoke("update_media_settings", caller, **body.model_dump(exclude_none=True))


@router.get(
    "/media-library/retention/preview", response_model=ImpactAnswer,
    openapi_extra=op("preview_media_retention"),
)
async def get_retention_preview(
    caller: ApiCaller,
    kind: Annotated[Literal["drafts", "published", "library"], Query(description="Which period.")],
    days: Annotated[int, Query(ge=0, le=365, description="The period to preview: drafts and published 0, 7, 30 or "
                               "90; library 0, 30, 90, 180 or 365.")],
) -> Response:
    """What setting one auto-delete period to `days` deletes now: `files`,
    `bytes`, and the `posts` and `chats` that lose them."""
    return await invoke("preview_media_retention", caller, kind=kind, days=days)


@router.post(
    "/media-library/upload", status_code=201, response_model=LibraryUploadAnswer,
    openapi_extra=op("library_upload", errors=(404, 413), idempotent=True, responses={"429": {
        "description": "No room in the media library (`media_library_full`), the daily upload allowance spent "
        "(`upload_bytes_daily_limit`), or rate limit spent; see Retry-After",
        "content": {"application/problem+json": {"schema": {"$ref": "#/components/schemas/Problem"}}},
    }}),
)
async def post_library_upload(request: Request, caller: ApiCaller, body: UploadBody) -> Response:
    """Start an upload straight into the library, no post: answers a presigned
    `PUT` URL (send the bytes with the given `Content-Type`), then call
    `confirm`. With `content_md5` a file already in the library answers
    `duplicate: true` with that file (`asset`), and nothing is to be sent."""

    async def answer() -> Response:
        return await invoke("library_upload", caller, status_code=201, **body.model_dump(exclude_none=True))

    return await idempotent(request, caller, answer)


@router.post(
    "/media-library/from-url", response_model=SavedFileAnswer, status_code=201,
    openapi_extra=op("attach_media_from_url", errors=(404, 413, 415)),
)
async def post_library_from_url(caller: ApiCaller, body: LibraryFromUrlBody) -> Response:
    """Fetch an image, video or audio file from a public `https://` URL into the library, on no draft. Its
    `asset.asset_id` is what `POST /images` and `POST /videos` take. A file already there
    answers `asset.duplicate: true`."""
    return await invoke("attach_media_from_url", caller, status_code=201, **body.model_dump(exclude_none=True))


@router.post(
    "/media-library/{asset_id}/confirm", response_model=AssetAnswer,
    openapi_extra=op("library_upload_confirm", errors=(404, 410, 413)),
)
async def post_library_confirm(caller: ApiCaller, asset_id: AssetPath) -> Response:
    """Make the uploaded file a library file once the `PUT` is done. Bytes
    already in the library answer that file (`duplicate: true`, its own id)."""
    return await invoke("library_upload_confirm", caller, asset_id=asset_id)


@router.post(
    "/media-library/{asset_id}/read", response_model=VideoReadAnswer,
    openapi_extra=op("read_video", errors=(402, 404, 422)),
)
async def post_library_read(caller: ApiCaller, asset_id: AssetPath) -> Response:
    """Read an uploaded video to write its caption or a post from it: `transcript` (what is said), `on_screen_text`,
    `summary`, `details`.[$ Costs credits once a file, by its length (`text_credits.video_bands` in
    `GET /generation-options`), at most 60 minutes; the same file again and a failed read are free.| At most 60 minutes.$] Waits about 20
    seconds; `pending`: send the same request again."""
    return await invoke("read_video", caller, asset_id=asset_id)


@router.delete(
    "/media-library/{asset_id}", response_model=DeletedAnswer,
    openapi_extra=op("delete_library_media", errors=(404, 409)),
)
async def delete_library_file(
    caller: ApiCaller, asset_id: AssetPath,
    force: Annotated[bool, Query(description="Delete it even if posts, elements or skills hold it (they lose the file).")] = False,
) -> Response:
    """Delete a library file for good, and retire its copies in posts and
    chats. Posts, elements or skills (as their cover) hold it and no `force`:
    `409 asset_in_use` with `post_ids`, `elements` and `skills`."""
    return await invoke("delete_library_media", caller, asset_id=asset_id, force=force)


@router.post(
    "/media-library/delete", response_model=BulkDeleteAnswer,
    openapi_extra=op("bulk_delete_library_media"),
)
async def post_library_delete(caller: ApiCaller, body: DeleteBody) -> Response:
    """Delete several library files for good, each judged alone: `deleted`,
    `in_use` (posts, elements or skills hold it and `force` is off; `post_ids`,
    `elements`, `skills`), `failed`
    (storage refused; try again) or `not_found`."""
    return await invoke("bulk_delete_library_media", caller, asset_ids=body.asset_ids, force=body.force)


@router.post(
    "/media-library/delete/preview", response_model=ImpactAnswer,
    openapi_extra=op("preview_library_delete"),
)
async def post_library_delete_preview(caller: ApiCaller, body: PreviewBody) -> Response:
    """What deleting these files takes: `files`, `bytes`, the `posts`,
    `chats`, elements (`elements`) and `skills` (their cover) that lose them, and ids that are no file of the user's (`not_found`)."""
    return await invoke("preview_library_delete", caller, asset_ids=body.asset_ids)
