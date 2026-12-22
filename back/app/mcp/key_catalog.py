"""What an MCP client on a ``pst_`` API key is told about publishing.

A key with publish permission is the consent (a script or a
pipeline must not wait for a yes), so the instructions and the publishing
tools' descriptions served to such a client drop the "show it and wait" rule.
An AI app signed in over OAuth gets the registered texts unchanged: it has a
person in its chat, and the ChatGPT listing promises their yes first.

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
        "Publish now: `preflight_publish`, end your turn; `publish_draft` only on "
        "the user's next-message yes; approval_url: user approves there, never "
        "operate it.",
        "Publish now: `preflight_publish`, then `publish_draft` with its token; this "
        "API key needs no approval.",
    )],
    "preflight_publish": [(
        "**Approval, per the user's Postory setting:**\n"
        "- **`approval_url` returned**: the user signs into Postory at that link and\n"
        "  approves this exact delivery there, by hand; a yes in the chat does not count.\n"
        "- **no `approval_url`**: the user approves in the chat: they see the preview (each\n"
        "  account, full text of every part, media[$, any price$]), and `publish_draft` follows\n"
        "  a yes in their next message, not in this same turn.",
        "**No approval:** this connection uses the user's API key, so there is no\n"
        "yes to wait for: call `publish_draft` with the token.",
    )],
    "publish_draft": [
        ("accounts now, once the user has approved it.", "accounts now."),
        (
            "**Approval:** where preflight returned an `approval_url`, it is the user's approval\n"
            "there; a yes in the chat does not count. Where it did not, it is a yes in the\n"
            "user's message after they saw the preview, so not in the same turn as\n"
            "`preflight_publish`.\n"
            "`browser_approval_required`: the user has since turned on approval in\n"
            "Postory: preflight again.",
            "**No approval:** this connection uses the user's API key: call this right\n"
            "after `preflight_publish`.",
        ),
        ("\n`approval_pending`: the token stays good while the user decides.", ""),
    ],
    "get_replies_to_answer": [(
        "it previews[$ and prices$] first, and the user's yes on\n"
        "that preview comes before the send, which uses the token.",
        "it previews[$ and prices$] first, then the send uses the token.",
    )],
    "answer_replies": [(
        "- **`approval_url` returned**: the user approves the batch in Postory at that\n"
        "  link, by hand; a yes in the chat does not count.\n"
        "- **no `approval_url`**: the user approves in the chat: they see every reply (who\n"
        "  it answers and the exact text)[$, any `cost.credits_total`$] and that replies use the\n"
        "  account queue, at least a minute apart. The second call follows a yes given\n"
        "  after they saw [$that price|them$], not one given before.",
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
