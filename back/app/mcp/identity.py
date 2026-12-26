"""``acting_as`` — which Postory account and which social account answered this call.

A user may run several Postory accounts and several connected social accounts,
with several Postory MCP connectors registered at once. Without a marker, a chat
that had drifted onto the wrong account looks like one that had not, and the
mistake surfaces only after something is published to the wrong handle.

So every tool result, success and refusal alike, carries::

    {"acting_as":{"postory":"a@b.c","x":"postory_io","label":"@postory_io · X","plan":"creator"}}

The account key is its platform: ``x`` as it always was, ``threads`` or
``bluesky`` when the call acted on one of those.
One account per answer, so one such key at most. A
draft for several accounts names its primary there and the others'
labels in ``also`` (``note_also``), so the block never claims one account
where the draft has three.

Nothing here costs a round trip the wrapper was not already making. The key is
``acting_as`` because ``account`` is taken twice already (``delivery_ops`` for
``list_scheduled``, ``import_ops`` for ``preflight_import``) and ``accounts``
three times.

**There is no ``credits`` key.** A balance on every single answer is chatter
users dislike, and it teaches the agent to talk about money it was not asked about.
Credits are disclosed where they decide something — a refusal that names the
shortfall and the buy link (``import_ops``, ``publish_credits``,
``errors.remedy_for``), the OAuth consent screen (``mcp/scopes.py``), and
``get_archive_summary``, the one read built to answer "how much is left".
Do not put the balance back here.

Three rules the shape follows:

* **absent key = unknown, never a zero** (``test_mcp_summary_keys.py``'s
  doctrine);
* **the handle is bare** — no ``@`` — so an agent's string compare against
  ``list_accounts.handle`` and ``draft.handle`` works;
* **a stamp never breaks a tool.** Every entry point here swallows its own
  failures; the worst case is a missing key.

**The holder is a mutable dict, not a ``ContextVar[str]``.** anyio's
``to_thread.run_sync`` does ``copy_context()`` + ``context.run(...)``, so a
``.set()`` made INSIDE a worker thread is invisible to the awaiting coroutine —
and every account resolution happens inside a worker thread. Mutating one dict
that both contexts hold is what makes the handle visible where the response is
built. Same trap, same remedy as ``telemetry._TOOL_CALL``.
"""

from __future__ import annotations

import json
import logging
from contextvars import ContextVar
from typing import Any, Optional

from app.edition_text import NAMES_PLAN
from app.plans import PlanTier

logger = logging.getLogger(__name__)

#: The per-call identity, mutated in place from worker threads (module
#: docstring). ``None`` outside a tool call — a hand-built caller in a test, or
#: an import-time helper — and every function here is a no-op then.
_ACTING: ContextVar[Optional[dict]] = ContextVar("mcp_acting_as", default=None)


# --------------------------------------------------------------------------- #
# The per-call holder
# --------------------------------------------------------------------------- #
def begin(tool: Optional[str] = None) -> None:
    """Start a fresh identity for this tool call (the registry wrapper).

    No ``reset`` token: the wrapper calls this once per call before anything
    else, so a holder left behind by a previous call in the same context is
    replaced rather than read. No tool calls another wrapped tool, so there is
    no nesting to protect. ``tool`` is the call's tool name, for a refusal
    that names it (``accounts._one_of``).
    """
    _ACTING.set({"_tool": tool} if tool else {})


def current_tool() -> Optional[str]:
    holder = _ACTING.get()
    return holder.get("_tool") if holder else None


def platform() -> Optional[str]:
    """The platform of the account this call acted on, or None (unknown or
    mixed). The audit row's ``args_summary.platform`` (``registry``)."""
    holder = _ACTING.get()
    if not holder or holder.get("mixed"):
        return None
    return holder.get("platform")


def forget() -> None:
    """Drop the account noted so far: the call is about another one, or none
    (``accounts._one_of`` — a sole X account noted while listing must not be
    named on an answer about a Threads id or a foreign one)."""
    holder = _ACTING.get()
    if holder is not None:
        holder.pop("handle", None)
        holder.pop("platform", None)
        holder.pop("mixed", None)
        holder.pop("also", None)


def note_also(connections) -> None:
    """The other accounts of the draft this call acted on, by
    label, after the primary ``noted``. Empty clears it."""
    holder = _ACTING.get()
    if holder is None:
        return
    from app.mcp.default_account import label

    labels = [label(c) for c in connections or () if c is not None]
    if labels:
        holder["also"] = labels
    else:
        holder.pop("also", None)


