"""One guarded call path for every transport that runs a Postory operation.

An operation is a registered tool's BODY (``ToolSpec.body``). Whatever reaches
it — an MCP client through FastMCP, or the future ``/api/v1`` REST adapter —
passes through :func:`run_guarded`, so the pauses, the scope check, the rate
limit, the kill switch, the timeout, the audit row and the grant's
``last_used_at`` are one code path, and a call costs the same on either
transport: one layer of operations, two transports.

Only two things differ by transport:

* **the answer's shape** — MCP gets ``form_args.with_ignored(identity.stamp(…))``,
  a setup state answered as a normal result and a refusal as the ``ToolError``
  JSON; REST gets ``identity.stamp(result)`` and the original exception
  re-raised (``McpFailure`` → problem+json is the adapter's job);
* **what is recorded** — both keep the call's content in ``mcp_call_logs``
  (REST since 2026-12-07, every API call is registered too); the audit row's ``transport`` column and ``$mcp_tool_call``'s
  ``transport`` property say which way the call came.

Tool bodies resolve their own caller (``auth.resolve_caller``). On MCP that
reads FastMCP's access token; :func:`invoke` puts the REST principal in
``auth``'s caller override for the duration of the call, so the same body runs
with no FastMCP context.

Tests patch module attributes (``ratelimit.take``, ``telemetry.tool_call``):
every collaborator is called through its module object to keep that working.
"""

from __future__ import annotations

import functools
import logging
import time
from typing import Any, Literal, Optional

import anyio
import anyio.to_thread
from fastmcp.exceptions import ToolError

from app.mcp import (
    arg_vocab, audit, auth, call_log, claude_catalog, errors, form_args, identity, input_validation, links,
    ratelimit, telemetry,
)
from app.mcp.gates import access_paused_denial, admit, app_paused_denial, open_call
from app.mcp.ratelimit import RateClass
from app.services.networks import registry as network_registry
from app.mcp.registry import (
    MUTATING_CLASSES,
    TOOL_MANIFEST,
    ToolClass,
    ToolSpec,
    _check_kill_switch,
    _log_failure,
    default_args_summary,
    require_scope,
)

#: The registry's logger name, kept: product analytics' warning whitelist and every
#: alert on these records read `app.mcp.registry` (`analytics_handler`).
logger = logging.getLogger("app.mcp.registry")

Transport = Literal["mcp", "rest"]


def _record_call(
    *, spec_class: ToolClass, rate: RateClass, caller: auth.McpCaller,
    transport: Transport = "mcp", call_args: Any = None, outgoing: Any = None, **row: Any,
) -> None:
    """The audit row, the call-log row (the content: ``call_args`` as sent,
    ``outgoing`` as answered — ``mcp/call_log.py``), then
    ``$mcp_tool_call`` — one worker-thread hop for all three (the event may
    look up the client's name). Each writer swallows its own failure."""
    extra = {"transport": transport, "credential": caller.credential}
    if transport == "rest":
        # A call from one of our own integrations (the n8n node), by its User-Agent.
        from app.api.integration_client import current as current_integration

        integration = current_integration.get()
        if integration:
            extra["integration"] = integration
            row["args_summary"] = {**(row.get("args_summary") or {}), "integration": integration}
    audit.record(
        user_id=caller.user_id, grant_id=caller.grant_id, client_id=caller.client_id,
        tool_class=spec_class.value, transport=transport, **row,
    )
    # A REST refusal is still the raised exception here: log its error body, not its str().
    if transport == "rest" and isinstance(outgoing, BaseException):
        outgoing = errors.error_body(outgoing)
    call_log.record(
        user_id=caller.user_id, grant_id=caller.grant_id, client_id=caller.client_id,
        tool=row["tool"], status=row["status"], error_code=row.get("error_code"),
        args=call_args, response=outgoing, latency_ms=row.get("latency_ms"),
    )
    # `transport` and `credential` let the MCP metrics leave out REST calls and
    # API-key calls (an API key at /mcp is transport "mcp", credential "api_key").
    telemetry.tool_call(
        user_id=caller.user_id,
        tool=row["tool"],
        duration_ms=row.get("latency_ms"),
        status=row["status"],
        error_code=row.get("error_code"),
        args_summary=row.get("args_summary"),
        client_id=caller.client_id,
        grant_id=caller.grant_id,
        tool_class=spec_class.value,
        rate_class=rate.value,
        is_mutating=spec_class in MUTATING_CLASSES,
        extra=extra,
    )


