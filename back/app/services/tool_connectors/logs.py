"""The two records of tool connectors: content-free events and the call log.

``tool_connector_events`` (180 days, like ``mcp_audit_events``): what happened
to a connection — connected, disconnected, refresh_failed, tool_changed,
ssrf_refused, snapshot_approved — with a short ``detail`` that is only ever our
own words, a host or tool names. Never a token, a header or a server's answer.

``tool_connector_calls`` (30 days, like ``mcp_call_logs``): the broker's
row per tool call; arguments and results each cut to 16 KB by :func:`clip`.
Both are swept by ``tasks/retention.purge_mcp_junk``.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.models.tool_connector import (
    ToolConnection,
    ToolConnectorCall,
    ToolConnectorEvent,
    ToolConnectorPendingCall,
)

CONNECTED = "connected"
DISCONNECTED = "disconnected"
REFRESH_FAILED = "refresh_failed"
TOOL_CHANGED = "tool_changed"
SSRF_REFUSED = "ssrf_refused"
SNAPSHOT_APPROVED = "snapshot_approved"
EVENT_KINDS = (CONNECTED, DISCONNECTED, REFRESH_FAILED, TOOL_CHANGED, SSRF_REFUSED, SNAPSHOT_APPROVED)

EVENT_RETENTION_DAYS = 180
CALL_RETENTION_DAYS = 30
CONTENT_LIMIT_BYTES = 16 * 1024
SWEEP_BATCH = 5000


def record(db: Session, user_id: uuid.UUID, kind: str, *, connection_id: uuid.UUID | None = None,
           detail: str | None = None, connection_name: str | None = None) -> None:
    """Add one event to the session (the caller commits). The connection's name is
    kept on it (read from the row when not given), so Activity names it after a disconnect."""
    assert kind in EVENT_KINDS, kind
    if connection_name is None and connection_id is not None:
        row = db.get(ToolConnection, connection_id)
        connection_name = row.name if row is not None else None
    db.add(ToolConnectorEvent(
        user_id=user_id, connection_id=connection_id, kind=kind, detail=(detail or None) and detail[:255],
        connection_name=(connection_name or None) and connection_name[:80],
    ))


def clip(value: Any, limit: int = CONTENT_LIMIT_BYTES) -> Any:
    """``value`` as stored in the call log: itself when its JSON fits ``limit``
    bytes, else ``{"truncated": true, "bytes": n, "preview": "<first part>"}``."""
    if value is None:
        return None
    text = json.dumps(value, ensure_ascii=False, default=str)
    size = len(text.encode("utf-8"))
    if size <= limit:
        return value
    preview = text.encode("utf-8")[: limit - 256].decode("utf-8", errors="ignore")
    # The preview is stored as a JSON string, escaped once more: shrink it until the
    # whole value fits ``limit`` (a text of quotes or newlines nearly doubles).
    while True:
        clipped = {"truncated": True, "bytes": size, "preview": preview}
        over = len(json.dumps(clipped, ensure_ascii=False).encode("utf-8")) - limit
        if over <= 0 or not preview:
            return clipped
        raw = preview.encode("utf-8")
        preview = raw[: max(0, len(raw) - over - 8)].decode("utf-8", errors="ignore")


def _sweep(db: Session, model, cutoff: datetime) -> int:
    ids = [row_id for (row_id,) in db.query(model.id).filter(model.created_at < cutoff).limit(SWEEP_BATCH).all()]
    if not ids:
        return 0
    return db.query(model).filter(model.id.in_(ids)).delete(synchronize_session=False)


def purge(db: Session, now: datetime) -> dict[str, int]:
    """One batch of each sweep: calls and pending approvals past 30 days, events past 180
    (the caller commits)."""
    return {
        "tool_connector_calls_deleted": _sweep(db, ToolConnectorCall, now - timedelta(days=CALL_RETENTION_DAYS)),
        "tool_connector_events_deleted": _sweep(db, ToolConnectorEvent, now - timedelta(days=EVENT_RETENTION_DAYS)),
        # A pending approval holds the call's arguments and outcome: content, like the calls.
        "tool_connector_pending_calls_deleted": _sweep(
            db, ToolConnectorPendingCall, now - timedelta(days=CALL_RETENTION_DAYS)),
    }
