"""MCP tools ``get_publish_settings`` and ``update_publish_settings``: one account's
posting slots (the account page's slot editor, its on/off switch) and its finisher
(the composer's closing part after every thread), PROJECT
``GET`` / ``PATCH /api/v1/accounts/{connection_id}/publish-settings`` run
the same operations. The SURFACE; the work is ``publish_settings_ops.py``.

The write needs ``postory:publish``: a finisher is read when a delivery sends, so
a change reaches posts already queued, and the slots decide when the queue and a
feed's auto-publish send — both change what goes out with no further publish step.
"""

from __future__ import annotations

from functools import partial
from typing import Annotated, Optional

import anyio.to_thread
from pydantic import Field

from app.mcp import publish_settings_ops
from app.mcp.auth import resolve_caller
from app.mcp.common import parse_uuid
from app.mcp.input_validation import InputModel
from app.mcp.ratelimit import RateClass
from app.mcp.registry import SCOPE_PUBLISH, SCOPE_READ, ToolClass, mcp_tool
from app.schemas.connection_publish_prefs import MAX_FINISHER_MIN_PARTS
from app.schemas.post import MAX_FIRST_COMMENT_CHARS
from app.services.publish.queue import MAX_SLOTS

ConnectionId = Annotated[Optional[str], Field(max_length=36)]


class Slot(InputModel):
    weekday: int = Field(ge=0, le=6, description="0 Monday .. 6 Sunday")
    time: str = Field(max_length=5, description="HH:MM, 24-hour")


@mcp_tool(scope=SCOPE_READ, tool_class=ToolClass.READ, title="Get an account's slots and finisher")
async def get_publish_settings(connection_id: ConnectionId = None) -> dict:
    """One account's saved slots and finisher, to show or change (`update_publish_settings`): `slots` (`enabled`; `source` `user` saved, else defaults; `weekly` in `tz`) and `finisher` (`supported`, `enabled`, `text`, `delay_seconds`, `min_parts`), the part sent after every thread of `min_parts`+ parts. Free."""
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(
        publish_settings_ops.read, caller, parse_uuid(connection_id, "connection_id"),
    )


@mcp_tool(
    # A publish-class write: AI-app publishing switched off stops it too.
    scope=SCOPE_PUBLISH, tool_class=ToolClass.PUBLISH, rate_class=RateClass.WRITE, destructive=True, idempotent=True,
    open_world=True, title="Update an account's slots and finisher",
)
async def update_publish_settings(
    connection_id: Annotated[str, Field(max_length=36)],
    slots: Annotated[Optional[list[Slot]], Field(max_length=MAX_SLOTS)] = None,
    slots_enabled: Optional[bool] = None,
    finisher_text: Annotated[Optional[str], Field(max_length=MAX_FIRST_COMMENT_CHARS)] = None,
    finisher_enabled: Optional[bool] = None,
    finisher_delay_seconds: Optional[int] = None,
    finisher_min_parts: Annotated[Optional[int], Field(ge=1, le=MAX_FINISHER_MIN_PARTS)] = None,
) -> dict:
    """Change an account's slots or finisher as its page does; only what is sent changes. `slots` replaces the weekly times (`[]`: defaults); `slots_enabled` false turns its queue off, times kept. The finisher is read at send, so queued posts get it: `finisher_text` (`""` clears; within the post limit), `finisher_enabled` (needs text), `finisher_delay_seconds` (60-7200; 0 none), `finisher_min_parts`. No finisher on the network: `capability_unsupported`. A refusal changes nothing. Answers as `get_publish_settings`, plus `changed`."""
    caller = resolve_caller()
    changes = {
        # MCP hands in models, /api/v1 the body's dicts; the ops check either through the app's model.
        "slots": [s.model_dump() if isinstance(s, Slot) else s for s in slots] if slots is not None else None,
        "slots_enabled": slots_enabled,
        "finisher_text": finisher_text, "finisher_enabled": finisher_enabled,
        "finisher_delay_seconds": finisher_delay_seconds, "finisher_min_parts": finisher_min_parts,
    }
    return await anyio.to_thread.run_sync(partial(
        publish_settings_ops.update, caller, parse_uuid(connection_id, "connection_id"), changes,
    ))
