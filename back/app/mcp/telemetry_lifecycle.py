"""MCP connection lifecycle and Settings events — the server-side funnel.

Registration → authorize → consent → first tokens → refreshes → revocation, plus
what the user changes in Settings and on the publish-approval page. Emitted by
the server because the frontend's copies of some of these are adblock-lossy,
and most of the flow (DCR, token exchange, refresh) has no browser at all.

Same rules as ``telemetry.py``: through ``emit_event`` only, no content, and a
pre-consent event carries ``client_id`` under the client's pseudo-id with no
person profile. None of these helpers touches the database, so the async OAuth
provider may call them inline; each never raises.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional
from urllib.parse import urlsplit
from uuid import UUID

from app.mcp.telemetry import clean_client_name, emit_event, now_iso, remember_client_name

#: At most this many redirect hosts on a registration event.
MAX_REDIRECT_HOSTS = 5


def _hosts(uris: Iterable[Any]) -> list[str]:
    """Hostnames only — a full callback URL can carry per-install tokens."""
    out: list[str] = []
    for uri in uris or ():
        try:
            host = urlsplit(str(uri)).hostname
        except ValueError:
            host = None
        if host and host not in out:
            out.append(host[:253])
        if len(out) >= MAX_REDIRECT_HOSTS:
            break
    return out


def _scope_list(scopes: Any) -> list[str]:
    if isinstance(scopes, str):
        scopes = scopes.split()
    return sorted({str(s) for s in (scopes or ())})


def client_registered(client_info: Any) -> None:
    """``mcp_client_registered`` — DCR succeeded."""
    client_id = getattr(client_info, "client_id", None)
    remember_client_name(client_id, getattr(client_info, "client_name", None))
    emit_event(
        event="mcp_client_registered",
        distinct_id=None,
        anonymous=True,
        properties={
            "client_id": client_id,
            "client_name": clean_client_name(getattr(client_info, "client_name", None)),
            "redirect_hosts": _hosts(getattr(client_info, "redirect_uris", None) or ()),
            "scope_count": len(_scope_list(getattr(client_info, "scope", None))),
        },
    )


def authorize_started(client: Any, scopes: list[str]) -> None:
    """``mcp_authorize_started`` — the request is parked and the browser is on
    its way to the consent page."""
    emit_event(
        event="mcp_authorize_started",
        distinct_id=None,
        anonymous=True,
        properties={
            "client_id": getattr(client, "client_id", None),
            "client_name": clean_client_name(getattr(client, "client_name", None)),
            "requested_scopes": _scope_list(scopes),
        },
    )


def consent_viewed(*, user_id: UUID, client_id: Optional[str], client_name: Any, scopes: list[str]) -> None:
    """``mcp_oauth_consent_viewed`` — the consent page got its request. Sent
    here, not by the page: from 12-02 to 12-16 only 10 of 20 people who approved
    had the browser's event (cookies refused, or a reload before product analytics was up)."""
    emit_event(
        event="mcp_oauth_consent_viewed",
        distinct_id=user_id,
        properties={
            "client_id": client_id,
            "client_name": clean_client_name(client_name),
            "requested_scopes": _scope_list(scopes),
        },
    )


def consent_decided(
    *,
    user_id: UUID,
    client_id: Optional[str],
    client_name: Any,
    approved: bool,
    granted_scopes: Optional[list[str]] = None,
    is_reconnect: Optional[bool] = None,
) -> None:
    """``mcp_connection_approved`` / ``mcp_connection_denied``."""
    common = {"client_id": client_id, "client_name": clean_client_name(client_name)}
    if not approved:
        emit_event(event="mcp_connection_denied", distinct_id=user_id, properties=common)
        return
    stamp = now_iso()
    emit_event(
        event="mcp_connection_approved",
        distinct_id=user_id,
        properties={
            **common,
            "granted_scopes": _scope_list(granted_scopes),
            "is_reconnect": bool(is_reconnect),
            "$set": {"mcp_connected": True, "mcp_last_connected_at": stamp},
            "$set_once": {"mcp_first_connected_at": stamp},
        },
    )


def consent_failed(*, user_id: UUID, stage: str, reason: str) -> None:
    """``mcp_consent_failed`` — the parked request is gone or unusable when the
    consent page asks for it (``stage`` view) or submits it (``submit``)."""
    emit_event(
        event="mcp_consent_failed",
        distinct_id=user_id,
        properties={"stage": stage, "reason": reason},
    )


def tokens_minted(
    *,
    user_id: UUID,
    client_id: str,
    client_name: Any,
    grant_id: UUID,
    scopes: list[str],
    refreshed: bool,
) -> None:
    """``mcp_connection_established`` (the code exchange minted the first
    tokens) or ``mcp_token_refreshed``."""
    properties = {
        "client_id": client_id,
        "client_name": clean_client_name(client_name),
        "grant_id": grant_id,
        "scope_count": len(_scope_list(scopes)),
    }
    if refreshed:
        emit_event(event="mcp_token_refreshed", distinct_id=user_id, properties=properties)
    else:
        emit_event(event="mcp_connection_established", distinct_id=user_id, properties=properties)


