"""MCP tools ``list_labels``, ``save_label`` and ``delete_label``: the user's post
labels (the app's tags), as the calendar and the composer make, rename, recolour and
delete them. ``/api/v1/labels`` runs the same
operations; ``create_draft`` / ``update_draft`` put labels on a post by name.

``list_labels`` is a READ on the base scope, free. ``save_label`` (WRITE) and
``delete_label`` (DELETE, destructive: the label leaves every post, the posts stay)
sit on ``postory:drafts``. The run is ``mcp/label_ops.py`` over ``services/post_labels.py``.
"""

from __future__ import annotations

from functools import partial
from typing import Optional

import anyio.to_thread

from app.mcp import label_ops
from app.mcp.auth import resolve_caller
from app.mcp.label_ops import LabelColor, LabelName, LabelRef
from app.mcp.registry import SCOPE_DRAFTS, SCOPE_READ, ToolClass, mcp_tool


@mcp_tool(scope=SCOPE_READ, tool_class=ToolClass.READ, title="List labels")
async def list_labels() -> dict:
    """The user's post labels (the app's tags), by name: `id`, `name`, `color`; also `colors`, `default_color`, `limit`. create_draft and update_draft put them on posts by name. Free."""
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(partial(label_ops.run_list, caller))


@mcp_tool(scope=SCOPE_DRAFTS, tool_class=ToolClass.WRITE, destructive=True, title="Save a label")
async def save_label(
    label: Optional[LabelRef] = None,
    name: Optional[LabelName] = None,
    color: Optional[LabelColor] = None,
) -> dict:
    """Create a post label (the app's tag), or rename and/or recolour one: `label` (id or name, any case); omitted: a new one (`name` needed). `color`: idle gray (default), ink black, spot lime, spot-2 teal, run green, wait amber, block red, surface-lavender purple, surface-mint dark green, surface-sage gray-green, surface-blush brick. Refused `label_name_taken` (`label_id`), `label_limit_reached`, `label_name_invalid` (blank); unknown `label`: `not_found` listing `labels`."""
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(partial(label_ops.run_save, caller, label, name, color))


@mcp_tool(scope=SCOPE_DRAFTS, tool_class=ToolClass.DELETE, destructive=True, title="Delete a label")
async def delete_label(label: LabelRef) -> dict:
    """Delete a post label (id or name): it leaves every post that carried it; the posts stay."""
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(partial(label_ops.run_delete, caller, label))
