"""MCP tools for refreshing an account's data in Postory.

The names are the import product's — kept while the Claude directory review
runs (the account-data plan, «…»). What they do is
one **refresh** of one account, cached for an hour
(``x_data.refresh``; the operations are ``import_ops.py``, the runs
``import_runs_ops.py``):

* ``preflight_import`` — the price, whether a refresh now charges it, the
  cache's end and what it fetches. Nothing is minted or started;
* ``start_import`` — the refresh, waited for here (:func:`_await_terminal`);
* ``get_import_run`` / ``list_import_runs`` — the runs (reads, ``postory:data``);
* ``cancel_import`` — stops a refresh; a cancelled one costs 0;
* ``update_import_settings`` — refused: there are no automatic updates.

The import-era arguments are refused by name with their replacement
(``errors.RETIRED_PARAMS``) or accepted and ignored where the refresh already
does what they asked (``errors.HIDDEN_PARAMS``); neither is advertised.
"""

from __future__ import annotations

import functools
from typing import Annotated, Literal, Optional

import anyio.to_thread
from pydantic import Field

from app.mcp import import_ops, import_runs_ops
from app.mcp.auth import resolve_caller
from app.mcp.common import clamp, parse_uuid
from app.mcp.errors import refuse_retired
from app.mcp.registry import (
    SCOPE_DATA,
    SCOPE_IMPORT,
    RateClass,
    ToolClass,
    mcp_tool,
)

ConnectionId = Annotated[Optional[str], Field(max_length=36)]
RunId = Annotated[str, Field(max_length=36)]
#: Retired (a full import's token); declared so a cached catalog is answered.
ConfirmationToken = Annotated[Optional[str], Field(max_length=128)]
Cursor = Annotated[Optional[str], Field(max_length=512)]
#: Retired (one post's thread); declared so a cached catalog is answered.
PostRef = Annotated[str, Field(min_length=1, max_length=200)]

Stream = Literal["posts", "replies", "received_replies"]
#: ``refresh`` and ``voice`` are what runs now; ``connect`` and the import-era
#: kinds are history a list may still hold.
RunKind = Literal[
    "refresh", "voice", "connect", "import", "update", "voice_refresh", "scan", "reset",
]
#: Who started a run (``runs.TRIGGERS``); ``auto``/``mcp_auto``/``scan`` are history.
RunTrigger = Literal[
    "user", "analytics", "chat", "mcp", "connect", "admin", "auto", "mcp_auto", "scan",
]


def _started_summary(result) -> dict:
    """What ``start_import`` charged or held, into the audit row (a NUMBER)."""
    if not isinstance(result, dict):
        return {}
    keys = ("credits_held", "credits_charged") if result.get("status") == "running" else (
        "credits_charged", "credits_held",
    )
    for key in keys:
        value = result.get(key)
        if isinstance(value, (int, float)):
            return {key: value}
    return {}


@mcp_tool(
    scope=SCOPE_IMPORT, tool_class=ToolClass.IMPORT,
    title="[$Price|Quote$] an account data refresh",
)
async def preflight_import(
    connection_id: ConnectionId = None,
    mode: Optional[Literal["update", "import"]] = None,
    streams: Optional[list[Stream]] = None,
    posts_count: Optional[int] = None,
    replies_count: Optional[int] = None,
    received_replies_count: Optional[int] = None,
    post_ids: Annotated[Optional[list[PostRef]], Field(max_length=5)] = None,
) -> dict:
    """[$The price of refreshing|What a refresh of$] the user's {archive_networks} account data
    in Postory (none from {unread_networks})[$| fetches$]. Nothing is started[$ or charged$].

    A refresh (`start_import`) fetches the account as a whole: `what_it_fetches`
    says what.[$ `price` is what one costs (1 credit); `charge_now` is 0 while
    the last refresh is under an hour old (`cached_until`): that data is free.$]
    Reads of data older than an hour refresh it the same way, stated in their
    answer.[$ `credits_available` is the balance; `buy_url` when short, except on ChatGPT.$]
    """
    refuse_retired(
        "preflight_import", posts_count=posts_count, replies_count=replies_count,
        received_replies_count=received_replies_count, post_ids=post_ids,
    )
    import_ops.retired_mode(mode)
    del streams  # a refresh fetches every stream (errors.HIDDEN_PARAMS)
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(
        import_ops.run_preflight, caller, parse_uuid(connection_id, "connection_id"),
    )


