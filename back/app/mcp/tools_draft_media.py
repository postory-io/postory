"""``get_draft_media``: see a draft's photos and a few frames of its videos (``draft_media_ops``)."""

from __future__ import annotations

import base64
import json
from typing import Annotated, Optional

import anyio.to_thread
from fastmcp.tools import ToolResult
from mcp.types import ImageContent, TextContent
from pydantic import Field

from app.mcp import draft_media_ops
from app.mcp.auth import resolve_caller
from app.mcp.common import parse_uuid
from app.mcp.id_kinds import PostRef, post_ref
from app.mcp.registry import SCOPE_READ, ToolClass, mcp_tool
from app.mcp.tools_drafts import _post_target


@mcp_tool(
    title="See a draft's media", scope=SCOPE_READ, tool_class=ToolClass.READ, timeout_s=40,
    extract_targets=_post_target,
)
async def get_draft_media(
    post_id: PostRef, media_id: Annotated[Optional[str], Field(max_length=36)] = None,
) -> ToolResult:
    """See a draft's photos and video frames (`post_id`: id or link).[$ Free.$] 8 pictures at most; `not_shown: limit`: ask for that `media_id` alone (also more frames of a video). The user may not see them: give `url`. A video's speech: `read_video` (`asset_id`)."""
    caller = resolve_caller()
    shown = await anyio.to_thread.run_sync(
        draft_media_ops.show, caller, post_ref(post_id), parse_uuid(media_id, "media_id"),
    )
    content: list = [TextContent(type="text", text=json.dumps(shown.info))]
    for picture in shown.pictures:
        what = "photo" if picture.at is None else f"video frame at {picture.at:g} s"
        content.append(TextContent(type="text", text=f"Part {picture.part}, {what}, media_id {picture.media_id}:"))
        content.append(ImageContent(
            type="image", mimeType="image/jpeg", data=base64.b64encode(picture.data).decode("ascii"),
        ))
    return ToolResult(structured_content=shown.info, content=content)
