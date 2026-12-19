"""Read the current user's audit trail without exposing stored client secrets.

Attribution survives revocation and missing registrations through client_id.
Filters and filter options are scoped before any client data is looked up.
A call made with a ``pst_`` key carries ``client_kind`` ``api_key``
and the key's name as ``client_label`` (the web words the prefix per
locale); ``client_name`` stays the one English string, "API key · <name>", for
every other reader. The key's grant has no client registration
(``mcp_client_names``).
"""
import math
import re
from uuid import UUID

from sqlalchemy import and_, func
from sqlalchemy.orm import Session

from app.mcp.audit import AUDIT_RETENTION_DAYS
from app.services.mcp_activity_replies import stamp_replies
from app.models.api_key import ApiKey
from app.models.mcp_oauth import McpAuditEvent, McpOAuthClient, McpOAuthGrant
from app.services.mcp_client_names import ClientIdentity, identity_fields, identity_for
from app.models.social_connection import SocialConnection
from app.models.user import User

_ID = re.compile(r"[0-9a-fA-F-]{8,64}\Z")
_KEY = re.compile(r"[a-zA-Z][a-zA-Z0-9_]{0,63}\Z")
_HOST = re.compile(r"[a-zA-Z0-9.-]{1,253}\Z")


#: Rows of these classes are access changes, not tool calls.
NOT_CALL_CLASSES = ("SETTINGS", "AUTH")


def call_clause(channel: str | None = None):
    """Tool-call rows, all or one channel's. ``transport`` is NULL on rows from before the
    column and on the upload card's, all of them MCP."""
    calls = McpAuditEvent.tool_class.notin_(NOT_CALL_CLASSES)
    if channel is None:
        return calls
    return and_(calls, func.coalesce(McpAuditEvent.transport, "mcp") == ("rest" if channel == "api" else "mcp"))


def _channel(row: McpAuditEvent) -> str | None:
    if row.tool_class in NOT_CALL_CLASSES:
        return None
    return "api" if row.transport == "rest" else "mcp"


def safe_metadata(summary: dict | None) -> dict:
    """Defense in depth: even an old/bad writer cannot expose raw arguments."""
    result = {}
    for key, value in (summary if isinstance(summary, dict) else {}).items():
        if len(result) == 24:
            break
        if not isinstance(key, str) or not _KEY.fullmatch(key):
            continue
        if isinstance(value, (bool, int)):
            result[key] = value
        elif isinstance(value, float) and math.isfinite(value):
            result[key] = value
        elif isinstance(value, str):
            if (key == "id" or key.endswith("_id") or key == "content_sha") and _ID.fullmatch(value):
                result[key] = value
            elif key == "url_host" and _HOST.fullmatch(value):
                result[key] = value
            elif key == "approval_mode" and value in ("chat", "browser", "api_key"):
                result[key] = value
    return result


def _with_account_handles(db: Session, user: User, events: list[dict]) -> None:
    """Stamp ``account_handle`` beside every recorded ``connection_id``.

    The trail stores the id only (``mcp/audit.resolved_account``) — a handle
    changes and is not the audit's to keep — so the handle is resolved here, at
    read time, from THIS user's own connections. A disconnected account has no
    row any more and keeps just its id.
    """
    ids = set()
    for event in events:
        try:
            ids.add(UUID(str(event["metadata"]["connection_id"])))
        except (KeyError, ValueError):
            continue
    if not ids:
        return
    handles = dict(
        db.query(SocialConnection.id, SocialConnection.platform_username)
        .filter(SocialConnection.user_id == user.id, SocialConnection.id.in_(ids))
        .all()
    )
    by_text = {str(key): value for key, value in handles.items() if value}
    for event in events:
        handle = by_text.get(str(event["metadata"].get("connection_id")))
        if handle:
            event["metadata"]["account_handle"] = f"@{handle}"


def list_activity(
    db: Session, user: User, *, limit: int, before: int | None,
    client_id: str | None, status: str | None, tool: str | None, channel: str | None = None,
) -> dict:
    owned = db.query(McpAuditEvent).filter(McpAuditEvent.user_id == user.id)
    grants = db.query(McpOAuthGrant).filter(McpOAuthGrant.user_id == user.id).all()
    ids = {g.client_id for g in grants}
    ids.update(row[0] for row in owned.with_entities(McpAuditEvent.client_id).distinct() if row[0])
    who: dict[str, ClientIdentity] = {}
    if ids:
        for row in db.query(McpOAuthClient).filter(McpOAuthClient.client_id.in_(ids)).all():
            who[row.client_id] = identity_for("oauth", row.client_data, None)
    keys = {g.id: g for g in grants if (g.kind or "oauth") != "oauth"}
    if keys:
        key_names = dict(db.query(ApiKey.grant_id, ApiKey.name).filter(ApiKey.grant_id.in_(keys)).all())
        for grant_id, grant in keys.items():
            who[grant.client_id] = identity_for(grant.kind, None, key_names.get(grant_id))
    names = {cid: identity.name for cid, identity in who.items()}
    active = {g.client_id for g in grants if g.revoked_at is None and g.token_version == (user.token_version or 0)}
    query = owned
    if before is not None:
        query = query.filter(McpAuditEvent.id < before)
    if client_id is not None:
        query = query.filter(McpAuditEvent.client_id == client_id)
    if status is not None:
        query = query.filter(McpAuditEvent.status == status)
    if tool is not None:
        query = query.filter(McpAuditEvent.tool == tool)
    if channel is not None:
        query = query.filter(call_clause(channel))
    rows = query.order_by(McpAuditEvent.id.desc()).limit(limit + 1).all()
    page = rows[:limit]
    events = []
    for row in page:
        events.append({
            "id": str(row.id), "client_id": row.client_id,
            "client_name": names.get(row.client_id),
            **identity_fields(who.get(row.client_id)),
            "grant_id": str(row.grant_id) if row.grant_id else None,
            "tool": row.tool, "tool_class": row.tool_class, "channel": _channel(row),
            "status": row.status, "error_code": row.error_code,
            "created_at": row.created_at, "latency_ms": row.latency_ms,
            "metadata": safe_metadata(row.args_summary),
            **{key: str(getattr(row, key)) if getattr(row, key) else None for key in (
                "target_post_id", "target_publish_task_id", "target_scheduled_post_id",
            )},
        })
    _with_account_handles(db, user, events)
    # `answer_replies` rows: who was answered and with what, read from the rows
    # the recorded delivery ids name — the audit itself holds no content.
    stamp_replies(db, user.id, events)
    return {
        "events": events,
        "next_cursor": str(page[-1].id) if len(rows) > limit else None,
        "apps": [{"client_id": cid, "client_name": names.get(cid), **identity_fields(who.get(cid)),
                  "connected": cid in active}
                 for cid in sorted(ids, key=lambda cid: (names.get(cid) or cid).lower())],
        "tools": [row[0] for row in owned.with_entities(McpAuditEvent.tool).distinct().order_by(McpAuditEvent.tool)],
        "retention_days": AUDIT_RETENTION_DAYS,
    }
