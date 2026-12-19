"""``pst_`` API keys as a credential, on both transports.

The check itself is ``services/api_keys.verify`` (one query, constant-time
compare). This module turns its verdict into what each transport needs:

* ``/mcp`` — :func:`verify_api_key` returns the same ``AccessToken`` claims an
  OAuth JWT gets (``auth._verify``), so ``auth.resolve_caller`` and the guard
  treat a key exactly like a connected AI app: scope, pause and revoke honoured
  per call. ``PostoryOAuthProvider.load_access_token`` sends ``pst_`` tokens here.
* REST — :func:`caller_for_key` builds the ``McpCaller`` the ``/api/v1``
  dependency (``api/api_key_auth.require_api_key``) puts in
  ``auth.acting_as_caller``.

Every refusal is one uniform 401 to the client; the reason goes only to
Product analytics (``mcp_auth_rejected``), as for JWTs.
"""

from __future__ import annotations

from datetime import timezone
from typing import Optional

import anyio.to_thread
from fastmcp.server.auth import AccessToken

from app.mcp import telemetry
from app.mcp.auth import McpCaller


def _check(raw: str, kind: Optional[str] = None):
    """``kind``: the one grant kind this door opens to (``api_keys.KEY_KIND`` when not named): a key
    for one's own copy opens only ``/api/copy``, never ``/mcp`` or ``/api/v1``."""
    from dataclasses import replace

    from app.database import SessionLocal
    from app.services.api_keys import KEY_KIND, verify

    db = SessionLocal()
    try:
        check = verify(db, raw)
    finally:
        db.close()
    if check.reason is None and check.key_kind != (kind or KEY_KIND):
        return replace(check, reason="key_kind_wrong")
    return check


def _epoch(value) -> Optional[float]:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.timestamp()


def _reject(check) -> None:
    telemetry.auth_rejected(
        reason=check.reason, user_id=check.user_id,
        grant_id=check.grant_id, client_id=check.client_id,
    )


async def verify_api_key(token: str) -> AccessToken | None:
    """An ``AccessToken`` for a live key, else ``None`` (the SDK's 401)."""
    check = await anyio.to_thread.run_sync(_check, token)
    if check.reason is not None:
        _reject(check)
        return None
    return AccessToken(
        token=token,
        client_id=check.client_id,
        scopes=list(check.scopes),
        expires_at=None,
        claims={
            "user_id": str(check.user_id),
            "is_admin": check.is_admin,
            "is_app_reviewer": check.is_app_reviewer,
            "local_subscriptions": check.local_subscriptions,
            "grant_id": str(check.grant_id),
            "client_id": check.client_id,
            "scopes": list(check.scopes),
            "grant_last_used_ts": _epoch(check.grant_last_used_at),
            "access_paused": check.access_paused,
            "grant_paused": check.grant_paused,
            "email": check.email,
            "plan": check.plan,
            "pricing_link": False,
            "credential": "api_key",
            "key_kind": check.key_kind,
            "key_name": check.key_name,
        },
    )


def caller_for_key(raw: str, kind: Optional[str] = None) -> Optional[McpCaller]:
    """The REST principal for a live key of ``kind`` (an ordinary key when not named), else ``None``.
    Synchronous (DB)."""
    check = _check(raw, kind)
    if check.reason is not None:
        _reject(check)
        return None
    return McpCaller(
        user_id=check.user_id,
        is_admin=check.is_admin,
        is_app_reviewer=check.is_app_reviewer,
        local_subscriptions=check.local_subscriptions,
        scopes=frozenset(check.scopes),
        grant_id=check.grant_id,
        client_id=check.client_id,
        grant_last_used_ts=_epoch(check.grant_last_used_at),
        access_paused=check.access_paused,
        grant_paused=check.grant_paused,
        email=check.email,
        plan=check.plan,
        transport="rest",
        credential="api_key",
        key_kind=check.key_kind,
        key_name=check.key_name,
    )
