"""Fixed texts that name money only where this edition sells it: ``[$text$]`` reads as ``sold(text)``,
``[$text|plain$]`` as ``sold(text, plain)`` (``edition_text``). The MCP tools' descriptions and titles
(``mcp.registry``) and the public API's operations (``api.v1_invoke.ProblemRoute``) pass through it; a model takes
:func:`sold_docs`, a field's description calls it, or ``sold``, itself."""

from __future__ import annotations

import re
from typing import Optional

from app.edition_text import sold

_SOLD = re.compile(r"\[\$(.*?)(?:\|(.*?))?\$\]", re.S)

#: A credit field of a shared answer, where this edition sells nothing: what it reads (the cloud: no words).
ALWAYS_ZERO = sold("", "Always 0 on a self-hosted server.") or None
#: The same of an AI image's or video's price: the one charge a self-hosted server can meet (``ai_prices``).
ZERO_UNLESS_LINKED = sold("", (
    "0 when this server's own AI keys make it; when its AI goes through a linked Postory Cloud account, "
    "what that account spends on it."
)) or None


def sold_doc(text: Optional[str]) -> Optional[str]:
    """``text`` with each ``[$…$]`` slot read for this edition."""
    if not text or "[$" not in text:
        return text
    return _SOLD.sub(lambda m: sold(m[1], m[2] or ""), text)


def sold_docs(obj):
    """A decorator: ``obj``'s docstring read by :func:`sold_doc` (a response model's, read when its schema is)."""
    obj.__doc__ = sold_doc(obj.__doc__)
    return obj
