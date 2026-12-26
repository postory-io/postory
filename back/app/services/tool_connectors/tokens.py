"""A connection's credential, fresh: refresh under a row lock (``back`` role only).

Every caller that is about to talk to a user's server — the broker, the web
"refresh tools" — gets its bearer from :func:`fresh_auth`:

* an API key or a server needing no auth: the stored value, as is;
* an OAuth access token still valid for more than :data:`REFRESH_MARGIN_S`: as is
  (no lock, the fast path);
* else a refresh, under ``SELECT … FOR UPDATE`` on the connection row. Notion's
  refresh token is single-use and a reuse revokes the whole grant, so parallel
  callers must refresh exactly once: the winner holds the lock across the token
  request and commits the rotated refresh token in the same transaction that
  read the answer, before the lock is released; every waiter then re-reads the
  row and takes the new token. Lock, call and commit share one worker thread
  (``loop_safe_locks``: a lock held across an on-loop await freezes a worker).

``invalid_grant`` (or ``invalid_client``) at the token endpoint means the grant
is gone: status ``reconnect``, a ``refresh_failed`` event, and
``RECONNECT_NEEDED`` to the caller; ``invalid_client`` also drops the cached
registration (``oauth.forget_client``), so Reconnect registers anew. A 401 from the server on a call asks for one
forced refresh (``stale_bearer``: the token it refused); a second 401 is
:func:`mark_reconnect`. Each server gets only its own token, refreshed with its
own ``resource=`` (RFC 8707). No token is ever logged, raised or recorded.

The agent-worker has no TOKEN_ENCRYPTION_KEY and never imports this
module (``tests/unit/tool_connectors/test_broker_imports.py``).
"""

from __future__ import annotations

import base64
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from sqlalchemy import text
from sqlalchemy.orm import Session

from app import database
from app.models.tool_connector import ToolConnection
from app.services.loop_safe_locks import run_coroutine_blocking, run_off_loop
from app.services.tool_connectors import credentials, logs, oauth, outbound
from app.services.tool_connectors import errors as E
from app.services.tool_connectors.errors import ToolConnectorError
from app.services.tool_connectors.mcp_client import ServerAuth

logger = logging.getLogger(__name__)

#: Refresh when the access token has less than this left.
REFRESH_MARGIN_S = 60
#: How long a caller waits for another caller's refresh before giving up.
LOCK_TIMEOUT_S = 40
TOKEN_DEADLINE_S = 20.0
#: The token endpoint's ``error`` codes that mean the grant (or our client) is gone.
DEAD_GRANT_ERRORS = frozenset({"invalid_grant", "invalid_client", "unauthorized_client"})

RECONNECT = "reconnect"

SessionFactory = Callable[[], Session]


def _factory(session_factory: SessionFactory | None) -> SessionFactory:
    # Read at call time: tests swap ``database.SessionLocal`` behind a proxy.
    return session_factory or database.SessionLocal


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _expiring(expires_at: datetime | None, now: datetime) -> bool:
    return expires_at is not None and expires_at <= now + timedelta(seconds=REFRESH_MARGIN_S)


@dataclass(frozen=True)
class _Grant:
    """What a refresh sends, read under the lock (plain values: no ORM row crosses the call)."""

    token_endpoint: str
    client_id: str
    client_secret: str | None
    auth_method: str
    refresh_token: str
    resource: str | None

    def __repr__(self) -> str:  # never print a token
        return f"_Grant(endpoint={outbound.host_of(self.token_endpoint)})"


@dataclass(frozen=True)
class _Answer:
    access_token: str | None = None
    refresh_token: str | None = None
    expires_at: datetime | None = None
    dead: bool = False
    #: The server no longer knows our client: its cached registration is of no use to anyone.
    client_gone: bool = False

    def __repr__(self) -> str:  # never print a token
        return f"_Answer(dead={self.dead}, rotated={bool(self.refresh_token)})"


