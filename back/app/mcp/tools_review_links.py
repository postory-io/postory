"""MCP tools for a post's two no-login links (
the app's "Share preview" and "Request approval"): the preview link
(``/p/``, read-only) and the client review link (``/r/``, where a client
comments and approves). ``/api/v1/drafts/{post_id}/preview-link`` and
``…/review-request`` run the same operations. The SURFACE; the
work is ``review_link_ops.py``. A review is a mark the user sees, never a
delivery gate; revoking disables a URL and keeps the post and
the comments (no permanent delete).
"""

from __future__ import annotations

import anyio.to_thread

from app.mcp import review_link_ops
from app.mcp.auth import resolve_caller
from app.mcp.common import parse_uuid
from app.mcp.registry import SCOPE_DRAFTS, ToolClass, mcp_tool
from app.mcp.tools_drafts import PostId
from app.mcp.tools_removal import post_target


async def _call(op, post_id: str) -> dict:
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(op, caller, parse_uuid(post_id, "post_id"))


@mcp_tool(
    title="Make a post's preview link",
    open_world=True,  # Anyone with the link reads the post.
    scope=SCOPE_DRAFTS,
    tool_class=ToolClass.WRITE,
    idempotent=True,
    extract_targets=post_target,
)
async def create_preview_link(post_id: PostId) -> dict:
    """A saved post's no-login, read-only preview link (`preview_url`): the post as it is now, until revoked. Its one live link is answered again (`already_existed: true`)."""
    return await _call(review_link_ops.create_preview_link, post_id)


@mcp_tool(
    title="Revoke a post's preview link",
    open_world=True,
    destructive=True,  # The URL stops opening; a new one is a different link.
    scope=SCOPE_DRAFTS,
    tool_class=ToolClass.WRITE,
    idempotent=True,
    extract_targets=post_target,
)
async def revoke_preview_link(post_id: PostId) -> dict:
    """Revoke a post's preview link: its URL no longer opens; the post stays. None live: success, `revoked: false`."""
    return await _call(review_link_ops.revoke_preview_link, post_id)


@mcp_tool(
    title="Send a draft for client approval",
    open_world=True,
    destructive=True,  # May replace the live review link (a changed draft).
    scope=SCOPE_DRAFTS,
    tool_class=ToolClass.WRITE,
    extract_targets=post_target,
)
async def request_review(post_id: PostId) -> dict:
    """Send a draft or scheduled post for a client's approval: a no-login link (`url`, 14 days) to a frozen copy where the client comments and approves; a mark, not needed to publish. A live link on an unchanged draft is answered again (`already_existed: true`); a changed draft or an expired link gets a new one (`replaced_live_link: true`: the old one stopped). Status and comments: `get_draft` `client_review`."""
    return await _call(review_link_ops.request_review, post_id)


@mcp_tool(
    title="Revoke a draft's review link",
    open_world=True,
    destructive=True,  # The client's URL stops opening.
    scope=SCOPE_DRAFTS,
    tool_class=ToolClass.WRITE,
    idempotent=True,
    extract_targets=post_target,
)
async def revoke_review_link(post_id: PostId) -> dict:
    """Revoke a post's client review link: it no longer opens; the post, the client's decision and comments stay. None live: success, `revoked: false`."""
    return await _call(review_link_ops.revoke_review_link, post_id)
