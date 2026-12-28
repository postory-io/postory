"""What the tool-connector tools DO — the user's connections to outside services
the Postory Agent reads (Notion, Canva, a custom MCP server…), managed from an AI
app or ``/api/v1``.

The DB half of ``tools_tool_connectors.py`` over A1's own services
(``services/tool_connectors/service.py``, ``manage.py``). Manage only: a
connector's tools are never callable through Postory's MCP or API (a confused
deputy and a token relay; the one fixed operation that runs on a connector
is ``voice_sample_ops``).

What an answer never carries: a token, an API key or a client secret (no field
reads one), a tool's description (a third party's text written to steer a
model: the user reads it in Settings → Connectors), an activity's arguments,
results or event detail (content-free, like ``mcp_audit_events``).

What differs from the web, on purpose: "Always allow" on a tool that can write,
and approving a changed tool list, are the user's own acts in the web app
(``manage.POLICY_IN_APP_ONLY``; no operation approves a review). Connecting is an
OAuth consent in the user's browser, so :func:`connect_link` answers the
Settings → Connectors link that starts it.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional
from urllib.parse import quote

from app.mcp.common import parse_uuid
from app.mcp.errors import McpFailure
from app.services.tool_connectors import catalog
from app.services.tool_connectors import errors as E
from app.services.tool_connectors.errors import ToolConnectorError

#: What ``get_tool_connector_link`` takes: a catalog slug, or ``custom`` (any HTTPS MCP server).
ConnectorSlug = Literal[tuple(e.slug for e in catalog.CATALOG) + (catalog.CUSTOM,)]  # type: ignore[valid-type]
Policy = Literal["always", "ask", "off"]

ACTIVITY_DEFAULT = 20
ACTIVITY_MAX = 100
ACTIVITY_MAX_OFFSET = 10_000

NOT_FOUND_MESSAGE = "No tool connector of this user has that connection_id."


def _iso(value):
    return value.isoformat() if isinstance(value, datetime) else value


def settings_url(slug: Optional[str] = None) -> str:
    """Settings → Connectors; with ``slug``, the page opens that connector's connect."""
    from app.config import settings

    base = f"{settings.frontend_url.rstrip('/')}/settings/connectors"
    return f"{base}?connect={quote(slug, safe='')}" if slug else base


def _failure(exc: ToolConnectorError) -> McpFailure:
    """A1's coded refusal as MCP's; another user's connection is the same ``not_found``."""
    if exc.code == E.NOT_FOUND:
        return McpFailure(NOT_FOUND_MESSAGE, code="not_found")
    return McpFailure(exc.detail, code=exc.code, **exc.fields)


def _session():
    from app.database import SessionLocal

    return SessionLocal()


def _writer(db, caller):
    """The caller's user. The plan is asked by ``gates.admit`` per tool: in view mode a
    connector can only be disconnected."""
    from app.mcp.gates import require_writer

    return require_writer(db, caller, read_only_ok=True)


def connection_entry(row, names: Optional[set[str]] = None) -> dict[str, Any]:
    """A connection as an AI app or an API client reads it: facts and our own
    words only — no secret, no tool description. ``tool_counts`` always; ``tools``
    for the ``names`` asked, all of them when None. A list of every tool of every
    connection was 85 KB for six of them: the list carries counts alone."""
    from app.services.tool_connectors import snapshot

    pending = row.pending_snapshot
    review = snapshot.diff(row.tools_snapshot or [], pending) if pending is not None else None
    changed = set(review["changed"]) if review else set()
    every = row.tools_snapshot or []
    policies = [tool.get("policy") for tool in every]
    return {
        "connection_id": str(row.id),
        "slug": row.provider_slug,
        "name": row.name,
        "status": row.status,
        "enabled": row.is_enabled,
        "auth_kind": row.auth_kind,
        "scopes": row.scopes,
        "tool_counts": {"total": len(every), **{p: policies.count(p) for p in ("always", "ask", "off")}},
        "tools": [
            {
                "name": tool["name"],
                "read_only": snapshot.is_read_only(tool),
                "destructive": snapshot.is_destructive(tool),
                "policy": tool.get("policy"),
                "changed": tool["name"] in changed,
            }
            for tool in every
            if names is None or tool["name"] in names
        ],
        "review": review,
        "last_error_code": row.last_error_code,
        "created_at": _iso(row.created_at),
    }


