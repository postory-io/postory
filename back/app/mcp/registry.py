"""The tool registry: one wrapper every MCP tool goes through.

Nothing about an MCP tool is enforced by convention. A tool is a coroutine the
SDK will happily expose with no scope check, no cap, no timeout and no trace —
so the ONE way a tool reaches the server is ``@mcp_tool(...)``, and the
decorator's wrapper resolves the caller and runs the tool through
``guard.run_guarded`` — where authorisation, limits, the kill switch, the
timeout and the audit row live, shared with the REST transport. ``server.py``
registers whatever is in ``TOOL_MANIFEST`` and nothing else, and
``tests/unit/mcp/test_tool_manifest.py`` fails if those two sets ever differ — the same shape as ``test_route_gates.py`` for HTTP
routes, for the same reason: a new tool must be a reviewed diff, not a decision
one person made in an editor.

Two classes per tool, deliberately not one:

* ``tool_class`` is the AUTHORISATION class, and the manifest binds it to a
  scope (WRITE/MEDIA/DELETE ⇒ ``postory:drafts``, PUBLISH ⇒ ``postory:publish``
  plus its ``postory:drafts`` prerequisite, IMPORT ⇒ ``postory:import`` plus
  its ``postory:data`` prerequisite, READ/SEARCH ⇒ ``postory:read`` for
  the connection's own drafts/accounts/deliveries or ``postory:data`` for the
  imported archive — ``mcp/scopes.py``);
* ``rate_class`` is which BUCKET the call is charged to, which is not always
  the same thing. ``preflight_publish`` is a PUBLISH tool — it needs the
  publish scope — but charging it to the publish bucket would make a full
  two-step handshake cost two of the daily publishes. It is charged to
  WRITE instead, and ``cancel_scheduled`` to DELETE, so a client sitting at its
  publish cap can still cancel what it queued. ``publish_draft`` and
  ``schedule_draft`` charge WRITE in the wrapper — every attempt, invalid
  confirmations included — and take the PUBLISH bucket themselves at dispatch
  (``publish_ops`` / ``schedule_ops``), so only a delivery that was really
  queued spends a publish. ``generate_image``, ``generate_video``,
  ``upscale_video``, ``change_video`` and ``generate_voice`` charge WRITE too:
  a price costs a call as much as a start, and one guided video asks for dozens
  (12-12: a user's first video spent the day's 60 MEDIA and could not even see
  a price). Credits and each service's own hourly limit on starts hold the
  cost. A copy between the library and a draft is WRITE as well (a month of
  posts with photos passed 60): MEDIA stays for files fetched from outside and
  uploads. The apply tools of
  ``tools_bulk.py`` are on ``rate_class=NONE``: they charge the real bucket per
  item; so is ``attach_media_from_chat``, which charges MEDIA only for a call
  with files (``tools_media_chat``).

The MCP **annotations** the catalog publishes (``server.register_tools``)
are separate from authority. ``readOnlyHint`` defaults to the authority class,
with an explicit override for reads that can refresh data and spend credits. ``destructive`` and
``open_world`` are declared per tool, because neither follows from the class:
``update_draft`` is an ordinary WRITE that can still delete a part with its
attachments, and ``publish_draft`` is the same PUBLISH class as
``preflight_publish`` but is the only one of the two that reaches X. A client
that sees no hints (ChatGPT) treats every tool as a write and asks the user to
confirm each read, so an absent annotation is a real cost, not metadata.
``title`` is declared per tool too — the human name a directory listing and a
client's approval prompt show (``ToolAnnotations.title`` and the tool's own
``title``); ``test_tool_manifest.py`` holds every tool to one of 60 characters
or fewer, unique across the catalog.
"""

from __future__ import annotations

import functools
import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Optional

from app.config import settings
from app.mcp import arg_vocab, audit, telemetry
from app.mcp.auth import McpCaller, resolve_caller
from app.mcp.errors import Denied
from app.mcp.ratelimit import RateClass  # re-exported: one name, one home
from app.mcp.scope_refusal import scope_denial
from app.mcp.scopes import (  # noqa: F401 — SCOPE_* re-exported for the tool modules
    SCOPE_DATA,
    SCOPE_DRAFTS,
    SCOPE_IMPORT,
    SCOPE_PUBLISH,
    SCOPE_READ,
    required_for,
)

