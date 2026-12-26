"""Tool connections of one user: connect, list, change, review, disconnect, activity.

The web routes (``api/routes/tool_connectors.py``) are thin over this; C1's MCP
and API v1 operations will call the same functions (manage only — a connector is
never callable through Postory's own MCP or API: confused deputy). Every outbound
step goes through ``outbound`` (pinned, https only, bounded); a refusal by the
address guard writes an ``ssrf_refused`` event. No transaction stays open across
a network call; no answer carries a secret (``view`` is the one serializer). What
locks a row runs off the event loop: a token refresh may hold it for 20 seconds.
"""

from __future__ import annotations

import logging
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, AsyncIterator
from urllib.parse import urlsplit

from sqlalchemy.orm import Session, defer

from app.models.tool_connector import ToolConnection, ToolConnectorCall, ToolConnectorEvent
from app.services import analytics
from app.services.loop_safe_locks import run_off_loop
from app.services.tool_connectors import (
    catalog,
    credentials,
    discovery,
    logs,
    mcp_client,
    oauth,
    outbound,
    snapshot,
    tokens,
)
from app.services.tool_connectors import errors as E
from app.services.tool_connectors.errors import ToolConnectorError

logger = logging.getLogger(__name__)

MAX_CONNECTIONS = 10
MAX_URL_CHARS = 2048
ACTIVITY_MAX_LIMIT = 100

CONNECTED, RECONNECT, REVIEW, ERROR = "connected", "reconnect", "review", "error"

_OUTBOUND_CODES = {
    outbound.NOT_HTTPS: (E.URL_INVALID, "Use an https:// address."),
    outbound.UNSAFE_HOST: (E.UNSAFE_URL, "This address points to a private network and can't be used."),
    outbound.REDIRECT_REFUSED: (E.REDIRECT_REFUSED, "The server redirected somewhere Postory doesn't follow."),
    outbound.TOO_LARGE: (E.RESPONSE_TOO_LARGE, "The server's answer was too large."),
    outbound.TIMEOUT: (E.UNREACHABLE, "The server took too long to answer."),
    outbound.UNREACHABLE: (E.UNREACHABLE, "Postory couldn't reach this server."),
}


@asynccontextmanager
async def _guarded(db: Session, user_id: uuid.UUID, connection_id: uuid.UUID | None = None) -> AsyncIterator[None]:
    """Turn an outbound refusal or an MCP failure into a coded error; record an
    ``ssrf_refused`` event for a private target."""
    try:
        yield
    except outbound.OutboundRefused as exc:
        if exc.ssrf:
            db.rollback()
            logs.record(db, user_id, logs.SSRF_REFUSED, connection_id=connection_id, detail=f"refused {exc.host or '?'}")
            db.commit()
        code, detail = _OUTBOUND_CODES.get(exc.reason, (E.UNREACHABLE, "Postory couldn't reach this server."))
        raise ToolConnectorError(code, detail, host=exc.host) from None
    except mcp_client.McpAuthRequired:
        raise ToolConnectorError(E.AUTH_REJECTED, "The server did not accept the credentials.") from None
    except mcp_client.McpServerError as exc:
        raise ToolConnectorError(E.SERVER_ERROR, "The server's answer was not a valid MCP answer.", reason=exc.reason) from None


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- reading ---------------------------------------------------------------


def view(connection: ToolConnection, *, detail: bool = False) -> dict[str, Any]:
    """A connection as the web shows it — never a secret. ``detail`` adds each
    tool's input schema and annotations, and the review's changed fields old and
    new (one connection's page; the list stays small)."""
    pending = connection.pending_snapshot
    approved = connection.tools_snapshot or []
    shown = snapshot.detail if detail else snapshot.public
    review = snapshot.diff(approved, pending) if pending is not None else None
    if review is not None and detail:
        review = {**review, "changes": snapshot.changes(approved, pending)}
    return {
        "id": str(connection.id),
        "provider_slug": connection.provider_slug,
        "name": connection.name,
        "chat_slug": chat_slug(connection),
        "server_url": connection.server_url,
        "status": connection.status,
        "enabled": connection.is_enabled,
        "auth_kind": connection.auth_kind,
        "registration_method": connection.registration_method,
        "tools": [shown(t) for t in approved],
        "review": review,
        "pending_tools": [shown({**t, "policy": None}) for t in pending] if pending is not None else None,
        "last_error_code": connection.last_error_code,
        "tools_checked_at": connection.tools_checked_at,
        "created_at": connection.created_at,
        "updated_at": connection.updated_at,
    }