def _error_code(exc: BaseException) -> Optional[str]:
    if isinstance(exc, TimeoutError):
        return "timeout"
    body = errors.error_body(exc)
    code = body.get("code") if body else None
    return str(code) if code else None


async def _run_guarded(
    spec: ToolSpec,
    caller: auth.McpCaller,
    kwargs: dict,
    *,
    transport: Transport,
    args: tuple = (),
) -> Any:
    """Run ``spec.body`` once for ``caller`` through the whole safety chain.

    ``args`` exists only for the MCP wrapper, which passes on whatever the SDK
    called it with; every other caller names its arguments.
    """
    tool_name = spec.name
    tool_class = spec.tool_class
    # Who this call is acting as — filled in as the account resolves,
    # read back onto every answer below (`mcp/identity.py`).
    identity.begin(tool_name)
    # Whom the networks are open to in this call: a preview network for an
    # admin or app reviewer only (`registry.acting_user`).
    network_registry.act_for(caller)
    # Whether this app may receive purchase links (`links`): before any body
    # or refusal builds them. ChatGPT gets the entitlement facts without a CTA.
    links.begin_call(pricing_link=caller.pricing_link)
    started = time.perf_counter()
    status = "ok"
    error_code: Optional[str] = None
    failure: Optional[BaseException] = None
    result = None
    try:
        # The owner's "pause AI access" comes first: every tool, reads
        # included, and before scope and rate limit, so a paused account
        # is refused the same way whatever the app holds and the call
        # charges no bucket. Raised inside the try so it is audited.
        if caller.access_paused:
            raise access_paused_denial()
        # Then this one app on its own. Second, so an account-wide pause
        # always answers `access_paused` — the user turned that switch on
        # and that is the one they have to turn off.
        if caller.grant_paused:
            raise app_paused_denial()
        # Claude's connector is not served the image tools (Claude's directory
        # policy); a call by name is refused before any bucket.
        if caller.claude_host and tool_name in claude_catalog.HIDDEN:
            raise claude_catalog.refusal(tool_name)
        require_scope(caller, spec.scope)
        # Text Postgres cannot store (a NUL, a lone surrogate) is refused
        # here, naming the field, before any bucket or body.
        unstorable = input_validation.unstorable_failure(spec.fn, kwargs, args)
        if unstorable is not None:
            raise unstorable
        # Redis pipeline — synchronous, so it goes to a worker thread
        # like every other bit of I/O here. Blocking the event loop here
        # would stall every concurrent call.
        await anyio.to_thread.run_sync(ratelimit.take, caller.user_id, spec.rate_class)
        _check_kill_switch(tool_class)
        # View mode (no trial, no plan, no credits): drafts and reads only.
        await anyio.to_thread.run_sync(
            functools.partial(admit, caller, tool_name,
                              changes=tool_class not in (ToolClass.READ, ToolClass.SEARCH)))
        # anyio.fail_after raises TimeoutError when the scope exits, so
        # the audit below always runs outside an active cancellation.
        # A local model on the owner's own server (Ollama) loads and writes slower than an API model.
        from app.services.llm.local_ai_contracts import call_budget
        with anyio.fail_after(call_budget(kwargs.get("ai_source"), spec.timeout_s)), open_call(tool_name):
            result = await spec.body(*args, **kwargs)
        if tool_class in (ToolClass.READ, ToolClass.SEARCH):
            from app.mcp.auto_refresh import pending_result

            result = pending_result(tool_name, kwargs, result)
    except Exception as exc:  # noqa: BLE001 — re-raised after the audit
        failure = exc
        status = errors.audit_status(exc)
        error_code = _error_code(exc)
        _log_failure(tool_name, caller, exc, error_code)

    latency_ms = int((time.perf_counter() - started) * 1000)
    targets = {}
    if spec.extract_targets is not None and failure is None:
        try:
            targets = spec.extract_targets(kwargs, result) or {}
        except Exception:
            logger.debug("MCP target extraction failed", exc_info=True)
    summarizer = spec.summarize_args or default_args_summary
    try:
        with arg_vocab.choices_in_effect(spec.choices or {}):
            args_summary = summarizer(kwargs)
    except Exception:
        logger.debug("MCP args summary failed", exc_info=True)
        args_summary = None
    if spec.summarize_result is not None and failure is None:
        try:
            args_summary = {**(args_summary or {}), **(spec.summarize_result(result) or {})}
        except Exception:
            logger.debug("MCP result summary failed", exc_info=True)
    # Which platform the resolved account is on (a platform name is
    # content-free): the MCP readers count Threads and Bluesky use from it.
    acted_on = identity.platform()
    if acted_on:
        args_summary = {**(args_summary or {}), "platform": acted_on}
    # What the client receives, built before the hop so the call log
    # stores exactly it (`stamp` and `block` never raise).
    if transport == "mcp":
        if failure is None:
            outgoing = form_args.with_ignored(identity.stamp(result, caller))
        elif errors.is_setup_state(failure):
            # A state the user fixes (no X account yet): answered as a
            # result, audited as the failure it records (`SETUP_STATES`).
            outgoing = identity.stamp(failure.to_dict(), caller)
            failure = None
        elif isinstance(failure, ToolError):
            outgoing = failure
        else:
            # A refusal is exactly where "which account?" is the next
            # question — `account_choice_required`, `credit_limit`,
            # `access_paused`, `rate_limited` all carry the block.
            outgoing = errors.to_tool_error(failure, extra=identity.block(caller))
    else:
        # REST: the original exception goes back to the adapter, which maps
        # it to problem+json (with `identity.block`) itself.
        outgoing = identity.stamp(result, caller) if failure is None else failure

    # Marked before the hop: the middleware must not count this call again
    # (a no-op outside an MCP request).
    telemetry.mark_tool_call(tracked=True)
    await anyio.to_thread.run_sync(
        functools.partial(
            _record_call,
            spec_class=tool_class,
            rate=spec.rate_class,
            caller=caller,
            transport=transport,
            tool=tool_name,
            status=status,
            error_code=error_code,
            args_summary=args_summary,
            latency_ms=latency_ms,
            call_args=kwargs,
            outgoing=outgoing,
            **targets,
        )
    )
    if caller.grant_id is not None and auth.usage_is_stale(caller.grant_last_used_ts):
        await anyio.to_thread.run_sync(
            auth.touch_grant_usage, caller.grant_id, caller.client_id, tool_name
        )

    if failure is not None:
        if outgoing is failure:
            raise failure
        raise outgoing from failure
    return outgoing


