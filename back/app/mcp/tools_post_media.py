"""Read image bytes from an authorized X, Threads or Bluesky archive item."""

from __future__ import annotations

import base64
import json
from typing import Annotated, Optional

import anyio.to_thread
from fastmcp.tools import ToolResult
from mcp.types import ImageContent, TextContent
from pydantic import Field

from app.mcp import identity
from app.mcp.accounts import _require_connections
from app.mcp.auth import resolve_caller
from app.mcp.common import ARCHIVE_PLATFORMS, parse_uuid, read_scope_connections
from app.mcp.errors import McpFailure
from app.mcp.media_fetch import fetch_media
from app.mcp.registry import SCOPE_DATA, ToolClass, mcp_tool
from app.services.x_data import threads_media


def media_followup(item: dict, connection_id) -> None:
    """Keep list payloads compact: a callable pointer, never inline bytes."""
    if item.get("media_urls"):
        item["media_view"] = {
            "tool": "get_post_media",
            "arguments": {"post_id": item["id"], "connection_id": str(connection_id)},
        }


# ASCII only: the payload is JSON-encoded and a non-ASCII char costs six.
MEDIA_NOTE = (
    "Images: call get_post_media with media_view.arguments (refresh Postory "
    "tools if absent). Its ImageContent may not appear in the user's chat. "
    "If it does not, link the returned media_url; never substitute another "
    "image or claim it appeared above."
)

DISPLAY_HINT = (
    "This is the actual saved image. ImageContent may be visible to you but "
    "not shown in the user's chat. If you cannot render this exact image, "
    "give the user media_url as a direct link. Never replace it with an "
    "illustrative or web-search image, or claim it appeared above."
)


def _has_media_view(items) -> bool:
    # A list only: on a post item `replies` is the reply COUNT (an int), and
    # iterating it raised TypeError for any text post with a reply.
    for item in items if isinstance(items, list) else ():
        if isinstance(item, dict) and (
            "media_view" in item
            # search_replies_by_parent nests the user's replies under each parent.
            or _has_media_view(item.get("replies"))
        ):
            return True
    return False


def add_media_note(body: dict) -> dict:
    """``media_note`` once per response, only when an item carries ``media_view``.

    Response payload, not a docstring: the instructions and catalog budgets are
    full. A chat whose tool set lacks ``get_post_media`` never calls it, pastes raw
    ``media_urls`` that do not render and tells the user the tool is missing;
    this names the next step instead. Absent
    when no item has media.
    """
    if _has_media_view(body.get("items")):
        body["media_note"] = MEDIA_NOTE
    return body


def _postory_post_hint(db, caller, post_id: str) -> dict:
    """A draft's or scheduled post's own id (a Postory UUID the caller owns)
    is no imported post: the hint names where its media is.
    The caller's own rows only (``id_kinds``), so the answer is no oracle."""
    from uuid import UUID

    from app.mcp.id_kinds import _found_kind

    try:
        value = UUID(post_id)
    except (ValueError, TypeError):
        return {}
    if _found_kind(db, caller.user_id, value, ("post",)) is None:
        return {}
    return {
        "hint": "That id is a Postory post (a draft or a scheduled post), not one from the account's archive: "
        "get_draft lists its media with each file's url.",
        "hint_id": "postory_post_id.get_post_media",
    }