def chat_slug(connection: ToolConnection) -> str:
    """The connection's stored ``@slug``, the one a chat message names it by (``at_namespace``)."""
    return connection.chat_slug


def list_connections(db: Session, user_id: uuid.UUID) -> list[ToolConnection]:
    return (
        db.query(ToolConnection).filter(ToolConnection.user_id == user_id)
        .order_by(ToolConnection.created_at.asc()).all()
    )


def get(db: Session, user_id: uuid.UUID, connection_id: uuid.UUID, *, lock: bool = False) -> ToolConnection:
    query = db.query(ToolConnection).filter(ToolConnection.id == connection_id, ToolConnection.user_id == user_id)
    row = (query.with_for_update() if lock else query).one_or_none()
    if row is None:
        raise ToolConnectorError(E.NOT_FOUND, "Connector not found.")
    return row


def catalog_view(db: Session, user_id: uuid.UUID) -> list[dict[str, Any]]:
    """The catalog with each entry's connection of this user, if any."""
    mine = {c.server_url: c for c in list_connections(db, user_id)}
    out = []
    for entry in catalog.CATALOG:
        connection = mine.get(entry.server_url)
        out.append({
            "slug": entry.slug, "name": entry.name, "description": entry.description,
            "server_url": entry.server_url, "logo": entry.logo, "auth": entry.auth,
            "key_url": entry.key_url or None,
            "connection_id": str(connection.id) if connection else None,
            "status": connection.status if connection else None,
        })
    return out


# --- connecting --------------------------------------------------------------


def _custom_url(raw: str) -> str:
    url = (raw or "").strip()
    if len(url) > MAX_URL_CHARS:
        raise ToolConnectorError(E.URL_INVALID, "This address is too long.")
    try:
        outbound.check_url(url)
        fragment = urlsplit(url).fragment
    except (outbound.OutboundRefused, ValueError):
        raise ToolConnectorError(E.URL_INVALID, "Use an https:// address of an MCP server.") from None
    if fragment:
        raise ToolConnectorError(E.URL_INVALID, "Use an https:// address of an MCP server.")
    return url


def _check_room(db: Session, user_id: uuid.UUID, server_url: str) -> None:
    """Refuse an 11th connection; a reconnect of the same server always passes."""
    rows = db.query(ToolConnection.server_url).filter(ToolConnection.user_id == user_id).all()
    urls = {u for (u,) in rows}
    if server_url not in urls and len(urls) >= MAX_CONNECTIONS:
        raise ToolConnectorError(E.LIMIT_REACHED, f"You can connect up to {MAX_CONNECTIONS} tools.", limit=MAX_CONNECTIONS)


def _resolve_target(slug: str | None, name: str | None, url: str | None) -> tuple[str, str, str]:
    """(slug, name, server_url) of a catalog entry or a custom server."""
    if slug and slug != catalog.CUSTOM:
        entry = catalog.entry(slug)
        if entry is None:
            raise ToolConnectorError(E.UNKNOWN_PROVIDER, "This connector is not in the catalog.")
        return entry.slug, entry.name, entry.server_url
    server_url = _custom_url(url or "")
    known = next((e for e in catalog.CATALOG if e.server_url == server_url), None)
    if known is not None:
        return known.slug, known.name, known.server_url
    label = (name or "").strip()[:80] or (urlsplit(server_url).hostname or "Custom")[:80]
    return catalog.CUSTOM, label, server_url


