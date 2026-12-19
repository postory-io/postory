"""MCP tool: ``refresh_voice_profile`` — the app's "Refresh writing profile".

A paid start, so two calls (product decisions 3.6, 3.8): without a token it
prices the rebuild of one account's writing profile (1 credit, the app's price)
and mints a confirmation; after the user's yes the token alone starts it, here
waited for up to :data:`WAIT_S`. One still building answers its run, which
``get_import_run`` follows (a read: polling is no write). The build itself runs
detached from this call (``account_voice.spawn_voice_run``), so a client that
drops the call still has it landed and settled. The DB work is
``mcp/voice_refresh_ops.py``.
"""

from __future__ import annotations

import time

import anyio
import anyio.to_thread

from app.mcp import voice_refresh_ops
from app.mcp.auth import resolve_caller
from app.mcp.common import parse_uuid
from app.mcp.registry import SCOPE_IMPORT, ToolClass, mcp_tool
from app.mcp.tools_import import ConfirmationToken, ConnectionId
from app.mcp.tools_publish import _confirm_free_summary

#: How long the start waits for the build (the tool's timeout is 30 s).
WAIT_S = 25
POLL_S = 1.0
#: The run's statuses once it has landed.
_LANDED = ("completed", "failed", "cancelled", "partial")


def _charged_summary(result) -> dict:
    """What the call charged, into the audit row (a NUMBER). A replay or a joined
    run charged nothing on this call: its run's charge is the first call's."""
    if not isinstance(result, dict):
        return {}
    if result.get("replayed") or result.get("joined"):
        return {"credits_charged": 0.0}
    value = result.get("credits_charged")
    return {"credits_charged": value} if isinstance(value, (int, float)) else {}


async def _wait(caller, body: dict, seconds: float) -> dict:
    """Read the run until it lands or ``seconds`` pass."""
    deadline = time.monotonic() + max(0.0, seconds)
    run_id = parse_uuid(body["run_id"], "run_id")
    while body.get("status") not in _LANDED and time.monotonic() < deadline:
        await anyio.sleep(POLL_S)
        body = {
            **{k: body[k] for k in ("joined", "replayed") if k in body},
            **await anyio.to_thread.run_sync(voice_refresh_ops.read, caller, run_id),
        }
    return body


@mcp_tool(
    title="Rebuild an account's writing profile",
    scope=SCOPE_IMPORT,
    tool_class=ToolClass.IMPORT,
    # It overwrites the automatic profile and bio, and spends a credit.
    destructive=True,
    summarize_args=_confirm_free_summary,
    summarize_result=_charged_summary,
    # The start waits up to WAIT_S; the class default of 20 s would cut it short.
    timeout_s=30,
)
async def refresh_voice_profile(
    connection_id: ConnectionId = None,
    confirmation_token: ConfirmationToken = None,
) -> dict:
    """Rebuild one {archive_networks} account's writing profile: a model writes
    its automatic profile and bio again from the newest posts (10+).[$ 1 credit,
    as in the app;|$] [$two|Two$] calls.

    **1. [$Price|Quote$]** (no token; `connection_id`, else the default account):
    [$`price_credits`, `balance_credits`, $]`writing_profile_built_at`, `replaces`,
    `keeps`, `confirmation_token`.[$ Nothing charged.$] Show [$the price and
    `replaces`|`replaces`$].

    **2. Start**: only the token, after the user's explicit yes in this chat
    (single-use, 10 min). Waits ~25 s: `run_id`, `status` (`completed`,
    `failed`; else `get_import_run` follows it)[$, `credits_charged` (1 only if
    built)$]. `get_voice_profile` reads the profile.

    A running rebuild is joined (`joined`). Refusals: `voice_needs_posts`[$,| and$]
    `import_active`[$, `credit_limit` (give `buy_url` only if present)$]. The same
    token again: `replayed`[$, never charged twice$].
    """
    caller = resolve_caller()
    conn_uuid = parse_uuid(connection_id, "connection_id")
    if not confirmation_token:
        return await anyio.to_thread.run_sync(voice_refresh_ops.quote, caller, conn_uuid)
    body, execute = await anyio.to_thread.run_sync(
        voice_refresh_ops.start, caller, confirmation_token, conn_uuid,
    )
    if execute:
        from app.services.account_voice import spawn_voice_run

        spawn_voice_run(execute)
    return await _wait(caller, body, WAIT_S)
