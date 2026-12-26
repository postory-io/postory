"""What an MCP client on a ``pst_`` API key is told about publishing.

A key with publish permission is the consent (a script or a
pipeline must not wait for a yes), and the opt-in approval page never applies to
it, so the publishing texts served to such a client name neither. An AI app
signed in over OAuth gets the registered texts: there the user's ask is the yes,
and the page may be on.

``REPLACEMENTS`` pairs are exact pieces of the registered texts;
``tests/unit/mcp/test_key_publish_no_approval.py`` reds when one is no longer there.
"""
from __future__ import annotations

import logging

from fastmcp.server.dependencies import get_access_token
from fastmcp.server.middleware import Middleware

from app.edition_doc import sold_doc

logger = logging.getLogger(__name__)

INSTRUCTIONS_KEY = "instructions"

REPLACEMENTS: dict[str, list[tuple[str, str]]] = {
    INSTRUCTIONS_KEY: [(
        "`publish_draft`). Asked to see first: show, wait. approval_url: "
        "user approves there, never operate it.",
        "`publish_draft`). This API key needs no approval.",
    )],
    "preflight_publish": [(
        "**Approval, per the user's Postory setting:**\n"
        "- **`approval_url` returned**: the user signs into Postory at that link and\n"
        "  approves this exact delivery there, by hand; a yes in the chat does not count.\n"
        "- **no `approval_url`**: the user's ask to publish is the approval, in the chat\n"
        "  or a task they scheduled, and `publish_draft` can follow in the same turn.\n"
        "  Asked to see it first, or never asked to publish: they see the preview (each\n"
        "  account, full text of every part, media[$, any price$]) and answer.",
        "**No approval:** this connection uses the user's API key, so there is no\n"
        "yes to wait for: call `publish_draft` with the token.",
    )],
    "publish_draft": [
        (
            "**Approval:** where preflight returned an `approval_url`, it is the user's approval\n"
            "there; a yes in the chat does not count. Where it did not, the user's own ask to\n"
            "publish is enough, a scheduled task's too.\n"
            "`browser_approval_required`: the user has since turned on approval in\n"
            "Postory: preflight again.",
            "**No approval:** this connection uses the user's API key: call this right\n"
            "after `preflight_publish`.",
        ),
        ("\n`approval_pending`: the token stays good while the user decides.", ""),
    ],
    "answer_replies": [(
        "- **`approval_url` returned**: the user approves the batch in Postory at that\n"
        "  link, by hand; a yes in the chat does not count.\n"
        "- **no `approval_url`**: the user's ask to send them is the approval, a scheduled\n"
        "  task's too. Asked only for drafts, or to see them first:\n"
        "  they see every reply (who it answers, the exact text)[$, any `cost.credits_total`$] and\n"
        "  answer. Replies use the account queue, at least a minute apart.",
        "This connection uses the user's API key: there is no yes to wait for.\n"
        "Replies use the account queue, at least a minute apart.",
    )],
}

# The pieces carry the same money slots as the texts they are found in (``edition_doc``).
REPLACEMENTS = {name: [(sold_doc(old), sold_doc(new)) for old, new in pairs] for name, pairs in REPLACEMENTS.items()}


def request_is_api_key() -> bool:
    try:
        token = get_access_token()
        return bool(token) and (token.claims or {}).get("credential") == "api_key"
    except Exception:  # noqa: BLE001 — an unknown caller keeps the texts that ask
        logger.warning("MCP key catalog: the credential was not read", exc_info=True)
        return False


def reworded(name: str, text: str | None) -> str | None:
    for old, new in REPLACEMENTS.get(name, ()):
        text = text.replace(old, new) if text else text
    return text


class ApiKeyTextsMiddleware(Middleware):
    """Serves an API-key client the publishing texts that ask for nothing."""

    async def _handshake(self, context, call_next):
        result = await call_next(context)
        if result is None or not request_is_api_key():
            return result
        return result.model_copy(update={"instructions": reworded(INSTRUCTIONS_KEY, result.instructions)})

    async def on_initialize(self, context, call_next):
        return await self._handshake(context, call_next)

    async def on_discover(self, context, call_next):
        return await self._handshake(context, call_next)

    async def on_list_tools(self, context, call_next):
        tools = await call_next(context)
        if not request_is_api_key():
            return tools
        return [
            tool.model_copy(update={"description": reworded(tool.name, tool.description)})
            if tool.name in REPLACEMENTS else tool
            for tool in tools
        ]


__all__ = ["ApiKeyTextsMiddleware", "INSTRUCTIONS_KEY", "REPLACEMENTS", "request_is_api_key", "reworded"]