async def start(db: Session, user_id: uuid.UUID, *, slug: str | None, name: str | None = None,
                url: str | None = None, api_key: str | None = None) -> dict[str, Any]:
    """Begin a connect: ``{"status": "authorize", "authorize_url"}`` for OAuth, or
    ``{"status": "connected", "connection"}`` for a key or a server needing no auth."""
    credentials.require_key()
    slug, name, server_url = _resolve_target(slug, name, url)
    _check_room(db, user_id, server_url)
    key = (api_key or "").strip() or None
    entry = catalog.entry(slug)
    if key is None and entry is not None and entry.auth == "api_key":
        raise ToolConnectorError(E.API_KEY_REQUIRED, f"Paste your {entry.name} API key to connect.")
    db.commit()
    async with _guarded(db, user_id):
        if key is not None:
            tools = await mcp_client.list_tools(server_url, mcp_client.ServerAuth(bearer=key))
            row = await run_off_loop(_save, db, user_id, slug=slug, name=name, server_url=server_url,
                                     auth_kind="api_key", tools=tools, secrets={"api_key": key})
            return {"status": CONNECTED, "connection": view(row)}
        plan = await discovery.discover(server_url)
        if plan is None:
            tools = await mcp_client.list_tools(server_url, mcp_client.ServerAuth())
            row = await run_off_loop(_save, db, user_id, slug=slug, name=name, server_url=server_url,
                                     auth_kind="none", tools=tools, secrets={})
            return {"status": CONNECTED, "connection": view(row)}
        authorize_url = await oauth.start(db, user_id, plan, slug=slug, name=name)
    return {"status": "authorize", "authorize_url": authorize_url}


async def complete(db: Session, user_id: uuid.UUID, *, code: str, state: str, iss: str | None) -> ToolConnection:
    """Finish an OAuth connect: the state (once, owner-bound), the code for tokens,
    the first ``tools/list`` with them, the row."""
    credentials.require_key()
    payload = oauth.consume(user_id, state, iss)
    server_url = payload["server_url"]
    _check_room(db, user_id, server_url)
    async with _guarded(db, user_id):
        tokens, client_secret = await oauth.exchange(db, payload, code)
        tools = await mcp_client.list_tools(server_url, mcp_client.ServerAuth(
            bearer=tokens.access_token, known=tuple(v for v in (tokens.refresh_token, client_secret) if v)))
    return await run_off_loop(
        _save, db, user_id, slug=payload["slug"], name=payload["name"], server_url=server_url, auth_kind="oauth",
        tools=tools,
        secrets={"access_token": tokens.access_token, "refresh_token": tokens.refresh_token,
                 "client_secret": client_secret},
        oauth_fields={
            "client_id": payload["client_id"], "registration_method": payload["registration_method"],
            "expires_at": tokens.expires_at, "scopes": tokens.scope or payload.get("scopes") or None,
            "oauth_meta": {
                "issuer": payload["issuer"], "token_endpoint": payload["token_endpoint"],
                "revocation_endpoint": payload.get("revocation_endpoint"), "resource": payload["resource"],
                "token_endpoint_auth_method": payload.get("auth_method") or "none",
            },
        },
    )


def _off_by_default(slug: str) -> tuple[str, ...]:
    entry = catalog.entry(slug)
    return entry.off_by_default if entry else ()


