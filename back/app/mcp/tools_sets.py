"""MCP tools ``list_sets``, ``save_set`` and ``delete_set``: the user's Sets —
saved starting points for a new post (accounts, their post settings, starter
text, first comment, labels, Auto-plug), as the composer's "Save as set" makes
them. ``/api/v1/sets`` runs the same operations;
``create_draft set`` starts a draft from one.

``list_sets`` is a READ on the base scope, free. ``save_set`` (WRITE: from a
draft, or from its fields, no post needed) and
``delete_set`` (DELETE, destructive: posts made from it stay) sit on
``postory:drafts``. The run is ``mcp/set_ops.py`` over ``services/post_sets.py``.
"""

from __future__ import annotations

from functools import partial
from typing import Annotated, Optional

import anyio.to_thread
from pydantic import Field

from app.mcp import draft_network_settings, set_ops
from app.mcp.auth import resolve_caller
from app.mcp.common import invalid_argument, parse_uuid
from app.mcp.draft_inputs import MAX_DRAFT_ACCOUNTS, PART_TEXT_CAP, AccountId, NetworkSettingsParam, PartDelay
from app.mcp.draft_params import comment_params
from app.mcp.registry import SCOPE_DRAFTS, SCOPE_READ, ToolClass, mcp_tool
from app.mcp.set_ops import SetName, SetRef
from app.models.post_label import MAX_LABEL_NAME_CHARS, MAX_LABELS_PER_POST
from app.schemas.post import MAX_FIRST_COMMENT_CHARS
from app.services.post_delivery_validation import MAX_PARTS

PostId = Annotated[str, Field(max_length=36)]
SetAccounts = Annotated[Optional[list[AccountId]], Field(max_length=MAX_DRAFT_ACCOUNTS)]
SetParts = Annotated[
    Optional[list[Annotated[str, Field(max_length=PART_TEXT_CAP)]]],
    Field(max_length=MAX_PARTS, description="Parts: the starter text, one string a part."),
]
SetLabels = Annotated[
    Optional[list[Annotated[str, Field(max_length=MAX_LABEL_NAME_CHARS)]]], Field(max_length=MAX_LABELS_PER_POST)
]
FirstComment = Annotated[Optional[str], Field(max_length=MAX_FIRST_COMMENT_CHARS)]


@mcp_tool(scope=SCOPE_READ, tool_class=ToolClass.READ, title="List sets")
async def list_sets() -> dict:
    """The user's Sets by name: each `id`, `name`, `accounts` (`connected: false`: dropped on use) and its setup (`parts`, `first_comment`, `labels`, `plug`, each account's `network_settings`); `limit`. `create_draft set` starts a draft from one. Free."""
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(partial(set_ops.run_list, caller))


@mcp_tool(scope=SCOPE_DRAFTS, tool_class=ToolClass.WRITE, destructive=True, title="Save a set")
async def save_set(
    post_id: Optional[PostId] = None,
    name: Optional[SetName] = None,
    replace: bool = False,
    set: Optional[SetRef] = None,
    connection_ids: SetAccounts = None,
    network_settings: NetworkSettingsParam = None,
    parts: SetParts = None,
    first_comment: FirstComment = None,
    first_comment_delay_seconds: PartDelay = None,
    labels: SetLabels = None,
) -> dict:
    """Make or change a Set; no post needed. New: `name`, `connection_ids` (in order, first = primary) and any other field. Change: `set` (id or name) and only what changes; `name` renames it; `connection_ids` is the whole new list; `parts: []`, `labels: []`, `first_comment: ""` clear. Or save a draft as it is (its Auto-plug too): `post_id` and `name`. Never media or a time. `replace: true` overwrites the Set of that name; else `set_name_taken` (`set_id`). Refused `set_limit_reached` (50), `set_too_many_accounts` (10)."""
    caller = resolve_caller()
    if connection_ids is not None and not connection_ids:
        raise invalid_argument("connection_ids is empty: a set needs at least one account.")
    changes = {
        "account_ids": [parse_uuid(one, f"connection_ids[{i}]") for i, one in enumerate(connection_ids)]
        if connection_ids is not None else None,
        "settings": draft_network_settings.parse(network_settings),
        "parts": parts,
        "labels": labels,
        **comment_params(first_comment, first_comment_delay_seconds),
    }
    return await anyio.to_thread.run_sync(partial(
        set_ops.run_save, caller, parse_uuid(post_id, "post_id") if post_id else None, name, replace, set, changes,
    ))


@mcp_tool(scope=SCOPE_DRAFTS, tool_class=ToolClass.DELETE, destructive=True, title="Delete a set")
async def delete_set(set: SetRef) -> dict:
    """Delete a Set (id or name); posts made from it stay."""
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(partial(set_ops.run_delete, caller, set))
