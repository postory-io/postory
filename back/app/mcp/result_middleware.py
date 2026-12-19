"""Ship every tool result ONCE.

A FastMCP tool that returns a ``dict`` is serialised twice: as a
``TextContent`` block holding the JSON, and again as ``structuredContent``.
Both halves travel in the same ``tools/call`` response and ChatGPT feeds both
to the model, so every read costs the user's context twice over — measured
2026-09-17 across the whole surface.

The content block is the half that must stay: it is what every client renders,
what the error path already uses (errors are text-only), and what our own
wire-level tests parse. So the structured half is dropped here, on the way out,
rather than by changing what ``@mcp_tool`` returns — ``extract_targets``,
``summarize_result`` and the unit tests all consume the tool's dict, and the
audit row is built from it.

Its own module, and its own middleware class, deliberately: two test modules
(``test_mcp_adversarial_qa.py``, ``test_mcp_input_safety.py``) build their own
servers with ``McpTelemetryMiddleware`` alone, and folding this into that class
would silently change what those servers serve.

**This is paired with ``output_schema=None`` at registration**
(``server.register_tools``). The SDK validates the two against each other: a
tool that declares an output schema and then returns no structured content
fails with "outputSchema defined but no structured output returned". Removing
the schema also takes a generic 45-character ``outputSchema`` per tool out of
``tools/list``.

**The one per-tool branch: tools with an in-chat card** (``mcp/widgets``). A
successful result of a card's tool (``list_posts``, ``list_scheduled``, the
post cards' draft and publish tools…) keeps
the SAME ``content`` and gains ``_meta["postory.io/widget"]`` — the card's
allowlisted payload, built from the dict this strip receives as
``structured_content`` and the call's own arguments. Result ``_meta`` is not
put in the model's context by either host, so the model reads exactly what it
read before; ChatGPT's alone also reads what the card shows
(``CHATGPT_CARD_NOTES``). An error result, or any other tool, goes through untouched.
"""

from __future__ import annotations

import functools
import logging

import anyio
import anyio.to_thread
from fastmcp.server.middleware import Middleware
# ``fastmcp.tools`` re-exports ToolResult in BOTH 3.4.7 and 4.0.5; the
# ``fastmcp.tools.tool`` module this used to import from was renamed to
# ``fastmcp.tools.base`` in fastmcp 4. The package-level spelling works on both.
from fastmcp.tools import ToolResult

from app.mcp import card_host, claude_catalog, identity
from app.mcp.widgets import GENERATION_WRITES, POST_CARD_TOOLS, reads_caller_rows, widget_result

logger = logging.getLogger(__name__)

#: What ChatGPT alone reads in the answer a card hangs on (``card_host``).
CHATGPT_CARD_NOTES = {
    **dict.fromkeys(POST_CARD_TOOLS, card_host.CHATGPT_POSTS_SHOWN),
    **dict.fromkeys((*GENERATION_WRITES, "generate_voice"), card_host.CHATGPT_PRICE_SHOWN),
}

#: How long a card that reads the caller's rows (the post cards) may take
#: before the answer ships without it.
CARD_READ_TIMEOUT_S = 2.0


class StructuredContentStrip(Middleware):
    """Drop ``structuredContent`` from every tool result; attach a card's
    payload to a widget tool's successful one."""

    async def on_call_tool(self, context, call_next):
        result = await call_next(context)
        # `content` and `is_error` are carried over unchanged, `meta` too
        # except for a card's payload key; `structured_content` stays None
        # (unless a widget's channel is "structured"). A result that is
        # not a ToolResult (a middleware further out returning something else)
        # is passed through rather than reshaped.
        if not isinstance(result, ToolResult):
            return result
        meta, structured = result.meta, None
        card = None if result.is_error else await _card(context, result)
        if card is not None:
            additions, structured = card
            meta = {**(meta or {}), **additions} or meta
            result = await _told_of_the_card(context, result)
        return ToolResult(
            content=result.content,
            structured_content=structured,
            meta=meta,
            is_error=result.is_error,
        )


async def _told_of_the_card(context, result: ToolResult) -> ToolResult:
    """The answer with its ``CHATGPT_CARD_NOTES`` fact in it, for ChatGPT. Never raises."""
    note = CHATGPT_CARD_NOTES.get(getattr(context.message, "name", None))
    if note is None or not await card_host.caller_is_chatgpt():
        return result
    try:
        return identity.stamp_tool_result(result, {"card": note})
    except Exception:  # noqa: BLE001 — the tool's own answer must still ship
        logger.warning("MCP card note was not added", exc_info=True)
        return result


async def _card(context, result: ToolResult):
    """The widget branch's ``(meta_additions, structured)``, or None.

    Never raises: a payload that cannot be built costs the card, not the call.
    A card that reads the caller's own rows (``reads_caller_rows``: the post
    cards, a write's answer is lean) is built on a worker thread
    for the verified caller, and only within ``CARD_READ_TIMEOUT_S``; every
    other card stays on the loop, as before.
    """
    message = getattr(context, "message", None)
    name = getattr(message, "name", None)
    if not isinstance(name, str):
        return None
    arguments = getattr(message, "arguments", None)
    try:
        # Claude's connector: no card offers an AI image (``claude_catalog``).
        offers = not claude_catalog.request_is_claude()
        if not reads_caller_rows(name):
            return widget_result(name, result.structured_content, arguments, image_generation=offers)
        from app.mcp.auth import resolve_caller

        build = functools.partial(
            widget_result, name, result.structured_content, arguments,
            user_id=resolve_caller().user_id, image_generation=offers,
        )
        with anyio.move_on_after(CARD_READ_TIMEOUT_S):
            return await anyio.to_thread.run_sync(build, abandon_on_cancel=True)
        logger.warning("widget payload timed out for %s", name)
        return None
    except Exception:  # noqa: BLE001 — the tool's own answer must still ship
        logger.warning("widget payload failed for %s", name, exc_info=True)
        return None