logger = logging.getLogger(__name__)


class ToolClass(str, Enum):
    """What kind of authority a tool needs."""

    READ = "READ"
    SEARCH = "SEARCH"
    WRITE = "WRITE"
    MEDIA = "MEDIA"
    DELETE = "DELETE"
    PUBLISH = "PUBLISH"
    #: Fetching fresh account data from X into Postory. A mutation of the user's
    #: archive that spends credits, so it is gated like a write, not a read.
    IMPORT = "IMPORT"


#: Classes that mutate something. These are the ones the ops kill switch stops
#: and the ones ``gates.require_writer`` guards inside the tool body. SEARCH is
#: NOT one of them: a search is a read, and a switch named "writes"
#: must never silently turn reading off.
MUTATING_CLASSES = frozenset(
    {
        ToolClass.WRITE,
        ToolClass.MEDIA,
        ToolClass.DELETE,
        ToolClass.PUBLISH,
        ToolClass.IMPORT,
    }
)

#: Wall-clock ceiling per class (seconds). A tool that hangs holds an agent's
#: turn open; the client has no way to cancel it.
DEFAULT_TIMEOUTS: dict[ToolClass, float] = {
    ToolClass.READ: 15.0,
    ToolClass.SEARCH: 20.0,  # a ranked scan of the archive
    ToolClass.WRITE: 15.0,
    ToolClass.MEDIA: 30.0,  # fetches bytes from a third party
    ToolClass.DELETE: 15.0,
    ToolClass.PUBLISH: 15.0,  # dispatch only — the platform call is a task
    ToolClass.IMPORT: 20.0,  # quotes and enqueues; the walk itself is a task
}


@dataclass(frozen=True)
class ToolSpec:
    name: str
    scope: str
    tool_class: ToolClass
    rate_class: RateClass
    timeout_s: float
    #: The WRAPPED coroutine — what server.py registers.
    fn: Callable[..., Any]
    #: Catalog-only override: a read can refresh data and spend credits.
    #: Never changes authorization, rate limits or argument normalization.
    read_only_hint: Optional[bool] = None
    #: ``destructiveHint``: this tool can destroy or overwrite data, or cancel work.
    #: Meaningful only on a write; declared, never derived (module docstring).
    destructive: bool = False
    #: ``openWorldHint``: public or open-ended entities (a public post or an
    #: arbitrary URL), not merely connectivity to a bounded private account.
    open_world: bool = False
    #: ``idempotentHint``, served only when ALWAYS true (``server.register_tools``).
    idempotent: bool = False
    #: The human name a client shows for the tool: sentence case, the action,
    #: at most 60 characters (``test_tool_manifest.py``). Empty only for a tool
    #: a test registers by hand.
    title: str = ""
    #: Extra descriptor ``_meta`` (``openai/fileParams``), merged by ``server.register_tools``.
    meta: Optional[dict] = field(default=None, hash=False, compare=False)
    #: The UNWRAPPED coroutine — the operation itself, which ``guard.run_guarded``
    #: runs once per call on every transport. This and the hooks below stay out
    #: of ``golden_row`` and of equality.
    body: Optional[Callable[..., Any]] = field(default=None, hash=False, compare=False)
    #: The ``@mcp_tool`` audit hooks and the tool's string-Literal choices
    #: (``arg_vocab``), read by ``guard.run_guarded``.
    summarize_args: Optional[Callable[[dict], dict]] = field(default=None, hash=False, compare=False)
    extract_targets: Optional[Callable[[dict, Any], dict]] = field(default=None, hash=False, compare=False)
    summarize_result: Optional[Callable[[Any], dict]] = field(default=None, hash=False, compare=False)
    choices: Optional[dict] = field(default=None, hash=False, compare=False)

    @property
    def read_only(self) -> bool:
        """Catalog hint for every supported mode, including optional refreshes."""
        if self.read_only_hint is not None:
            return self.read_only_hint
        return self.tool_class not in MUTATING_CLASSES

    def golden_row(self) -> list:
        """The tuple the golden snapshot freezes. The scope cell lists every
        scope the call needs, so a prerequisite change is a reviewed diff too;
        the three hints are what the catalog tells a client about the call, so
        promoting a read to a write — or a write to a destructive one — is a
        reviewed diff as well. The title comes last: it is what a directory
        listing and an approval prompt name the tool by."""
        return [
            " ".join(required_for(self.scope)),
            self.tool_class.value,
            self.rate_class.value,
            self.read_only,
            self.destructive,
            self.open_world,
            self.title,
        ]


