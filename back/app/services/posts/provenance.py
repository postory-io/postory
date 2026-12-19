"""Which writes an agent made — the one rule every ``created_via`` check reads.

``created_via`` is a write's provenance (``services.posts.CREATED_VIA``). Two
values mean "an agent wrote this, not the user at the web": ``mcp`` (an AI app
over OAuth) and ``api`` (a ``pst_`` API key, on ``/api/v1`` or ``/mcp``) —
``McpCaller.created_via`` picks one per call (plan "…").

Every place that treats an agent's row differently — the reply gate's lane,
the owner's re-arm taking a row back from the agent, the publish guards'
grant check and the chips — asks :func:`is_agent_write` (a row's
value) or :func:`agent_write_clause` (a SQL filter), never ``== "mcp"``: an
API-key reply that skipped the reply lane would be the security hole the plan
names.
"""

from __future__ import annotations

from typing import Any, Optional

#: Every ``created_via`` an agent's write carries.
AGENT_SOURCES: tuple[str, ...] = ("mcp", "api")

#: What came from the other side of a copy linked to the cloud (``services/sync``): its owner's own write.
COPY_SOURCE = "copy"


def is_agent_write(created_via: Optional[str]) -> bool:
    """True when ``created_via`` says an agent (AI app or API key) wrote it."""
    return created_via in AGENT_SOURCES


def agent_write_clause(column: Any) -> Any:
    """``column IN AGENT_SOURCES`` — the same rule as a SQL filter."""
    return column.in_(AGENT_SOURCES)
