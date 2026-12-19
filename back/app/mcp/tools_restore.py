"""MCP tools ``restore_draft`` and ``duplicate_draft``: how a post comes back to the
drafts (the app's Archive → Restore and its
Duplicate). ``/api/v1/drafts/{post_id}/restore`` and ``…/duplicate`` run the
same operations. The SURFACE; the work is ``restore_ops.py``.
"""

from __future__ import annotations

from functools import partial

import anyio.to_thread

from app.mcp import restore_ops
from app.mcp.auth import resolve_caller
from app.mcp.common import parse_idempotency_key, parse_uuid
from app.mcp.registry import SCOPE_DRAFTS, ToolClass, mcp_tool
from app.mcp.tools_drafts import IdempotencyKey, PostId
from app.mcp.tools_removal import post_target


@mcp_tool(
    title="Restore an archived post",
    destructive=True,  # Drops the cancelled delivery rows the archive left (a draft keeps none).
    scope=SCOPE_DRAFTS,
    tool_class=ToolClass.WRITE,
    idempotent=True,
    extract_targets=post_target,
)
async def restore_draft(post_id: PostId) -> dict:
    """Bring an archived post back to the drafts, as the Archive's Restore does: a draft again, dated its cancelled delivery's time (none: its own day, or today when that is past), nothing scheduled again. Answers the draft.

    A post that went out is refused `conflict` (`duplicate_draft` copies it), as is a scheduled one. Already a draft: success.
    """
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(restore_ops.restore, caller, parse_uuid(post_id, "post_id"))


@mcp_tool(
    title="Duplicate a post",
    scope=SCOPE_DRAFTS,
    tool_class=ToolClass.WRITE,
    extract_targets=post_target,
)
async def duplicate_draft(post_id: PostId, idempotency_key: IdempotencyKey = None) -> dict:
    """Copy any post (draft, scheduled, published or archived) into a new draft, as the app's Duplicate does: parts, each part's media and alt text, labels, account settings; no schedule or reply target. A card shows the user the whole post; the reply need not repeat it.

    Every stored file is copied or nothing is saved (`storage_unavailable`: retry; `media_library_full`); `media_not_copied` counts source files no longer stored. `idempotency_key`: a retry answers the same copy (`replayed: true`, no `media_not_copied`).
    """
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(partial(
        restore_ops.duplicate, caller, parse_uuid(post_id, "post_id"), parse_idempotency_key(idempotency_key),
    ))
