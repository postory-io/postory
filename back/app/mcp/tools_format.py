"""MCP tool: ``format_post`` — fix and format a draft or a text.

The chat card's Format for an AI app: the same formatter, rules and price (the post
assistant's, stated in the docstring, no confirmation: product decision 3.8). The work
is ``mcp/format_ops.py``; ``/api/v1`` runs the same operation
(``POST /posts/{post_id}/format``, ``POST /format``).
"""

from __future__ import annotations

from typing import Annotated, Literal, Optional

from pydantic import Field

from app.mcp import format_ops
from app.mcp.auth import resolve_caller
from app.mcp.common import parse_uuid
from app.mcp.draft_inputs import PART_TEXT_CAP
from app.mcp.registry import SCOPE_DRAFTS, ToolClass, mcp_tool
from app.mcp.tools_drafts import _post_target

from app.services.llm.local_ai_access import advertised_source_type

#: Its choices as advertised here: the API and the providers this installation can run.
FormatSource = advertised_source_type()

FormatAction = Literal["fix-format", "format", "grammar"]
OptionalPostId = Annotated[Optional[str], Field(max_length=36)]
FormatText = Annotated[Optional[str], Field(max_length=PART_TEXT_CAP)]


@mcp_tool(
    title="Fix and format a post",
    scope=SCOPE_DRAFTS,
    tool_class=ToolClass.WRITE,
    # Formatting overwrites the draft's text (the overwrite hint).
    destructive=True,
    # Several texts formatted in parallel by the model, then the save.
    timeout_s=30,
    extract_targets=_post_target,
)
async def format_post(
    post_id: OptionalPostId = None,
    text: FormatText = None,
    action: FormatAction = "fix-format",
    ai_source: FormatSource = "api",
) -> dict:
    """Fix typos and grammar and lay out a post by the user's format rules.[$ 3 credits when
    something changed, else free.$] Exactly one of `post_id` (a draft or scheduled post: every
    part and account version formatted and saved) or `text` (returned, not saved). `action`:
    `format` = layout only, `grammar` = fixes only. Refusals: [$`credit_limit`, $]`draft_changed`
    (saved elsewhere meanwhile[$; free$]), `conflict` (archived), `already_publishing`.
    """
    caller = resolve_caller()
    return await format_ops.run(
        caller,
        post_id=parse_uuid(post_id, "post_id") if post_id else None,
        text=text,
        action=action,
        ai_source=ai_source,
    )
