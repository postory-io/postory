"""MCP tools ``list_elements``, ``save_element`` and ``delete_element``: the user's
Elements (Settings → Elements: saved texts and images, each called by ``@slug``).
``/api/v1/elements`` runs the same operations.

``list_elements`` is a READ on the base scope, free. ``save_element`` (WRITE) and
``delete_element`` (DELETE, destructive) sit on ``postory:drafts``, as the skills'
tools do. The run is ``mcp/element_ops.py``.
"""

from __future__ import annotations

from functools import partial
from typing import Annotated

import anyio.to_thread
from pydantic import Field

from app.mcp import element_ops
from app.mcp.auth import resolve_caller
from app.mcp.element_ops import (
    AssetIds, CategoryArg, CharacterRefs, ItemRef, LocationRefs, Name, PropRefs, Slug, Text, VoiceRef,
)
from app.mcp.registry import SCOPE_DRAFTS, SCOPE_READ, ToolClass, mcp_tool
from app.schemas.element import ELEMENT_SLUG_MAX


@mcp_tool(scope=SCOPE_READ, tool_class=ToolClass.READ, title="List the elements")
async def list_elements(item: ItemRef = None) -> dict:
    """The user's elements: texts and files saved to reuse: `id`, `slug`, `name`, `category`, `text`, `images` (`asset_id` of a library file, `url`, `media_type`; `available` false: file deleted); links `voice`, `locations`, `props`, `characters`. `@slug` in the user's words or a skill stands for that item's `text`. In text you write, put the `text` itself; `generate_post` reads `@slug`. Free. The user sees a card with their pictures: never relist them.

    `item` (id or slug): that one only; unknown: `not_found` listing `items`.
    """
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(partial(element_ops.run_list, caller, item))


@mcp_tool(scope=SCOPE_DRAFTS, tool_class=ToolClass.WRITE, destructive=True,
          title="Save an element")
async def save_element(
    item: ItemRef = None,
    name: Name = None,
    slug: Slug = None,
    category: CategoryArg = None,
    text: Text = None,
    asset_ids: AssetIds = None,
    voice: VoiceRef = None,
    locations: LocationRefs = None,
    props: PropRefs = None,
    characters: CharacterRefs = None,
) -> dict:
    """Create an element, or change one: `item` (id or slug) changes only the fields given. New: `name`, with `text`, `asset_ids` or both; `slug` (kebab-case, a letter first) from the name if omitted. `asset_ids`: up to 4 `list_media_library` ids, replacing the item's; with them `category` is required. Links (ids or slugs): a character's `voice` (its videos speak in it), `locations`, `props` (never used unasked); any of these' `characters`; `voice` "" unlinks. At most 100; a slug taken: `conflict`. A card shows it to the user."""
    caller = resolve_caller()
    changes = {"name": name, "slug": slug, "category": category, "text": text, "asset_ids": asset_ids,
               "voice": voice, "locations": locations, "props": props, "characters": characters}
    return await anyio.to_thread.run_sync(partial(element_ops.run_save, caller, item, changes))


@mcp_tool(scope=SCOPE_DRAFTS, tool_class=ToolClass.DELETE, destructive=True, title="Delete an element")
async def delete_element(item: Annotated[str, Field(max_length=ELEMENT_SLUG_MAX + 1)]) -> dict:
    """Delete an element (id or slug), permanently; its images stay in the media library."""
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(partial(element_ops.run_delete, caller, item))