def _save(db: Session, user_id: uuid.UUID, *, slug: str, name: str, server_url: str, auth_kind: str,
          tools: list[dict], secrets: dict[str, str | None], oauth_fields: dict | None = None) -> ToolConnection:
    """Create or (a reconnect) update the user's row for ``server_url``. A new row's ``@slug`` is chosen
    here under the user's namespace lock and kept; a reconnect keeps its own (``at_namespace``)."""
    from app.services import at_namespace

    live = snapshot.live(tools)
    at_namespace.lock(db, user_id)  # before the row lock: element writes take it first too
    row = (
        db.query(ToolConnection)
        .filter(ToolConnection.user_id == user_id, ToolConnection.server_url == server_url)
        .with_for_update().one_or_none()
    )
    reconnect = row is not None
    if row is None:
        _check_room(db, user_id, server_url)
        row = ToolConnection(id=uuid.uuid4(), user_id=user_id, server_url=server_url, provider_slug=slug, name=name,
                             auth_kind=auth_kind)
        db.add(row)
    if not row.chat_slug:
        row.chat_slug = at_namespace.allocate_chat_slug(db, user_id, provider_slug=slug, name=name,
                                                        connection_id=row.id)
    previous = row.tools_snapshot if reconnect else None
    row.provider_slug, row.name, row.auth_kind = slug, name, auth_kind
    row.access_token = secrets.get("access_token")
    row.refresh_token = secrets.get("refresh_token")
    row.api_key = secrets.get("api_key")
    row.client_secret = secrets.get("client_secret")
    fields = oauth_fields or {}
    row.client_id = fields.get("client_id")
    row.registration_method = fields.get("registration_method")
    row.expires_at = fields.get("expires_at")
    row.scopes = fields.get("scopes")
    row.oauth_meta = fields.get("oauth_meta") or {}
    row.tools_snapshot = snapshot.approved(live, previous, _off_by_default(slug))
    row.pending_snapshot = None
    row.status = CONNECTED
    row.last_error_code = None
    row.tools_checked_at = _now()
    # A new grant (maybe another account): approvals made under the old one go stale.
    row.identity = uuid.uuid4().hex
    db.flush()
    logs.record(db, user_id, logs.CONNECTED, connection_id=row.id,
                detail=f"{'reconnected' if reconnect else 'connected'} {slug}, {len(live)} tools")
    db.commit()
    analytics.capture(distinct_id=user_id, event="connector_connected", properties={
        "provider": slug, "auth_kind": auth_kind, "tool_count": len(live), "reconnect": reconnect,
    })
    return row


# --- changing ----------------------------------------------------------------


def update(db: Session, user_id: uuid.UUID, connection_id: uuid.UUID, *, enabled: bool | None = None,
           policies: dict[str, str] | None = None) -> ToolConnection:
    row = get(db, user_id, connection_id, lock=True)
    if policies:
        row.tools_snapshot = snapshot.set_policies(row.tools_snapshot or [], policies)
    if enabled is not None:
        row.is_enabled = enabled
    db.commit()
    return row


def approve_snapshot(db: Session, user_id: uuid.UUID, connection_id: uuid.UUID) -> ToolConnection:
    """The user approves the live tool list under review: it becomes the snapshot."""
    row = get(db, user_id, connection_id, lock=True)
    if row.pending_snapshot is None:
        raise ToolConnectorError(E.NOTHING_TO_REVIEW, "Nothing changed on this connector.")
    change = snapshot.diff(row.tools_snapshot or [], row.pending_snapshot)
    row.tools_snapshot = snapshot.approved(row.pending_snapshot, row.tools_snapshot, _off_by_default(row.provider_slug))
    row.pending_snapshot = None
    if row.status == REVIEW:
        row.status = CONNECTED
    logs.record(db, user_id, logs.SNAPSHOT_APPROVED, connection_id=row.id, detail=_names(change))
    db.commit()
    return row


def _names(change: dict[str, list[str]]) -> str:
    parts = [f"{k}: {', '.join(v)}" for k, v in change.items() if v]
    return "; ".join(parts)[:255] or "no change"


async def refresh_tools(db: Session, user_id: uuid.UUID, connection_id: uuid.UUID) -> ToolConnection:
    """Re-list the server's tools; a list that differs from the approved one is
    kept for review (status ``review``), the snapshot itself is not changed."""
    row = get(db, user_id, connection_id)
    server_url, row_id = row.server_url, row.id
    db.commit()
    try:
        auth = await tokens.fresh_auth(row_id)  # refreshed under the row lock when it is due
        async with _guarded(db, user_id, row_id):
            try:
                tools = await mcp_client.list_tools(server_url, auth)
            except mcp_client.McpAuthRequired as exc:
                if exc.status != 401:  # a 403 is no expired token: refreshing would not help
                    raise
                auth = await tokens.fresh_auth(row_id, stale_bearer=auth.bearer or "")
                tools = await mcp_client.list_tools(server_url, auth)
    except ToolConnectorError as exc:
        await run_off_loop(_keep_refresh_error, db, user_id, connection_id, exc.code)
        raise
    return await run_off_loop(_keep_live, db, user_id, connection_id, snapshot.live(tools))