#: name -> spec. Populated at import time by the decorator; the tool modules
#: must therefore be imported before the manifest is read (server.py does it).
TOOL_MANIFEST: dict[str, ToolSpec] = {}


def require_scope(caller: McpCaller, scope: str) -> None:
    """The caller's effective scopes (live grant ∩ signed token ceiling,
    ``auth.verify_postory_token``) must hold ``scope`` and its prerequisites."""
    for needed in required_for(scope):
        if needed not in caller.scopes:
            # its words and way out: `scope_refusal` (a key has its own)
            raise scope_denial(
                needed, api_key=caller.key_kind is not None, held=caller.scopes, requested=scope
            )


def _check_kill_switch(tool_class: ToolClass) -> None:
    if tool_class not in MUTATING_CLASSES:
        return
    if not settings.mcp_writes_enabled:
        raise Denied(
            "Postory has AI-app writes switched off right now. Reading still works.",
            code="writes_disabled",
        )
    if tool_class is ToolClass.PUBLISH and not settings.mcp_publish_enabled:
        raise Denied(
            "Postory has AI-app publishing switched off right now.",
            code="publish_disabled",
        )


_ID_VALUE_RE = re.compile(r"\A[0-9a-fA-F-]{8,64}\Z")


def default_args_summary(kwargs: dict, choices: Optional[arg_vocab.Choices] = None) -> dict:
    """A summary that CANNOT carry content.

    Numbers and booleans are recorded as-is (``limit``, ``days``,
    ``include_total`` are the useful ones). A string is recorded as its length,
    except for an id-shaped value under an id-shaped key — the one case where
    the value itself is the audit's point — and a declared ``Literal`` choice
    (``status="failed"``; ``arg_vocab``), which is our vocabulary, not the
    caller's text. Nothing else about a string survives, so a query or a draft
    body can never land in the trail. ``choices`` defaults to the ones the
    wrapper put in effect for the tool being summarized.
    """
    choices = arg_vocab.current() if choices is None else choices
    out: dict[str, Any] = {}
    for key, value in kwargs.items():
        if value is None:
            continue
        if isinstance(value, bool) or isinstance(value, (int, float)):
            out[key] = value
        elif isinstance(value, str):
            if value in choices.get(key, ()):
                out[key] = value
            elif (key == "id" or key.endswith("_id")) and _ID_VALUE_RE.match(value):
                out[key] = value
            else:
                out[f"{key}_len"] = len(value)
        elif isinstance(value, (list, tuple, set, dict)):
            out[f"{key}_count"] = len(value)
    return audit.summarize(**out)


def _upstream_status(exc: BaseException, error_code: Optional[str]) -> Optional[int]:
    """The HTTP status of a service-layer ``HTTPException`` that is NOT an expected
    refusal — a 5xx, or a status ``errors`` has no code for (``request_failed``)."""
    from fastapi import HTTPException

    if not isinstance(exc, HTTPException):
        return None
    if exc.status_code >= 500 or error_code == "request_failed":
        return exc.status_code
    return None