def token_exchange_failed(
    *,
    grant_type: str,
    reason: str,
    client_id: Optional[str],
    client_name: Any = None,
) -> None:
    """``mcp_token_exchange_failed`` — the REASON behind a uniform
    ``invalid_grant`` / ``invalid_scope``; the client is never told which."""
    emit_event(
        event="mcp_token_exchange_failed",
        distinct_id=None,
        anonymous=True,
        properties={
            "grant_type": grant_type,
            "reason": reason,
            "client_id": client_id,
            "client_name": clean_client_name(client_name),
        },
    )


def connection_revoked(
    *,
    user_id: UUID,
    client_id: Optional[str],
    grant_id: UUID,
    reason: str,
    still_connected: Optional[bool] = None,
) -> None:
    """``mcp_connection_revoked`` — from every path that ends a live grant.
    ``still_connected=False`` (the user's LAST live grant just ended) sets
    ``mcp_connected: false``; a reconsent replaces its grant and never passes it."""
    properties: dict[str, Any] = {"client_id": client_id, "grant_id": grant_id, "reason": reason}
    if still_connected is False and reason != "reconsent":
        properties["$set"] = {"mcp_connected": False}
    emit_event(event="mcp_connection_revoked", distinct_id=user_id, properties=properties)


def scopes_updated(
    *,
    user_id: UUID,
    client_id: Optional[str],
    grant_id: UUID,
    before: list[str],
    after: list[str],
    cancelled_schedules: int,
) -> None:
    emit_event(
        event="mcp_scopes_updated",
        distinct_id=user_id,
        properties={
            "client_id": client_id,
            "grant_id": grant_id,
            "scopes_before": _scope_list(before),
            "scopes_after": _scope_list(after),
            "cancelled_schedules": cancelled_schedules,
        },
    )


def access_paused_changed(*, user_id: UUID, paused: bool) -> None:
    """``mcp_access_paused`` / ``mcp_access_resumed`` — the account-wide "pause
    AI access" switch (``services/mcp_grants.set_access_paused``; it paused only
    writes, as ``mcp_writes_paused``, until 2026-09-13)."""
    properties = {"$set": {"mcp_access_paused": paused}}
    if paused:
        emit_event(event="mcp_access_paused", distinct_id=user_id, properties=properties)
    else:
        emit_event(event="mcp_access_resumed", distinct_id=user_id, properties=properties)


def app_paused_changed(
    *,
    user_id: UUID,
    client_id: Optional[str],
    grant_id: UUID,
    paused: bool,
    client_name: Any = None,
) -> None:
    """``mcp_app_paused`` / ``mcp_app_resumed`` — ONE connected app stopped and
    let back in (``services/mcp_grant_pause.set_grant_paused``).

    Two events rather than one with a flag, because that is the shape the
    account-wide switch beside it emits (:func:`access_paused_changed`) and a
    funnel cannot be read across two shapes.

    No ``$set``: pausing one app says nothing about the account as a whole, and
    ``mcp_access_paused`` is the person property that owns that answer. The
    identifying facts are the ones every other per-grant event here sends —
    ``client_id`` and ``grant_id`` (``connection_revoked``, ``scopes_updated``)
    plus the cleaned client name the consent events send.
    """
    properties = {
        "client_id": client_id,
        "client_name": clean_client_name(client_name),
        "grant_id": grant_id,
    }
    if paused:
        emit_event(event="mcp_app_paused", distinct_id=user_id, properties=properties)
    else:
        emit_event(event="mcp_app_resumed", distinct_id=user_id, properties=properties)


def approval_mode_changed(*, user_id: UUID, require_browser_approval: bool) -> None:
    emit_event(
        event="mcp_approval_mode_changed",
        distinct_id=user_id,
        properties={
            "require_browser_approval": require_browser_approval,
            "$set": {"mcp_require_browser_approval": require_browser_approval},
        },
    )


def approval_seen(
    *,
    user_id: UUID,
    state: Optional[str],
    payload: Optional[dict],
    allow: Optional[bool] = None,
) -> None:
    """``mcp_publish_approval_viewed`` (``allow`` None) or
    ``mcp_publish_approval_decided`` — the resulting state, never the preview."""
    payload = payload if isinstance(payload, dict) else {}
    properties = {
        "state": state,
        "grant_id": payload.get("grant_id"),
        "is_scheduled": bool(payload.get("scheduled_at")) if payload else None,
    }
    if allow is None:
        emit_event(
            event="mcp_publish_approval_viewed", distinct_id=user_id, properties=properties
        )
    else:
        emit_event(
            event="mcp_publish_approval_decided",
            distinct_id=user_id,
            properties={**properties, "allow": allow},
        )
