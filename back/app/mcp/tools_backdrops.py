"""MCP tool ``put_image_on_background``: a picture on a branded background, free and at once, no AI.

The surface only: the schema and the description a model reads. The work is ``mcp/backdrop_ops.py`` over
``services/backdrops``, the one renderer of every surface.
"""

from __future__ import annotations

import base64
import json
from typing import Annotated, Optional

import anyio.to_thread
from fastmcp.tools import ToolResult
from mcp.types import ImageContent, TextContent
from pydantic import Field

from app.mcp import backdrop_ops
from app.mcp.auth import resolve_caller
from app.mcp.registry import SCOPE_DRAFTS, RateClass, ToolClass, mcp_tool
from app.mcp.tools_media_library import Folder
from app.services.backdrops.geometry import CORNERS_MAX, PADDING_MAX, Shadow, Shape

ImageId = Annotated[str, Field(max_length=36)]
Background = Annotated[Optional[str], Field(max_length=100)]
Padding = Annotated[Optional[int], Field(ge=0, le=PADDING_MAX)]
Corners = Annotated[Optional[int], Field(ge=0, le=CORNERS_MAX)]


@mcp_tool(
    title="Put an image on a background",
    scope=SCOPE_DRAFTS,
    tool_class=ToolClass.MEDIA,
    rate_class=RateClass.MEDIA,
    destructive=True,  # `replace` changes the picture on the draft.
    # The same image with the same settings is the file already made.
    idempotent=True,
)
async def put_image_on_background(
    image_id: ImageId,
    background: Background = None,
    shape: Optional[Shape] = None,
    padding: Padding = None,
    corners: Corners = None,
    shadow: Optional[Shadow] = None,
    replace: bool = False,
    folder: Folder = None,
) -> ToolResult:
    """Put a screenshot or picture on a background with margins, round corners
    and a shadow: a new library file; the picture is never redrawn. Free.
    `image_id`: library `asset_id`, draft `media_id` or chat photo id.
    `background`: an Element's slug (theirs: `list_elements` category brand), a
    library image's id, or `preset:` dusk, ocean, sunset, mint, lilac, peach,
    candy, aurora, forest, midnight, graphite, paper. `padding`: margin, % of
    the short side (8); `corners`, % (4); `shadow` soft; `shape` auto: equal
    margins. On one already on a background send only what changes; `background`
    none takes it off. `replace`: it takes that `media_id`'s place on the draft.
    """
    caller = resolve_caller()
    wanted = {"background": background, "shape": shape, "padding": padding, "corners": corners, "shadow": shadow}
    info, shown = await anyio.to_thread.run_sync(
        lambda: backdrop_ops.put(caller, image_id, wanted, replace=replace, folder=folder))
    content: list = [TextContent(type="text", text=json.dumps(info))]
    if shown:
        content.append(ImageContent(type="image", mimeType="image/jpeg", data=base64.b64encode(shown).decode("ascii")))
    return ToolResult(structured_content=info, content=content)