def _log_failure(tool_name: str, caller: McpCaller, exc: BaseException, error_code: Optional[str]) -> None:
    """Error tracking for a failed call. Expected refusals stay out of it; a bug,
    an upstream failure and a timeout do not."""
    extra = {
        "mcp_tool": tool_name,
        "mcp_client_id": caller.client_id,
        "grant_id": caller.grant_id,
        "user_id": caller.user_id,
    }
    if error_code == "internal_error":
        # A bug, not an expected refusal — product analytics needs the traceback.
        logger.error(
            "MCP tool %s failed", tool_name, exc_info=exc,
            extra={**extra, "failure_kind": "mcp_tool_error"},
        )
    elif isinstance(exc, TimeoutError):
        logger.warning(
            "MCP tool %s timed out", tool_name,
            extra={**extra, "failure_kind": "mcp_tool_timeout"},
        )
    elif (status := _upstream_status(exc, error_code)) is not None:
        logger.error(
            "MCP tool %s failed upstream (HTTP %s)", tool_name, status, exc_info=exc,
            extra={**extra, "failure_kind": "mcp_tool_upstream_error"},
        )
    else:
        logger.debug(
            "MCP tool %s refused (%s)", tool_name, error_code, exc_info=exc,
        )


def mcp_tool(
    *,
    scope: str,
    tool_class: ToolClass,
    rate_class: Optional[RateClass] = None,
    timeout_s: Optional[float] = None,
    destructive: bool = False,
    read_only: Optional[bool] = None,
    open_world: bool = False,
    idempotent: bool = False,
    title: Optional[str] = None,
    name: Optional[str] = None,
    summarize_args: Optional[Callable[[dict], dict]] = None,
    extract_targets: Optional[Callable[[dict, Any], dict]] = None,
    summarize_result: Optional[Callable[[Any], dict]] = None,
    meta: Optional[dict] = None,
):
    """Register a tool and wrap it in the whole safety chain.

    ``summarize_result`` adds facts only the call's answer knows (how a publish
    was approved) to the audit ``args_summary``, on success only.

    ``rate_class`` defaults to the bucket of the same name as ``tool_class``;
    pass it explicitly (including ``RateClass.NONE``) wherever the two differ —
    see the module docstring for why they do.

    ``destructive`` and ``open_world`` are the two annotation hints that do not
    follow from ``tool_class`` (module docstring). ``read_only`` overrides the
    catalog hint without changing authority or rate limits. ``title`` is the tool's human name.
    """
    resolved_rate = (
        rate_class if rate_class is not None else RateClass(tool_class.value)
    )
    resolved_timeout = (
        timeout_s if timeout_s is not None else DEFAULT_TIMEOUTS[tool_class]
    )

    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        # Here, not at module top: guard imports this module's types.
        from app.mcp.guard import run_guarded

        tool_name = name or fn.__name__
        choices = arg_vocab.literal_choices(fn)

        @functools.wraps(fn)
        async def wrapper(*args, **kwargs):
            try:
                caller = resolve_caller()
            except Exception:
                # No verified caller in context — the SDK's bearer middleware
                # should make this impossible, so it is a server bug. Re-raised
                # unchanged; logged because fastmcp's own logger never reaches
                # Product analytics (it does not propagate to the root handler).
                logger.error(
                    "MCP tool %s could not resolve its caller", tool_name, exc_info=True,
                    extra={"failure_kind": "mcp_caller_unresolved", "mcp_tool": tool_name},
                )
                telemetry.mark_tool_call(logged=True)
                raise
            return await run_guarded(spec, caller, kwargs, transport="mcp", args=args)

        # The description names today's networks: a docstring's
        # ``{publish_networks}``-style tokens come from the network registry;
        # its ``[$…$]`` money only where the edition sells (``edition_doc``).
        from app.edition_doc import sold_doc
        from app.mcp import networks

        wrapper.__doc__ = sold_doc(networks.fill(fn.__doc__))
        spec = ToolSpec(
            name=tool_name,
            scope=scope,
            tool_class=tool_class,
            rate_class=resolved_rate,
            timeout_s=resolved_timeout,
            fn=wrapper,
            destructive=bool(destructive),
            read_only_hint=read_only,
            open_world=bool(open_world),
            idempotent=bool(idempotent),
            title=sold_doc(networks.fill(title)) or "",
            meta=dict(meta) if meta else None,
            body=fn,
            summarize_args=summarize_args,
            extract_targets=extract_targets,
            summarize_result=summarize_result,
            choices=choices,
        )
        if tool_name in TOOL_MANIFEST:
            raise RuntimeError(f"Duplicate MCP tool name: {tool_name}")
        TOOL_MANIFEST[tool_name] = spec
        return wrapper

    return decorator
