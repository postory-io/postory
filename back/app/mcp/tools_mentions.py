"""MCP tool: who a post on one account may @-mention.

``search_mentions`` runs ``services/mentions.search`` — the web composer's
search. X candidates from the account's archive (the authors of replies it
received and of posts it answered) need ``postory:data``; without it X answers
only the exact handle check. Reads only.
"""

from __future__ import annotations

from typing import Annotated, Optional

import anyio.to_thread
from pydantic import Field

from app.mcp.accounts import _one_account, publish_platforms, require_network_open
from app.mcp.auth import resolve_caller
from app.mcp.common import parse_uuid
from app.mcp.default_account import account_ref
from app.mcp.errors import McpFailure
from app.mcp.registry import SCOPE_DATA, SCOPE_READ, ToolClass, mcp_tool


def _platforms(platform: Optional[str]) -> tuple[str, ...]:
    if platform is None or not platform.strip():
        return publish_platforms()
    name = platform.strip().lower()
    if name not in publish_platforms():
        require_network_open(name)
        raise McpFailure(
            "platform must be one of the networks Postory publishes to.",
            code="invalid_argument",
            platforms=list(publish_platforms()),
        )
    return (name,)


def _resolve(db, caller, platform: Optional[str], connection_id):
    platforms = _platforms(platform)
    # A named account is looked up on every network, so another platform's is
    # refused by name rather than as not found.
    account = _one_account(
        db, caller, connection_id, platforms=publish_platforms() if connection_id else platforms
    )
    if account.platform not in platforms:
        raise McpFailure(
            "connection_id is an account on another platform.",
            code="invalid_argument",
            account_platform=account.platform,
        )
    return account


@mcp_tool(scope=SCOPE_READ, tool_class=ToolClass.READ, open_world=True, title="Search mentions")
async def search_mentions(
    query: Annotated[str, Field(min_length=1, max_length=64)],
    platform: Annotated[Optional[str], Field(max_length=20)] = None,
    connection_id: Annotated[Optional[str], Field(max_length=36)] = None,
) -> dict:
    """Accounts to @-mention in a post: `query` is the text after `@`; the
    account is `connection_id` (from `list_accounts`) or `platform`.

    Returns `state` (available on {networks_with:mention_search}) and up to
    10 `results`: `handle` (write `@handle` whole, e.g. name.bsky.social),
    `display_name`, `avatar_url`, `verified`. X: people in the account's
    archive, then the exact handle. Reads only.
    """
    from app.database import SessionLocal
    from app.services import mentions

    caller = resolve_caller()
    conn_uuid = parse_uuid(connection_id, "connection_id")
    db = SessionLocal()
    try:
        account = await anyio.to_thread.run_sync(_resolve, db, caller, platform, conn_uuid)
        ref = account_ref(account)
        found = await mentions.search(
            db, account, query, mentions.MAX_RESULTS, with_archive=SCOPE_DATA in caller.scopes
        )
    finally:
        await anyio.to_thread.run_sync(db.close)
    return {"account": ref, **found.as_dict()}
