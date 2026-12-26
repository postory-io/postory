"""MCP tools: one network's posting rules, the networks
Postory posts to (``list_networks``), and a new choice
of an account's own setting.

``get_platform_rules`` reads the network registry (``services/networks``)
through ``platform_rules_ops`` — the numbers ``preflight_publish`` enforces —
and, for one account, its own choices (``account_choices_ops.read``).
On the base scope: a draft needs them before any account data is read.
``create_account_choice`` makes one choice on the user's account
(``account_choices_ops.create``): visible there, so a publish-class write.
"""

from __future__ import annotations

from functools import partial
from typing import Annotated, Optional

import anyio.to_thread
from pydantic import BeforeValidator, Field

from app.mcp import account_choices_ops, platform_rules_ops
from app.mcp.auth import resolve_caller
from app.mcp.common import parse_uuid
from app.mcp.ratelimit import RateClass
from app.mcp.registry import SCOPE_PUBLISH, SCOPE_READ, ToolClass, mcp_tool
from app.services.networks.settings_models import ACCOUNT_CHOICE_LABEL_MAX


def _stripped(value):
    """A name's spaces around it are trimmed before its length is checked (as the web's board form)."""
    return value.strip() if isinstance(value, str) else value


@mcp_tool(scope=SCOPE_READ, tool_class=ToolClass.READ, title="Get platform rules")
async def get_platform_rules(
    platform: Annotated[str, Field(max_length=20)],
    connection_id: Annotated[Optional[str], Field(max_length=36)] = None,
) -> dict:
    """What a post on one network may hold (`platform`: {publish_ids}).
    Read it before writing a post there.

    With `connection_id` (from `list_accounts`, on that platform) the answer is
    that account's: X `tier` (premium, free or unknown) sets `text.limit`
    (280 free, 25,000 Premium); `publish_limit` is what publishing refuses past.

    Returns `text` (`limit` per part, `unit`, `counting_note`), `thread`
    (`state`, `max_parts`), `links` (`max_per_part`, `allowed_in_first_part`),
    `media` (counts per part, types, byte, video and audio limits), `capabilities`
    (each available, needs_reconnect, not_available_yet or unsupported) and
    `settings_schema` (JSON Schema of the account's post settings, or null).
    A field with `x-postory-options` takes the account's own choice: with
    `connection_id`, `account_choices` lists them per field (`options`
    [{value, label}], or null and `error` saying what failed; `can_create`:
    `create_account_choice`). A field with `x-postory-remembered`, left out, takes
    the account's last choice. Reads only.
    """
    caller = resolve_caller()
    conn_uuid = parse_uuid(connection_id, "connection_id")
    return await anyio.to_thread.run_sync(
        platform_rules_ops.run, caller, platform, conn_uuid
    )


@mcp_tool(scope=SCOPE_READ, tool_class=ToolClass.READ, title="List networks")
async def list_networks() -> dict:
    """Networks Postory posts to now: `network` (the id tools take), `label`,
    `text_limit`, `thread`, `post_types`, `capabilities`. Reads only.
    """
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(platform_rules_ops.list_networks, caller)


@mcp_tool(
    # It makes something public on the user's network account: AI-app publishing switched off stops it.
    scope=SCOPE_PUBLISH, tool_class=ToolClass.PUBLISH, rate_class=RateClass.WRITE, idempotent=True,
    open_world=True, timeout_s=30.0, title="Create an account choice",
)
async def create_account_choice(
    connection_id: Annotated[str, Field(max_length=36)],
    field: Annotated[str, Field(max_length=40)],
    name: Annotated[str, BeforeValidator(_stripped), Field(min_length=1, max_length=ACCOUNT_CHOICE_LABEL_MAX)],
) -> dict:
    """Make a new choice of an account's setting on its network (`field`: an
    `account_choices` field with `can_create`; `name`: 1-50 characters). It is
    public on the user's account: only when the user asks. That name already
    there (any case): `already_exists: true`, none made. No new choices for the
    field: `capability_unsupported`. Answers `choice` ({value, label}) for
    `network_settings`.
    """
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(partial(
        account_choices_ops.create, caller, parse_uuid(connection_id, "connection_id"), field, name,
    ))