async def _await_terminal(caller, run_id, wait_s, body: dict) -> dict:
    """Poll one run until it lands or ``wait_s`` runs out. THE poller.

    ``get_import_run``'s ``wait_s``, ``start_import``'s wait and a read's own
    refresh (``auto_refresh.refresh_before_read``) all use it. The sleep is
    awaited between one-read polls (``import_runs_ops.run_get``), so a waiting
    agent holds no worker thread and no DB session, and the tool's timeout or a
    disconnect ends the wait. ``result`` is present exactly when the run is
    terminal, so it is the terminal test.
    """
    deadline = anyio.current_time() + max(
        0, min(int(wait_s or 0), import_runs_ops.MAX_WAIT_S)
    )
    while "result" not in body and anyio.current_time() < deadline:
        await anyio.sleep(import_runs_ops.POLL_INTERVAL_S)
        body = await anyio.to_thread.run_sync(
            import_runs_ops.run_get, caller, run_id, False
        )
    return body


@mcp_tool(
    title="Refresh account data",
    scope=SCOPE_IMPORT,
    tool_class=ToolClass.IMPORT,
    # It sends Postory's data provider out to the network and spends a credit.
    open_world=True,
    summarize_result=_started_summary,
    # The wait is capped at `MAX_WAIT_S` (25 s); the class default of 20 s
    # would cut it short.
    timeout_s=30,
)
async def start_import(
    connection_id: ConnectionId = None,
    wait_s: Optional[int] = None,
    confirmation_token: ConfirmationToken = None,
    mode: Optional[Literal["update", "import", "metrics"]] = None,
    streams: Optional[list[Stream]] = None,
    post_ids: Annotated[Optional[list[PostRef]], Field(max_length=5)] = None,
    days: Optional[int] = None,
) -> dict:
    """Refresh the user's {archive_networks} account data in Postory[$$]: posts of the last 90 days with their counts (at most 200), the
    profile with its follower count and comments under the last week's posts.

    Under an hour since the last refresh: `cached: true`, that data[$, 0
    credits$]. A refresh already running: `joined: true`[$, no extra charge$].[$
    Otherwise 1 credit, charged only when the data lands (0 on a failure).
    `preflight_import` shows the price first.|
    Otherwise a refresh starts.$]

    Waits up to 25 s (`wait_s`, 0 = return at once). Landed: `status`, `new`
    per stream[$, `credits_charged`$]. Still running: `status: "running"`[$,
    `credits_held` and `charge` (what it costs when it lands)$]; this answer is
    the archive before it lands and `get_import_run` with `run_id` follows it.

    [$`credit_limit`: no credits; `buy_url`, if present, says where to buy. $][$On X an expired
    login does not block it (Postory's data provider); Threads
    `token_expired`: reconnect.|`token_expired` (any network read with the account's own
    login, X too): reconnect. `provider_busy`: X is limiting this server's reads; try again in
    a few minutes.$]
    """
    refuse_retired("start_import", confirmation_token=confirmation_token, post_ids=post_ids)
    import_ops.retired_mode(mode)
    del streams, days  # a refresh fetches every stream (errors.HIDDEN_PARAMS)
    caller = resolve_caller()
    started = await anyio.to_thread.run_sync(
        import_ops.run_start, caller, parse_uuid(connection_id, "connection_id"),
    )
    if started.get("cached"):
        return started
    run_id = parse_uuid(started["run_id"], "run_id")
    body = await anyio.to_thread.run_sync(import_runs_ops.run_get, caller, run_id, False)
    body = await _await_terminal(
        caller, run_id, import_runs_ops.MAX_WAIT_S if wait_s is None else wait_s, body,
    )
    if "result" not in body:
        return import_ops.running_body(started)
    return import_ops.landed_body(started, body)