async def invoke(op_name: str, caller: auth.McpCaller, /, **kwargs: Any) -> Any:
    """Run one operation for an already-authenticated principal with no FastMCP
    context — the entry of the ``/api/v1`` adapter.

    The principal is put in ``auth``'s caller override, so the tool body's own
    ``resolve_caller()`` finds it; the body runs once, through
    :func:`run_guarded`, so the rate limit is charged once. A refusal is the
    original exception (``McpFailure`` and kin), never a ``ToolError``.
    """
    spec = TOOL_MANIFEST.get(op_name)
    if spec is None or spec.body is None:
        raise LookupError(f"Unknown Postory operation: {op_name}")
    with auth.acting_as_caller(caller):
        return await run_guarded(spec, caller, kwargs, transport="rest")


async def run_guarded(spec, caller, kwargs, *, transport, args=()):
    """Bind only verified account preferences for this logical operation and its children."""
    from app.services.llm.local_ai_access import permissions
    preferences = {"local_subscriptions": caller.local_subscriptions}
    if (caller.local_subscriptions or {}).get("ollama") is True:
        # The Ollama server they set rides with no token: read it from their account.
        from app.services.loop_safe_locks import run_off_loop
        preferences["ollama"] = await run_off_loop(_stored_ollama, caller.user_id)
    with permissions(preferences):
        return await _run_guarded(spec, caller, kwargs, transport=transport, args=args)


def _stored_ollama(user_id) -> Optional[dict]:
    from app.database import SessionLocal
    from app.models.user import User

    with SessionLocal() as db:
        stored = db.query(User.agent_preferences).filter(User.id == user_id).scalar()
    return stored.get("ollama") if isinstance(stored, dict) else None