def _lookup(caller, connection_id, post_id: str, media_index: int) -> dict:
    from app.database import SessionLocal
    from app.models.x_import import XImportedPost, XImportedReply
    from app.models.x_received_reply import XReceivedReply

    with SessionLocal() as db:
        # The post id fixes the account: unnamed, every own archive
        # account is searched rather than asking which.
        if connection_id is not None:
            scoped, _, _ = read_scope_connections(db, caller, connection_id, ARCHIVE_PLATFORMS)
        else:
            scoped = _require_connections(db, caller, ARCHIVE_PLATFORMS)
        owned = {c.id: c for c in scoped}
        # Always constrain each lookup to the authorized accounts. Parent/context
        # objects are not independent archive rows and are deliberately excluded.
        row = None
        for model in (XImportedPost, XImportedReply, XReceivedReply):
            row = db.query(model).filter(
                model.social_connection_id.in_(list(owned)),
                model.platform_post_id == post_id,
            ).order_by(model.social_connection_id).first()
            if row is not None:
                break
        if row is None:
            raise McpFailure(
                "That post is not in this account's saved archive.", code="not_found",
                **_postory_post_hint(db, caller, post_id),
            )
        identity.forget()
        connection = identity.noted(owned[row.social_connection_id])
        urls = row.media_urls or []
        if not urls:
            raise McpFailure("This post has no saved image URLs.", code="media_not_found")
        if isinstance(media_index, bool) or not isinstance(media_index, int) or not 0 <= media_index < len(urls):
            raise McpFailure("media_index must select an entry in media_urls (starting at 0).", code="invalid_argument")
        url = urls[media_index]
        if not isinstance(url, str) or not url:
            raise McpFailure("This saved media entry has no image URL.", code="media_not_found")
        if threads_media.is_expired(url):
            # A signed Meta/TikTok link dies days after it was read: read a fresh one where we can.
            threads_media.refresh_media(db, connection, [row])
            fresh = row.media_urls or []
            url = fresh[media_index] if media_index < len(fresh) else None
            if not isinstance(url, str) or threads_media.is_expired(url):
                from app.services.networks.registry import PROVIDERS

                provider = PROVIDERS.get(connection.platform)
                network = provider.label if provider else "The network"
                raise McpFailure(
                    f"This saved image link expired and {network} gave no fresh one; "
                    "open the post's permalink instead.", code="media_expired",
                )
        return {"post_id": post_id, "connection_id": str(connection.id),
                "media_index": media_index, "media_url": url}


def _image_only(kind: str, mime: str, declared_size: Optional[int]) -> None:
    if kind == "audio":
        raise McpFailure("This media is an audio file; only images and video thumbnails can be viewed.",
                         code="unsupported_media_type")
    if kind != "image":
        raise McpFailure("This media is a video; only images and video thumbnails can be viewed.", code="unsupported_media_type")


def _fetch_image(url: str):
    # Reuse the upload fetcher's pinned DNS, per-hop HTTPS/public-IP checks,
    # byte/pixel caps, sniffed MIME and total deadline. No upload or billing.
    return fetch_media(url, video_max_bytes=0, admit=_image_only)


@mcp_tool(
    scope=SCOPE_DATA, tool_class=ToolClass.READ, timeout_s=30, open_world=True,
    title="View a saved post's media",
)
async def get_post_media(
    post_id: Annotated[str, Field(min_length=1, max_length=100)],
    connection_id: Annotated[Optional[str], Field(max_length=36)] = None,
    media_index: Annotated[int, Field(ge=0, strict=True)] = 0,
) -> ToolResult:
    """View a saved {archive_networks} post's image through MCP.

    Call `get_post_media` with an item's `media_view.arguments`;
    `media_index` selects `media_urls` (zero-based). The ImageContent is
    for your inspection; a client may not show it in the user's chat.
    If it cannot be rendered there, give the verified `media_url` link.
    Never substitute a web-search image or claim this one was displayed.
    Own posts/replies and received replies only: no drafts, arbitrary URLs
    or context-only parents. Saved URL, no [$credits/$]X API. Images <=8 MB;
    refuses unsafe URLs/videos; renews an expired Threads link.
    URLs remain; external tools may block them.
    The image block remains available to image-capable clients.
    """
    caller = resolve_caller()
    info = await anyio.to_thread.run_sync(
        _lookup, caller, parse_uuid(connection_id, "connection_id"), post_id, media_index
    )
    fetched = await anyio.to_thread.run_sync(_fetch_image, info["media_url"])
    info["display_hint"] = DISPLAY_HINT
    return ToolResult(structured_content=info, content=[
        TextContent(type="text", text=json.dumps(info)),
        ImageContent(type="image", mimeType=fetched.mime,
                     data=base64.b64encode(fetched.data).decode("ascii")),
    ])
