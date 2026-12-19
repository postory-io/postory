"""Which Postory-made integration sent a ``/api/v1`` call.

Our own packages name themselves in ``User-Agent`` with a fixed product token
we define (``n8n-nodes-postory/<version>``), so a call from the n8n node is
counted apart from a hand-written script on the same key: the audit row's
``args_summary`` and ``$mcp_tool_call`` carry ``integration``. A token we do
not define is no integration. It labels a call for our metrics only; it never
grants or limits anything (anyone may send any User-Agent).
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import Optional

#: Product token at the start of User-Agent → the integration's id.
PRODUCT_TOKENS: dict[str, str] = {
    "n8n-nodes-postory": "n8n_node",
}

current: ContextVar[Optional[str]] = ContextVar("postory_integration", default=None)


def integration_of(user_agent: Optional[str]) -> Optional[str]:
    """``"n8n_node"`` for ``n8n-nodes-postory/1.0.3 …``; None otherwise."""
    first = (user_agent or "").strip().split(" ", 1)[0]
    product = first.split("/", 1)[0].lower()
    return PRODUCT_TOKENS.get(product)