async def _token_request(grant: _Grant) -> _Answer | None:
    """One refresh at the token endpoint, through the pinned layer. ``None``: a
    transient failure (unreachable, 5xx, unreadable) — the grant may still be good."""
    form = {"grant_type": "refresh_token", "refresh_token": grant.refresh_token, "client_id": grant.client_id}
    if grant.resource:
        form["resource"] = grant.resource
    headers = {"Accept": "application/json"}
    if grant.client_secret and grant.auth_method == "client_secret_basic":
        pair = f"{grant.client_id}:{grant.client_secret}".encode()
        headers["Authorization"] = "Basic " + base64.b64encode(pair).decode("ascii")
    elif grant.client_secret and grant.auth_method == "client_secret_post":
        form["client_secret"] = grant.client_secret
    host = outbound.host_of(grant.token_endpoint)
    try:
        response = await outbound.request(
            "POST", grant.token_endpoint, form=form, headers=headers, deadline_s=TOKEN_DEADLINE_S,
        )
    except outbound.OutboundRefused as exc:
        logger.info("Tool connector refresh at %s failed: %s", host, exc.reason)
        return None
    try:
        answer = response.json()
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        answer = {}
    error = answer.get("error") if isinstance(answer.get("error"), str) else None
    if response.status in (400, 401) and error in DEAD_GRANT_ERRORS:
        logger.info("Tool connector refresh at %s refused: %s", host, error)
        return _Answer(dead=True, client_gone=error == "invalid_client")
    token = answer.get("access_token")
    token_type = str(answer.get("token_type") or "bearer").lower()
    if response.status != 200 or not isinstance(token, str) or not token or token_type != "bearer":
        logger.info("Tool connector refresh at %s answered %s %s", host, response.status, oauth.logged_error(error))
        return None
    expires_in = answer.get("expires_in")
    expires_at = (
        _now() + timedelta(seconds=int(expires_in))
        if isinstance(expires_in, (int, float)) and not isinstance(expires_in, bool) and expires_in > 0 else None
    )
    rotated = answer.get("refresh_token")
    return _Answer(token, rotated if isinstance(rotated, str) and rotated else None, expires_at)


def _mark_reconnect(db: Session, row: ToolConnection, detail: str) -> None:
    row.status = RECONNECT
    row.last_error_code = E.RECONNECT_NEEDED
    logs.record(db, row.user_id, logs.REFRESH_FAILED, connection_id=row.id, detail=detail)


def _reconnect_error() -> ToolConnectorError:
    return ToolConnectorError(E.RECONNECT_NEEDED, "This connector needs to be reconnected.")


#: "No identity to hold the caller to" (``None`` is one: a connection made before A2).
_ANY = object()