def note_handle(handle: Optional[str], platform: str = "x") -> None:
    """Record the handle (on ``platform``) this call acted on. First one wins.

    A SECOND, DIFFERENT handle drops the key and marks the call mixed. That is
    defence: a bulk cancel or reschedule batch is one account and notes only
    the items that pass (``reschedule_ops.batch_connection``), so no tool is
    known to note two.
    Should one ever do it, omitting is the honest answer; a confident wrong
    handle is worst.
    """
    holder = _ACTING.get()
    if holder is None or not handle:
        return
    if holder.get("mixed"):
        return
    platform = platform or "x"
    seen = holder.get("handle")
    if seen is None:
        holder["handle"], holder["platform"] = handle, platform
    elif (seen, holder.get("platform")) != (handle, platform):
        holder.pop("handle", None)
        holder.pop("platform", None)
        holder["mixed"] = True


def noted(connection):
    """Note ``connection``'s handle and return it — the one-line call-site form.

    Takes the connection rather than the string so a call site is one word, and
    tolerates ``None`` (a draft with no account is a real, in-scope case —
    ``common.platform_in_scope``).
    """
    note_handle(
        getattr(connection, "platform_username", None),
        getattr(connection, "platform", None) or "x",
    )
    return connection


# --------------------------------------------------------------------------- #
# The block, and stamping it onto a result
# --------------------------------------------------------------------------- #
def block(caller=None) -> dict:
    """``{"acting_as": {...}}`` for this call, or ``{}`` when nothing is known.

    ``postory`` and ``plan`` come from the per-request DB snapshot the token
    verifier already loaded (``auth._load_caller_snapshot``), never from the
    signed JWT — no PII enters a bearer token. A caller built by hand in a test
    carries neither, and the keys are simply absent.
    """
    try:
        holder = _ACTING.get() or {}
        out: dict[str, Any] = {}
        email = getattr(caller, "email", None)
        if email:
            out["postory"] = email
        if holder.get("handle"):
            from app.mcp.default_account import label_for

            out[holder.get("platform") or "x"] = holder["handle"]
            # The account as the user is told it ("@h · X").
            out["label"] = label_for(holder.get("platform") or "x", holder["handle"])
            if holder.get("also"):
                out["also"] = list(holder["also"])
        plan = getattr(caller, "plan", None)
        if plan and NAMES_PLAN:
            # `free` is the tier of an account with no plan: nothing free is
            # sold, and the app calls it "No plan".
            out["plan"] = "none" if plan == PlanTier.FREE.value else plan
        return {"acting_as": out} if out else {}
    except Exception:  # noqa: BLE001
        logger.debug("MCP acting_as block failed", exc_info=True)
        return {}


def stamp_tool_result(result, extra: dict):
    """Merge ``extra`` into the JSON object a ``ToolResult``'s FIRST text block
    holds (``get_post_media``'s image block is never touched; ``result_middleware``
    adds ChatGPT's card note by it), and a result shaped any other way passes through unchanged."""
    from fastmcp.tools import ToolResult
    from mcp.types import TextContent

    if not isinstance(result, ToolResult):
        return result
    content = list(result.content or ())
    if not content or not isinstance(content[0], TextContent):
        return result
    body = json.loads(content[0].text)
    if not isinstance(body, dict):
        return result
    content[0] = TextContent(
        type="text",
        text=json.dumps({**body, **extra}, separators=(",", ":"), default=str, ensure_ascii=False),
    )
    return ToolResult(
        content=content,
        structured_content=result.structured_content,
        meta=result.meta,
        is_error=result.is_error,
    )


def stamp(result, caller=None):
    """Put ``acting_as`` on a successful tool result.

    Dispatches on type: a ``dict`` gets the key, a ``ToolResult`` gets it merged
    into its first JSON text block, anything else passes through. The whole
    thing is guarded — a stamp must never be the reason a call fails.
    """
    try:
        extra = block(caller)
        if not extra:
            return result
        if isinstance(result, dict):
            return {**result, **extra}
        return stamp_tool_result(result, extra)
    except Exception:  # noqa: BLE001
        logger.debug("MCP acting_as stamp failed", exc_info=True)
        return result
