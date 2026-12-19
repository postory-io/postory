"""MCP tools: how a draft leaves the workspace — archive. Delete is REST's.

This module is the SURFACE (schema, docstrings, parsing) and
``removal_ops.py`` the operation.

"Remove" or "delete" a post means ARCHIVE it, and the agent then tells the user
"Post was moved to archive". The archive is the web app's own — the post lands
in the Archive, where the user (or ``restore_draft``, ``tools_restore.py``)
restores it.

A permanent delete is only by the user's own hand: the REST API may, MCP and
the agent may not. ``delete_draft`` is no MCP tool since MCP 2.0.0; its body
below is the REST-only operation of ``DELETE /api/v1/drafts/{post_id}``
(registered by ``api/routes/v1/drafts_write.py``).
"""

from __future__ import annotations

from uuid import UUID

import anyio.to_thread

from app.mcp import removal_ops
from app.mcp.auth import resolve_caller
from app.mcp.common import parse_uuid
from app.mcp.registry import SCOPE_DRAFTS, ToolClass, mcp_tool
from app.mcp.tools_drafts import PostId


def post_target(kwargs: dict, _result) -> dict:
    """``target_post_id`` for the audit row."""
    raw = kwargs.get("post_id")
    try:
        return {"target_post_id": UUID(str(raw))} if raw else {}
    except ValueError:
        return {}


@mcp_tool(
    title="Archive a draft",
    destructive=True,  # Removes it from active drafts; undo is not a false hint.
    # The archive is internal; restore remains available. The destructive
    # hint describes removal, not a Postory confirmation requirement.
    scope=SCOPE_DRAFTS,
    tool_class=ToolClass.WRITE,
    extract_targets=post_target,
)
async def archive_draft(post_id: PostId) -> dict:
    """Move one draft to the archive. This is what "remove" or "delete" means.

    One that never went out stays in Postory's Archive and `restore_draft` brings it
    back; no tool deletes for good: only the user can, by hand in the Postory Archive
    (the answer's `archive_url`).
    One that went out is not restored: `duplicate_draft` copies it.

    Drafts only: a scheduled post is refused (cancel the delivery with
    `cancel_scheduled` first, then archive), as is a draft with a queued,
    failed or in-flight delivery. One already archived returns success. One
    post per call; several: `bulk_drafts` (action `archive`, max 10).
    """
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(
        removal_ops.archive, caller, parse_uuid(post_id, "post_id")
    )


async def delete_draft(post_id: PostId) -> dict:
    """Delete one post PERMANENTLY, with its attachments — REST only.

    The body of ``DELETE /api/v1/drafts/{post_id}`` (``v1_invoke.api_operation``
    in ``drafts_write.py``); never an MCP tool. Takes a draft
    or an archived post that never went out; a post that was ever published is
    refused whatever its status — a published post sent Back to Draft too (its
    row and delivery history are the only record it went out) — as are a
    scheduled post and any queued, failed or in-flight delivery.
    """
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(
        removal_ops.delete, caller, parse_uuid(post_id, "post_id")
    )