@mcp_tool(
    title="Cancel a running refresh",
    destructive=True,  # Cancels a stateful job, even though partial data stays.
    scope=SCOPE_IMPORT,
    tool_class=ToolClass.IMPORT,
    # Charged to DELETE, not to IMPORT (`cancel_scheduled`'s precedent): a
    # client at its import cap must still be able to stop the run it started.
    rate_class=RateClass.DELETE,
)
async def cancel_import(run_id: RunId) -> dict:
    """Stop a refresh that is running.[$ A cancelled refresh costs 0 credits.$]

    Takes the `run_id` from `start_import`, `get_import_run` or
    `list_import_runs`; only the user's own runs, anything else is
    `not_found`. One that has not started stops at once; one mid-walk answers
    `cancel_requested: true` with `status` still `running`, then stops at its
    next page and keeps what it saved. A finished run is `already_finished`.
    """
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(
        import_runs_ops.run_cancel, caller, parse_uuid(run_id, "run_id")
    )


@mcp_tool(
    title="Auto-update settings (retired)",
    scope=SCOPE_IMPORT,
    tool_class=ToolClass.IMPORT,
    rate_class=RateClass.WRITE,
)
async def update_import_settings(
    connection_id: ConnectionId = None,
    autoupdate_enabled: Optional[bool] = None,
    autoupdate_streams: Optional[list[Stream]] = None,
    autoupdate_interval_days: Optional[int] = None,
    rewrite_existing: Optional[bool] = None,
) -> dict:
    """Retired: Postory has no automatic updates any more, so this changes
    nothing and answers `parameter_retired`. `start_import` refreshes an
    account[$$]; a read of data older than an hour refreshes it[$$], stated in its answer.
    """
    del connection_id, autoupdate_enabled, autoupdate_streams
    del autoupdate_interval_days, rewrite_existing
    raise import_ops.retired_settings()


@mcp_tool(
    scope=SCOPE_DATA, tool_class=ToolClass.READ, timeout_s=30,
    title="Get a refresh run",
)
async def get_import_run(run_id: RunId, wait_s: int = 0) -> dict:
    """What one refresh or writing-profile rebuild is doing, or how it ended.

    Takes the `run_id` from `start_import`, `refresh_voice_profile` or
    `list_import_runs`; only the user's own runs, anything else is `not_found`.

    Pass `wait_s` (up to 25) to wait for the run, and keep calling with
    `wait_s` until `status` is `completed`, `partial`, `failed` or
    `cancelled`. `new` per stream lists only non-zero streams. While it runs,
    [$`charge` says what it costs when it lands and $]`cancel_requested: true` that
    a stop was asked; `result` appears once it has
    landed[$, with `credits_charged` final (1 when the data landed or the
    profile was built, 0 on a failure)$]. A rebuild (`kind` `voice`) has no
    `new`. Reads only: starts nothing[$, spends nothing$].
    """
    caller = resolve_caller()
    parsed = parse_uuid(run_id, "run_id")
    body = await anyio.to_thread.run_sync(import_runs_ops.run_get, caller, parsed)
    return await _await_terminal(caller, parsed, wait_s, body)


@mcp_tool(scope=SCOPE_DATA, tool_class=ToolClass.READ, title="List refresh runs")
async def list_import_runs(
    connection_id: ConnectionId = None,
    limit: int = import_runs_ops.LIST_DEFAULT,
    cursor: Cursor = None,
    kind: Optional[RunKind] = None,
    trigger: Optional[RunTrigger] = None,
) -> dict:
    """The history of data refreshes for one account, newest first.

    The Activity list the Postory app shows: what ran, when, what it brought
    back[$ and what it cost$]. Filter with `kind` (`refresh`, `voice` a writing
    profile rebuild, `connect`; older kinds are history) or `trigger` (`user`
    in the app, `analytics`, `chat`, `mcp` an AI app or API key, `connect`,
    `admin`).

    Items have `get_import_run`'s shape; their `id` is what `get_import_run`
    and `cancel_import` take. Page `next_cursor` as `cursor` while `has_more`;
    `limit` <= 50. Reads only: starts nothing, spends nothing.
    """
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(
        functools.partial(
            import_runs_ops.run_list,
            caller,
            parse_uuid(connection_id, "connection_id"),
            limit=clamp(limit, import_runs_ops.LIST_CAP, import_runs_ops.LIST_DEFAULT),
            cursor=cursor,
            kind=kind,
            trigger=trigger,
        )
    )
