"""Opaque pagination cursors and the one list envelope every read tool returns.

Cursors are base64url JSON. Opaque so the shape can change without breaking a
client that stored one, and so an agent cannot hand-craft a cursor into someone
else's page — the scope is re-derived from the token on every call; the cursor
only ever carries a position.

Split out of ``app.mcp.common`` to keep that module under the
500-line cap. ``common`` re-exports every name here, so every importer keeps
working; it depends only on ``app.mcp.errors``, never back on ``common``.
"""

from __future__ import annotations

import base64
import json
from typing import Optional

from app.mcp.errors import McpFailure

#: THE message for every malformed, forged or out-of-scope cursor. One string,
#: in one place: a cursor is opaque, so the client can do nothing with a
#: difference between "not base64", "not our shape" and "an offset we would
#: never issue" — and four copies of the sentence is four chances to leak which
#: check failed.
BAD_CURSOR = "cursor is not a cursor Postory issued. Start again without one."


def bad_cursor() -> McpFailure:
    """The failure to raise. ``raise bad_cursor()`` at every call site."""
    return McpFailure(BAD_CURSOR, code="bad_cursor")


def encode_cursor(payload: dict) -> str:
    raw = json.dumps(payload, separators=(",", ":"), default=str).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: Optional[str]) -> dict:
    """The dict a cursor carries, or ``bad_cursor``. Empty for no cursor."""
    if cursor is None or cursor == "":
        return {}
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode()))
    except Exception:
        raise bad_cursor()
    if not isinstance(payload, dict) or not payload:
        raise bad_cursor()
    return payload


def page_envelope(
    items: list[dict],
    *,
    has_more: bool,
    next_cursor: Optional[str],
    total: Optional[int] = None,
) -> dict:
    """The one list shape every read tool returns.

    ``total`` is only in the body when the caller asked for it: a COUNT over a
    whole archive on every page of a scroll is the most expensive thing these
    tools can be made to do, and an agent almost never needs it.
    """
    body: dict = {"items": items, "has_more": has_more}
    if has_more and next_cursor:
        body["next_cursor"] = next_cursor
    if total is not None:
        body["total"] = total
    return body
