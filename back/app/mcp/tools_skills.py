"""MCP tools ``list_skills``, ``save_skill`` and ``delete_skill``: the user's skills
(saved instructions, Settings → Skills), so "apply my skill X to this text" in an AI
app follows it. ``/api/v1/skills`` runs the same
operations.

``list_skills`` is a READ on the base scope, free: one skill answers its
instructions in full, so the client model applies it itself; the list leaves them out. ``save_skill`` (WRITE)
and ``delete_skill`` (DELETE, destructive) sit on ``postory:drafts`` as every
write of the user's Postory content does. ``generate_post`` takes
``skills`` and ``generate_image`` ``skill``. The run is ``mcp/skill_ops.py``.
"""

from __future__ import annotations

from functools import partial
from typing import Annotated, Optional

import anyio.to_thread
from pydantic import Field

from app.mcp import card_host, skill_ops
from app.mcp.auth import resolve_caller
from app.mcp.registry import SCOPE_DRAFTS, SCOPE_READ, ToolClass, mcp_tool
from app.mcp.skill_ops import SavedKind, SkillRef
from app.schemas.skill import (
    SKILL_DESCRIPTION_MAX,
    SKILL_INSTRUCTIONS_MAX,
    SKILL_NAME_MAX,
    SKILL_SLUG_MAX,
)

Name = Annotated[Optional[str], Field(max_length=SKILL_NAME_MAX)]
Slug = Annotated[Optional[str], Field(max_length=SKILL_SLUG_MAX + 1)]
Description = Annotated[Optional[str], Field(max_length=SKILL_DESCRIPTION_MAX)]
Instructions = Annotated[Optional[str], Field(max_length=SKILL_INSTRUCTIONS_MAX)]

CoverId = Annotated[Optional[str], Field(max_length=36)]


@mcp_tool(scope=SCOPE_READ, tool_class=ToolClass.READ, title="List skills")
async def list_skills(skill: SkillRef = None, part: Annotated[Optional[str], Field(max_length=64)] = None) -> dict:
    """The user's skills (saved instructions): `id`, `slug`, `name`, `kind` (general: all; image, video: only those), `description` (when to use), `auto_apply` (picked by `description`; false: only by /slug), `always` (on all work of its kind), `enabled`, `customized` (an edited default), `cover_asset_id`, `cover_url`. Free.

    `built_in`: Postory's own, read-only: `video-director`, how to make an avatar, a place, a script and a UGC, ad or other video here, step by step. `skill` (id or slug): that one, with `instructions` and `parts`; `part` (a key): its text; unknown: `not_found` listing `skills`. To apply one to text you write, read it by `skill` and follow its instructions. To have Postory write with one, when the user asks: `generate_post` `skills`[$, paid$].
    """
    caller = resolve_caller()
    body = await anyio.to_thread.run_sync(partial(
        skill_ops.run_list, caller, skill, part, await card_host.tool_client_renders_cards() if skill else None))
    # The steps of a video start with a picture, and ChatGPT takes that message itself (``card_host.CHATGPT_MENTION``).
    return {**body, "chatgpt_note": card_host.CHATGPT_MENTION} if skill and await card_host.caller_is_chatgpt() else body


@mcp_tool(scope=SCOPE_DRAFTS, tool_class=ToolClass.WRITE, destructive=True,
          title="Save a skill")
async def save_skill(
    skill: SkillRef = None,
    name: Name = None,
    slug: Slug = None,
    description: Description = None,
    instructions: Instructions = None,
    kind: Optional[SavedKind] = None,
    auto_apply: Optional[bool] = None,
    always: Optional[bool] = None,
    enabled: Optional[bool] = None,
    cover_asset_id: CoverId = None,
) -> dict:
    """Create or change a skill: `skill` (id or slug) changes only the fields given. New: `name` and `instructions`, `description` when it applies; `slug` (kebab-case) else from the name; `kind` default general; `auto_apply` false: only by /slug; `always` true: applied to all work of its kind; `enabled` false: off; `cover_asset_id`: a `list_media_library` image, "" removes it. At most 50; a slug taken: `conflict`."""
    caller = resolve_caller()
    changes = {"name": name, "slug": slug, "description": description, "instructions": instructions,
               "kind": kind, "auto_apply": auto_apply, "always": always, "enabled": enabled, "cover_asset_id": cover_asset_id}
    return await anyio.to_thread.run_sync(partial(skill_ops.run_save, caller, skill, changes))


@mcp_tool(scope=SCOPE_DRAFTS, tool_class=ToolClass.DELETE, destructive=True, title="Delete a skill")
async def delete_skill(skill: Annotated[str, Field(max_length=65)]) -> dict:
    """Delete a skill (id or slug), permanently; a default: `conflict`."""
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(partial(skill_ops.run_delete, caller, skill))