# --------------------------------------------------------------------------- #
# Reads
# --------------------------------------------------------------------------- #
def list_connectors(caller, connection_id: Optional[str] = None) -> dict:
    """``list_tool_connectors``: the user's connections and the catalog; with
    ``connection_id``, that connection alone with its ``tools``."""
    from app.services.tool_connectors import service

    db = _session()
    try:
        rows = service.list_connections(db, caller.user_id)
        mine = {r.server_url: r for r in rows}
        entries = []
        for entry in catalog.CATALOG:
            row = mine.get(entry.server_url)
            entries.append({
                "slug": entry.slug, "name": entry.name, "description": entry.description,
                "connection_id": str(row.id) if row else None,
            })
        if connection_id is None:
            listed = [{k: v for k, v in connection_entry(r, set()).items() if k != "tools"} for r in rows]
        else:
            wanted = parse_uuid(connection_id, "connection_id")
            listed = [connection_entry(r) for r in rows if r.id == wanted]
            if not listed:
                raise McpFailure(NOT_FOUND_MESSAGE, code="not_found")
        return {
            "connections": listed,
            "count": len(rows),
            "limit": service.MAX_CONNECTIONS,
            "catalog": entries,
            "settings_url": settings_url(),
        }
    finally:
        db.close()


def connect_link(caller, slug: str) -> dict:
    """``get_tool_connector_link``: the Settings → Connectors link that starts this
    connector's connect (an OAuth consent happens only in the user's browser)."""
    from app.services.tool_connectors import service

    entry = catalog.entry(slug)
    if entry is None and slug != catalog.CUSTOM:
        raise McpFailure("slug is not a connector Postory offers.", code="invalid_argument")
    db = _session()
    try:
        rows = service.list_connections(db, caller.user_id)
        row = next((r for r in rows if entry is not None and r.server_url == entry.server_url), None)
        full = row is None and len(rows) >= service.MAX_CONNECTIONS
        return {
            "slug": slug,
            "name": entry.name if entry else "Custom MCP server",
            "connect_url": settings_url(slug),
            "connection_id": str(row.id) if row else None,
            "status": row.status if row else None,
            "limit_reached": full,
            "limit": service.MAX_CONNECTIONS,
        }
    finally:
        db.close()


def activity(caller, limit: int = ACTIVITY_DEFAULT, offset: int = 0) -> dict:
    """``list_tool_connector_activity``: calls and events, newest first, one page;
    no arguments, results or event detail."""
    from app.services.tool_connectors import service

    limit = max(1, min(int(limit), ACTIVITY_MAX))
    offset = max(0, min(int(offset), ACTIVITY_MAX_OFFSET))
    db = _session()
    try:
        page = service.activity(db, caller.user_id, limit=limit, offset=offset)
    finally:
        db.close()
    items = []
    for item in page["items"]:
        base = {
            "type": item["type"], "id": item["id"], "connection_id": item["connection_id"],
            "connection_name": item["connection_name"], "created_at": _iso(item["created_at"]),
        }
        if item["type"] == "call":
            base.update(tool=item["tool"], kind=item["kind"], decision=item["decision"], status=item["status"],
                        duration_ms=item["duration_ms"], error_code=item["error_code"])
        else:
            base.update(event=item["kind"])
        items.append(base)
    return {"items": items, "next_offset": page["next_offset"]}


# --------------------------------------------------------------------------- #
# Writes
# --------------------------------------------------------------------------- #
def update_connector(caller, connection_id: str, enabled: Optional[bool] = None,
                     policies: Optional[dict[str, str]] = None, name: Optional[str] = None) -> dict:
    """``update_tool_connector``: on/off, tools' policies, the name; a value already
    so is a success (``changed`` empty)."""
    from app.mcp.common import invalid_argument
    from app.services.tool_connectors import manage

    wanted = parse_uuid(connection_id, "connection_id")
    if enabled is None and not policies and name is None:
        raise invalid_argument("Send enabled, policies or name: nothing to change.")
    db = _session()
    try:
        _writer(db, caller)
        try:
            row, changed = manage.update(db, caller.user_id, wanted, enabled=enabled, policies=policies, name=name)
        except ToolConnectorError as exc:
            db.rollback()
            raise _failure(exc) from None
        return {"connection": connection_entry(row, set(policies or ())), "changed": changed}
    finally:
        db.close()


async def disconnect_connector(caller, connection_id: str) -> dict:
    """``disconnect_tool_connector``: revoke at the server where it offers it, then
    delete the connection and its tokens. The DB work is short and the revoke is
    one bounded request (``oauth.revoke``, 10 s), as the web route runs it."""
    import anyio.to_thread

    from app.services.tool_connectors import service

    wanted = parse_uuid(connection_id, "connection_id")

    def _gate() -> dict:
        db = _session()
        try:
            _writer(db, caller)
            try:
                row = service.get(db, caller.user_id, wanted)
            except ToolConnectorError as exc:
                raise _failure(exc) from None
            return {"connection_id": str(row.id), "slug": row.provider_slug, "name": row.name}
        finally:
            db.close()

    brief = await anyio.to_thread.run_sync(_gate)
    db = _session()
    try:
        try:
            revoked = await service.disconnect(db, caller.user_id, wanted)
        except ToolConnectorError as exc:
            db.rollback()
            raise _failure(exc) from None
    finally:
        db.close()
    return {**brief, "disconnected": True, "revoked_at_server": bool(revoked)}
