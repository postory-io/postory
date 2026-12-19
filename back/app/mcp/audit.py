"""The MCP audit trail: one row per tool call and per security action.

Rows only. Product analytics events are the caller's choice and are sent from
``mcp/telemetry.py`` (``$mcp_tool_call`` for real tools) and
``mcp/telemetry_lifecycle.py`` (Settings and OAuth rows get their own named
events) — so a ``grant.revoke`` or ``oauth.refresh`` row never counts as a
tool call in product analytics' MCP tool stats.

Why a table and not just logs: "which agent did this to my account, and when"
is a question a user and support will ask after the fact, and a 90-day log
sweep is not a place to answer it from. Retention is 180 days — longer than the
technical-log policy on purpose, because this is a security record
and ``tasks.retention.purge_mcp_junk`` enforces it.

Two hard rules:

1. **Best effort.** A failed audit write is logged (Product analytics picks up
   ``logger.error``) and never propagates: an agent's call must not fail
   because the trail could not be written. The trade-off is deliberate and it
   is the same one the rest of the app makes for analytics.
2. **No content, ever.** ``args_summary`` holds ids, counts, lengths, a URL's
   host and a sha256 of content. Never post text, never a full URL — the table
   must not become a second copy of the archive, and nothing written here may
   be able to re-enter a model's context as instructions.
"""

from __future__ import annotations

import hashlib
import logging
import re
from typing import Any, Optional
from urllib.parse import urlparse, urlsplit, urlunsplit
from uuid import UUID

logger = logging.getLogger(__name__)

#: Security record, not a technical log — see the module docstring.
AUDIT_RETENTION_DAYS = 180

#: Cap on what one call may write, so a pathological args dict cannot turn the
#: audit row into the payload.
MAX_SUMMARY_KEYS = 24


def content_fingerprint(text: str) -> str:
    """A stable handle on content we must not store. 16 hex chars is plenty to
    correlate two calls carrying the same draft."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def url_host(url: str) -> Optional[str]:
    """The host of ``url`` and nothing else — a full media URL is third-party
    content and a tracking vector."""
    try:
        return urlparse(url).hostname
    except Exception:
        return None


def bare_link(url: str) -> str:
    """``url`` without its query, fragment and user info: what may carry a credential."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    return urlunsplit((parts.scheme, parts.netloc.rsplit("@", 1)[-1], parts.path, "", ""))


def summarize(**fields: Any) -> dict:
    """Build an ``args_summary``, dropping Nones and capping the key count."""
    out: dict[str, Any] = {}
    for key, value in fields.items():
        if value is None:
            continue
        out[key] = value
        if len(out) >= MAX_SUMMARY_KEYS:
            break
    return out


_ID_VALUE = re.compile(r"\A[0-9a-fA-F-]{8,64}\Z")


def resolved_account(result: Any) -> dict:
    """``{"connection_id": …}`` — the ONE account a write actually resolved.

    The default summary records only what the agent passed, so a publish that
    fell back to the draft's own account left no account in the trail. Read off
    the call's answer instead (a ``summarize_result``, so success only): the
    top-level ``connection_id`` of a delivery, ``draft.connection_id``, or
    ``preview.account.connection_id``. An id, never a handle — the activity
    view resolves the handle at read time (``services/mcp_activity``).
    """
    if not isinstance(result, dict):
        return {}
    preview = result.get("preview")
    holders = (
        result,
        result.get("draft"),
        preview.get("account") if isinstance(preview, dict) else None,
    )
    for holder in holders:
        value = holder.get("connection_id") if isinstance(holder, dict) else None
        if isinstance(value, str) and _ID_VALUE.match(value):
            return {"connection_id": value}
    return {}


def record(
    *,
    user_id: UUID,
    tool: str,
    tool_class: str,
    status: str,
    grant_id: Optional[UUID] = None,
    client_id: Optional[str] = None,
    error_code: Optional[str] = None,
    args_summary: Optional[dict] = None,
    target_post_id: Optional[UUID] = None,
    target_publish_task_id: Optional[UUID] = None,
    target_scheduled_post_id: Optional[UUID] = None,
    latency_ms: Optional[int] = None,
    transport: Optional[str] = None,
) -> None:
    """Write one audit row. Synchronous — the registry calls it from a worker
    thread. Never raises. Sends no analytics (module docstring)."""
    from app.database import SessionLocal
    from app.models.mcp_oauth import McpAuditEvent
    from app.schemas.storable_text import storable

    db = SessionLocal()
    try:
        db.add(
            McpAuditEvent(
                user_id=user_id,
                grant_id=grant_id,
                # A refused call is audited too: text Postgres cannot store
                # (a NUL, a lone surrogate — the very input it was refused
                # for, e.g. a URL's host) is made U+FFFD, never a lost row.
                client_id=storable(client_id[:64]) if client_id else None,
                tool=tool[:64],
                tool_class=tool_class[:16],
                status=status[:16],
                error_code=error_code[:48] if error_code else None,
                args_summary=storable(args_summary) or None,
                target_post_id=target_post_id,
                target_publish_task_id=target_publish_task_id,
                target_scheduled_post_id=target_scheduled_post_id,
                latency_ms=latency_ms,
                # A tool call's transport (`mcp` | `rest`, `mcp/guard.py`);
                # None for Settings and OAuth rows.
                transport=transport[:8] if transport else None,
            )
        )
        db.commit()
    except Exception:
        db.rollback()
        logger.error(
            "Failed to write MCP audit row (tool=%s status=%s)",
            tool,
            status,
            exc_info=True,
            extra={"failure_kind": "mcp_audit_write"},
        )
    finally:
        db.close()
