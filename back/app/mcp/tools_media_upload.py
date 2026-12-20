"""MCP tools: a file the AI app holds itself, straight into the media library ("…").

An agent with a shell (Claude Code, Codex, Claude's own sandbox) has the bytes of a file but no public link to it, and
the upload card needs the user's hand. So the file goes as it does on ``/api/v1``, through the same operation
(``media_manage_ops.upload`` / ``confirm``, ``POST /media-library/upload`` and ``…/confirm``):

* ``upload_media`` reserves a library file and answers a link good for that one file for an hour;
* the agent PUTs the bytes to the store with its own shell, so no file passes through a tool call or this server;
* ``confirm_media_upload`` checks what arrived and makes it a library file, whose ``asset_id`` ``create_draft`` and the
  rest take. A draft is made after the file is there, so none is left empty by a file that never came.

The link is a credential for that one object: the call log keeps it without its signature (``call_log``). The MEDIA
budget is charged once, by the first tool. A shell whose network is closed to the store falls back to
``attach_media_from_chat``'s card (``media_manage_ops._send_words``).
"""

from __future__ import annotations

from typing import Annotated, Optional

import anyio.to_thread
from pydantic import Field

from app.mcp import media_manage_ops
from app.mcp.auth import resolve_caller
from app.mcp.common import parse_uuid
from app.mcp.errors import McpFailure
from app.mcp.media_chat_ops import CONVERT_HINT
from app.mcp.registry import SCOPE_DRAFTS, RateClass, ToolClass, mcp_tool
from app.mcp.tools_media import LibraryFolder
from app.services.media_types import mime_for_name

AssetId = Annotated[str, Field(max_length=36)]


def _mime(file_name: str, mime_type: Optional[str]) -> str:
    found = (mime_type or "").strip().lower() or mime_for_name(file_name)
    if found:
        return found
    raise McpFailure(
        "Postory takes JPEG, PNG, GIF or WEBP images, MP4 or MOV video and MP3, M4A, WAV or OGG audio; this file's "
        "name has none of their extensions.",
        code="unsupported_media_type", hint=CONVERT_HINT,
    )


@mcp_tool(title="Upload a file", scope=SCOPE_DRAFTS, tool_class=ToolClass.MEDIA, rate_class=RateClass.MEDIA)
async def upload_media(
    file_name: Annotated[str, Field(min_length=1, max_length=255)],
    file_size: Annotated[int, Field(gt=0)],
    mime_type: Annotated[Optional[str], Field(max_length=100)] = None,
    folder: LibraryFolder = None,
    content_md5: Annotated[Optional[str], Field(max_length=32, pattern=r"^[0-9a-fA-F]{32}$")] = None,
) -> dict:
    """Send an image, video or audio file you can open with your own shell (on the user's computer, or one you made) to the media library.

    Before `create_draft`, once per file: 1) this, with the file's name and exact size in bytes; 2) PUT the file to
    `upload.url` as `message` says; 3) `confirm_media_upload`; 4) its `asset_id` in `create_draft` `asset_ids`
    (a saved draft: `attach_media_from_library`). No shell: `attach_media_from_chat`.

    `mime_type`: only if the name has no extension. `duplicate: true` (`content_md5` matched): already there, skip 2 and 3.
    """
    caller = resolve_caller()
    params = {
        "file_name": file_name, "mime_type": _mime(file_name, mime_type), "file_size": int(file_size),
        "folder": folder, "content_md5": content_md5.lower() if content_md5 else None,
    }
    return await anyio.to_thread.run_sync(media_manage_ops.upload, caller, params)


@mcp_tool(
    title="Confirm an uploaded file", scope=SCOPE_DRAFTS, tool_class=ToolClass.MEDIA,
    # Charged by upload_media, once a file.
    rate_class=RateClass.NONE,
    # A confirm sent again answers the same library file.
    idempotent=True,
)
async def confirm_media_upload(asset_id: AssetId) -> dict:
    """Finish `upload_media` once the file is sent: checks it and saves it in the library. Answers the `asset_id` to use from now on."""
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(media_manage_ops.confirm, caller, parse_uuid(asset_id, "asset_id"))


__all__ = ["confirm_media_upload", "upload_media"]