def _keep_refresh_error(db: Session, user_id: uuid.UUID, connection_id: uuid.UUID, code: str) -> None:
    row = get(db, user_id, connection_id, lock=True)
    row.last_error_code = code
    if code == E.AUTH_REJECTED:
        row.status = RECONNECT
    db.commit()


def _keep_live(db: Session, user_id: uuid.UUID, connection_id: uuid.UUID, live: list[dict]) -> ToolConnection:
    row = get(db, user_id, connection_id, lock=True)
    change = snapshot.diff(row.tools_snapshot or [], live)
    row.tools_checked_at = _now()
    row.last_error_code = None
    if snapshot.differs(change) and not snapshot.take_update(row, live):
        row.pending_snapshot = live
        row.status = REVIEW
        logs.record(db, user_id, logs.TOOL_CHANGED, connection_id=row.id, detail=_names(change))
    else:
        row.pending_snapshot = None
        if row.status == REVIEW:
            row.status = CONNECTED
    db.commit()
    return row


async def disconnect(db: Session, user_id: uuid.UUID, connection_id: uuid.UUID) -> bool:
    """Revoke at the server where it offers an endpoint (best effort), then delete
    the row and with it every token; whether the server took the revocation."""
    row = get(db, user_id, connection_id)
    meta = dict(row.oauth_meta or {})
    revoke_args = None
    if row.auth_kind == "oauth":
        credentials.require_key()
        revoke_args = (meta.get("revocation_endpoint"), row.client_id, row.refresh_token or row.access_token,
                       row.client_secret, meta.get("token_endpoint_auth_method"))
    slug, row_id = row.provider_slug, row.id
    db.commit()
    revoked = await oauth.revoke(*revoke_args) if revoke_args else False
    await run_off_loop(_delete, db, user_id, row_id, f"{slug}{', revoked at the server' if revoked else ''}")
    return revoked


def _delete(db: Session, user_id: uuid.UUID, connection_id: uuid.UUID, detail: str) -> None:
    row = get(db, user_id, connection_id, lock=True)
    logs.record(db, user_id, logs.DISCONNECTED, connection_id=connection_id, detail=detail)
    db.delete(row)
    db.commit()


# --- activity ----------------------------------------------------------------


def activity(db: Session, user_id: uuid.UUID, *, limit: int = 50, offset: int = 0) -> dict[str, Any]:
    """The user's calls and events, newest first, one page (``offset``/``limit``)."""
    limit = max(1, min(limit, ACTIVITY_MAX_LIMIT))
    offset = max(0, min(offset, 10_000))
    window = offset + limit + 1
    calls = (
        db.query(ToolConnectorCall).filter(ToolConnectorCall.user_id == user_id)
        .options(defer(ToolConnectorCall.result_json), defer(ToolConnectorCall.args_json))  # what a call read is not listed
        .order_by(ToolConnectorCall.created_at.desc(), ToolConnectorCall.id.desc()).limit(window).all()
    )
    events = (
        db.query(ToolConnectorEvent).filter(ToolConnectorEvent.user_id == user_id)
        .order_by(ToolConnectorEvent.created_at.desc(), ToolConnectorEvent.id.desc()).limit(window).all()
    )
    names = {c.id: c.name for c in list_connections(db, user_id)}
    items: list[dict[str, Any]] = [
        {"type": "call", "id": str(c.id), "connection_id": str(c.connection_id) if c.connection_id else None,
         "connection_name": names.get(c.connection_id) or c.connection_name, "tool": c.tool, "kind": c.kind,
         "decision": c.decision, "status": c.status, "duration_ms": c.duration_ms, "error_code": c.error_code,
         "detail": None, "created_at": c.created_at}
        for c in calls
    ] + [
        {"type": "event", "id": str(e.id), "connection_id": str(e.connection_id) if e.connection_id else None,
         "connection_name": names.get(e.connection_id) or e.connection_name, "tool": None, "kind": e.kind, "decision": None,
         "status": None, "duration_ms": None, "error_code": None, "detail": e.detail, "created_at": e.created_at}
        for e in events
    ]
    items.sort(key=lambda i: (i["created_at"], i["id"]), reverse=True)
    page = items[offset:offset + limit]
    return {"items": page, "next_offset": offset + limit if len(items) > offset + limit else None}