def _refresh_under_lock(connection_id: uuid.UUID, stale_bearer: str | None,
                        factory: SessionFactory, expect_identity: Any = _ANY) -> ServerAuth:
    """The slow path, in a worker thread: lock, re-read, refresh once, commit. The
    grant is checked again under the lock: a reconnect since the caller's read
    refuses (``IDENTITY_CHANGED``) before any credential is returned or refreshed."""
    db = factory()
    try:
        db.execute(text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT_S}s'"))
        row = db.query(ToolConnection).filter(ToolConnection.id == connection_id).with_for_update().one_or_none()
        if row is None:
            raise ToolConnectorError(E.NOT_FOUND, "Connector not found.")
        if expect_identity is not _ANY and row.identity != expect_identity:
            db.commit()
            raise ToolConnectorError(E.IDENTITY_CHANGED, "This connector was reconnected meanwhile.")
        if row.status == RECONNECT:
            db.commit()
            raise _reconnect_error()
        now = _now()
        current = row.access_token
        # Someone else refreshed while we waited: their token is ours.
        if stale_bearer is None and current and not _expiring(row.expires_at, now):
            db.commit()
            return ServerAuth(bearer=current, known=credentials.known(row))
        if stale_bearer is not None and current and current != stale_bearer:
            db.commit()
            return ServerAuth(bearer=current, known=credentials.known(row, stale_bearer))
        meta = dict(row.oauth_meta or {})
        if not row.refresh_token or not row.client_id or not meta.get("token_endpoint"):
            if stale_bearer is None and current:
                db.commit()  # nothing to refresh with: let the server judge the token
                return ServerAuth(bearer=current, known=credentials.known(row))
            _mark_reconnect(db, row, "no refresh token")
            db.commit()
            raise _reconnect_error()
        grant = _Grant(
            token_endpoint=meta["token_endpoint"], client_id=row.client_id, client_secret=row.client_secret,
            auth_method=str(meta.get("token_endpoint_auth_method") or "none"), refresh_token=row.refresh_token,
            resource=meta.get("resource"),
        )
        still_valid = bool(current) and stale_bearer is None and (row.expires_at is None or row.expires_at > now)
        answer = run_coroutine_blocking(_token_request, grant)
        if answer is None:
            db.rollback()
            if still_valid:
                # a blip; the old token has seconds left
                return ServerAuth(bearer=current, known=credentials.known(row))
            raise ToolConnectorError(E.REFRESH_UNAVAILABLE, "The connector's sign-in server is not answering.")
        if answer.dead:
            if answer.client_gone:
                oauth.forget_client(db, meta.get("issuer"), grant.client_id)
            _mark_reconnect(db, row, f"refresh refused at {outbound.host_of(grant.token_endpoint) or '?'}")
            db.commit()
            raise _reconnect_error()
        # The rotated refresh token is stored in the transaction that read it, before the lock goes.
        before = (row.access_token, row.refresh_token)
        row.access_token = answer.access_token
        if answer.refresh_token:
            row.refresh_token = answer.refresh_token
        row.expires_at = answer.expires_at
        row.last_error_code = None
        db.commit()
        logger.info("Tool connector token refreshed: connection=%s rotated=%s",
                    connection_id, bool(answer.refresh_token))
        return ServerAuth(bearer=answer.access_token, known=credentials.known(row, *before))
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def _read(connection_id: uuid.UUID, factory: SessionFactory) -> tuple[str, str, ServerAuth, bool, str | None]:
    """(auth_kind, status, the stored auth, whether an OAuth token needs a refresh, identity)."""
    db = factory()
    try:
        row = db.get(ToolConnection, connection_id)
        if row is None:
            raise ToolConnectorError(E.NOT_FOUND, "Connector not found.")
        auth = credentials.server_auth(row)
        needs = row.auth_kind == "oauth" and (not row.access_token or _expiring(row.expires_at, _now()))
        out = (row.auth_kind, row.status, auth, needs, row.identity)
        db.rollback()
        return out
    finally:
        db.close()



async def fresh_auth(connection_id: uuid.UUID, *, stale_bearer: str | None = None, expect_identity: Any = _ANY,
                     session_factory: SessionFactory | None = None) -> ServerAuth:
    """The bearer to send to the connection's server now.

    ``stale_bearer``: the token the server just refused with 401 — forces one
    refresh unless another caller already replaced it. ``expect_identity``: the
    grant the caller checked (``tool_connections.identity``); a reconnect since
    refuses (``IDENTITY_CHANGED``), so a call checked under one grant never goes
    out under another. Raises ``ToolConnectorError`` (``RECONNECT_NEEDED``,
    ``REFRESH_UNAVAILABLE``, ``IDENTITY_CHANGED``, ``NOT_FOUND``,
    ``ENCRYPTION_UNAVAILABLE``).
    """
    credentials.require_key()
    factory = _factory(session_factory)
    auth_kind, status, auth, needs, identity = await run_off_loop(_read, connection_id, factory)
    if expect_identity is not _ANY and identity != expect_identity:
        raise ToolConnectorError(E.IDENTITY_CHANGED, "This connector was reconnected meanwhile.")
    if status == RECONNECT:
        raise _reconnect_error()
    if auth_kind != "oauth":
        if stale_bearer is not None:
            await mark_reconnect(connection_id, "server refused the key", session_factory=factory)
            raise _reconnect_error()
        return auth
    if not needs and stale_bearer is None:
        return auth
    return await run_off_loop(_refresh_under_lock, connection_id, stale_bearer, factory, expect_identity)


def _mark(connection_id: uuid.UUID, detail: str, factory: SessionFactory) -> None:
    db = factory()
    try:
        row = db.query(ToolConnection).filter(ToolConnection.id == connection_id).with_for_update().one_or_none()
        if row is not None and row.status != RECONNECT:
            _mark_reconnect(db, row, detail)
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


async def mark_reconnect(connection_id: uuid.UUID, detail: str, *,
                         session_factory: SessionFactory | None = None) -> None:
    """The server refused even a fresh credential: status ``reconnect`` + ``refresh_failed``."""
    await run_off_loop(_mark, connection_id, detail[:200], _factory(session_factory))
