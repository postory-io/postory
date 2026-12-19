"""MCP tools ``get_instructions`` and ``update_instructions``: the user's AI
instructions as Settings → AI instructions and each account's page hold them.
``GET`` / ``PATCH /api/v1/instructions`` run
the same operations. The SURFACE; the work is ``instructions_ops.py``.

``get_instructions`` returns user text as saved settings, to show or change;
drafting follows ``get_voice_profile``'s ``writer_instructions``
(``engineering.md`` § Conventions).
"""

from __future__ import annotations

from functools import partial
from typing import Annotated, Optional

import anyio.to_thread
from pydantic import Field

from app.mcp import instructions_ops
from app.mcp.auth import resolve_caller
from app.mcp.common import parse_uuid
from app.mcp.registry import SCOPE_DRAFTS, SCOPE_READ, ToolClass, mcp_tool
from app.schemas.connectors import MAX_VOICE_PROFILE_CHARS
from app.schemas.creator_settings import MAX_INSTRUCTIONS_CHARS

Text = Annotated[Optional[str], Field(max_length=MAX_INSTRUCTIONS_CHARS)]
ProfileText = Annotated[Optional[str], Field(max_length=MAX_VOICE_PROFILE_CHARS)]
Language = Annotated[Optional[str], Field(max_length=64)]
ConnectionId = Annotated[Optional[str], Field(max_length=36)]


@mcp_tool(scope=SCOPE_READ, tool_class=ToolClass.READ, title="Get AI instructions")
async def get_instructions() -> dict:
    """The user's saved AI instructions, to show or change (`update_instructions`): `writer` (how Postory writes posts) and `assistant` (how its chat answers), each `{text, enabled}`; per account its own `instructions`, `use_writing_profile` (drafts fit its writing profile), `writing_profile_ready`, `bio`, `writing_profile` (`{text, source}`: `user` or `auto`) and `posting_language` (`{language, source}`: `user`, `posts`, null). Free. Drafting follows `get_voice_profile`'s `writer_instructions`."""
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(instructions_ops.read, caller)


@mcp_tool(
    scope=SCOPE_DRAFTS, tool_class=ToolClass.WRITE, destructive=True, idempotent=True,
    title="Update AI instructions",
)
async def update_instructions(
    writer: Text = None,
    writer_enabled: Optional[bool] = None,
    assistant: Text = None,
    assistant_enabled: Optional[bool] = None,
    connection_id: ConnectionId = None,
    account_instructions: Text = None,
    use_writing_profile: Optional[bool] = None,
    bio: Text = None,
    writing_profile: ProfileText = None,
    posting_language: Language = None,
) -> dict:
    """Change the user's AI instructions; only what is sent changes. A text replaces that whole text (`""` clears it, max 2,000 characters) and switches nothing: `writer_enabled` / `assistant_enabled` do. The account fields need `connection_id`. `use_writing_profile` on needs [$a plan with it (`plan_required`) and $]a ready profile (`writing_profile_not_ready`, with `settings_url`). `bio` (About you, max 2,000), `writing_profile` (max 4,000) and `posting_language` become the user's own; `""` hands each back to what Postory reads from the account. A refusal changes nothing; a value already so is success. Answers as `get_instructions`, plus `changed`."""
    caller = resolve_caller()
    changes = {
        "writer": writer, "writer_enabled": writer_enabled,
        "assistant": assistant, "assistant_enabled": assistant_enabled,
        "connection_id": parse_uuid(connection_id, "connection_id"),
        "account_instructions": account_instructions, "use_writing_profile": use_writing_profile,
        "bio": bio, "writing_profile": writing_profile, "posting_language": posting_language,
    }
    body = await anyio.to_thread.run_sync(partial(instructions_ops.update, caller, changes))
    instructions_ops.start_language_reads(body)
    return body
