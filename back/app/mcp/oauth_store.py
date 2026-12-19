"""Storage for the MCP OAuth flow: Redis transactions/codes, Postgres rows.

Everything here is synchronous and opens its own short-lived ``SessionLocal``
— the async provider runs these through ``anyio.to_thread.run_sync`` (repo
convention). Redis conventions copied from ``services/browser_handoff.py``:
opaque ``secrets`` values, ``SET nx ex``, atomic ``GETDEL`` single-use.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

from sqlalchemy import select, text

from app.models.mcp_oauth import McpOAuthClient, McpOAuthGrant, McpOAuthRefreshToken

# The parked authorize request outlives a newcomer's whole way to consent:
# sign-up, maybe an email to confirm, a plan's checkout, the channel connects. A short life guards nothing — anyone
# holding the authorize URL mints a fresh one.
TXN_TTL_SECONDS = 3600
CODE_TTL_SECONDS = 300
ACCESS_TOKEN_TTL = timedelta(hours=24)
REFRESH_TOKEN_TTL = timedelta(days=90)
# Registration metadata caps: the endpoint is unauthenticated, so nothing
# oversized may reach the clients table.
MAX_CLIENT_NAME_LEN = 200
MAX_REDIRECT_URIS = 10
MAX_CLIENT_DATA_BYTES = 16 * 1024
# DCR clients whose install was abandoned: no live grant and half a year old.
STALE_CLIENT_AGE = timedelta(days=180)
# A DCR client that never produced a grant is an abandoned (or probing) install
# and has no reason to sit in the table for six months. 24h is long enough to
# cover a user who registers, gets distracted, and finishes the flow the next
# morning.
UNCONSENTED_CLIENT_AGE = timedelta(hours=24)
# How long a dead refresh row is kept before the nightly sweep drops it. It is
# only forensics after the fact — a replay is detected while the row is there,
# and 30 days is well past any support question about one.
DEAD_REFRESH_RETENTION = timedelta(days=30)

_TXN_PREFIX = "mcp:oauth:txn:"
_CODE_PREFIX = "mcp:oauth:code:"


def _redis():
    from app.services.task_redis import get_redis

    return get_redis()


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


# --------------------------------------------------------------------------- #
# Authorize transactions (created by /authorize, consumed by consent)
# --------------------------------------------------------------------------- #
def create_txn(payload: dict) -> str:
    txn_id = secrets.token_urlsafe(32)
    stored = _redis().set(
        f"{_TXN_PREFIX}{txn_id}", json.dumps(payload), ex=TXN_TTL_SECONDS, nx=True
    )
    if not stored:
        raise RuntimeError("MCP OAuth transaction was not stored")
    return txn_id


def peek_txn(txn_id: str) -> Optional[dict]:
    raw = _redis().get(f"{_TXN_PREFIX}{txn_id}") if txn_id else None
    if not raw:
        return None
    return json.loads(raw if isinstance(raw, str) else raw.decode())


def consume_txn(txn_id: str) -> Optional[dict]:
    raw = _redis().getdel(f"{_TXN_PREFIX}{txn_id}") if txn_id else None
    if not raw:
        return None
    return json.loads(raw if isinstance(raw, str) else raw.decode())


# --------------------------------------------------------------------------- #
# Authorization codes (minted by consent, single-use at /token)
# --------------------------------------------------------------------------- #
def store_code(code: str, payload: dict) -> None:
    stored = _redis().set(
        f"{_CODE_PREFIX}{_sha256(code)}",
        json.dumps(payload),
        ex=CODE_TTL_SECONDS,
        nx=True,
    )
    if not stored:
        raise RuntimeError("MCP OAuth authorization code was not stored")


def consume_code(code: str) -> Optional[dict]:
    """Single use: any load burns the code (spec-correct — a failed PKCE
    check afterwards must not leave the code replayable)."""
    raw = _redis().getdel(f"{_CODE_PREFIX}{_sha256(code)}") if code else None
    if not raw:
        return None
    return json.loads(raw if isinstance(raw, str) else raw.decode())


# --------------------------------------------------------------------------- #
# DCR clients (Postgres)
# --------------------------------------------------------------------------- #
def get_client_data(client_id: str) -> Optional[dict]:
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        row = db.get(McpOAuthClient, client_id)
        return row.client_data if row is not None else None
    finally:
        db.close()


def save_client(client_id: str, client_data: dict) -> None:
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        db.add(McpOAuthClient(client_id=client_id, client_data=client_data))
        _cleanup_stale_clients(db)
        db.commit()
    finally:
        db.close()


def _cleanup_stale_clients(db) -> int:
    """Drop DCR junk. Two rules, and they answer different problems.

    1. Older than ``STALE_CLIENT_AGE`` with no live refresh token — a
       connection that once worked and is long gone.
    2. Older than ``UNCONSENTED_CLIENT_AGE`` that NEVER produced a grant — an
       install nobody finished, or a scanner registering clients at an
       unauthenticated endpoint. This is the rule that keeps the table from
       being a free write surface; the throttle middleware caps the rate, this
       cleans up what got through.

    Called opportunistically on each registration AND nightly from
    ``tasks.retention.purge_mcp_junk``. Returns the row count.
    """
    now = datetime.now(timezone.utc)
    live_clients = select(McpOAuthRefreshToken.client_id).where(
        McpOAuthRefreshToken.revoked_at.is_(None),
        McpOAuthRefreshToken.expires_at > now,
    )
    ever_granted = select(McpOAuthGrant.client_id)
    removed = (
        db.query(McpOAuthClient)
        .filter(
            McpOAuthClient.created_at < now - STALE_CLIENT_AGE,
            McpOAuthClient.client_id.not_in(live_clients),
        )
        .delete(synchronize_session=False)
    )
    removed += (
        db.query(McpOAuthClient)
        .filter(
            McpOAuthClient.created_at < now - UNCONSENTED_CLIENT_AGE,
            McpOAuthClient.client_id.not_in(ever_granted),
        )
        .delete(synchronize_session=False)
    )
    return removed


# --------------------------------------------------------------------------- #
# Refresh tokens (Postgres, hashed, rotated)
# --------------------------------------------------------------------------- #
def create_refresh_token(
    user_id: UUID,
    client_id: str,
    grant_id: UUID,
    scopes: list[str],
    token_version: int,
) -> tuple[str, datetime]:
    """Mint an opaque refresh token; only its hash is stored."""
    from app.database import SessionLocal

    token = secrets.token_urlsafe(48)
    expires_at = datetime.now(timezone.utc) + REFRESH_TOKEN_TTL
    db = SessionLocal()
    try:
        db.add(
            McpOAuthRefreshToken(
                token_hash=_sha256(token),
                user_id=user_id,
                client_id=client_id,
                grant_id=grant_id,
                scopes=scopes,
                token_version=token_version,
                expires_at=expires_at,
                created_at=datetime.now(timezone.utc),
            )
        )
        db.commit()
    finally:
        db.close()
    return token, expires_at


def get_refresh_token_row(token: str) -> Optional[dict]:
    """A live refresh row, joined to its LIVE grant, or None.

    The stored scope is a permanent ceiling for this refresh rotation chain,
    intersected with the live grant so reductions take immediate effect.

    A revoked grant makes every token in its rotation chain unusable here even
    though the refresh row itself is untouched.
    """
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        row = (
            db.query(McpOAuthRefreshToken, McpOAuthGrant)
            .select_from(McpOAuthRefreshToken)
            .join(McpOAuthGrant, McpOAuthGrant.id == McpOAuthRefreshToken.grant_id)
            .filter(McpOAuthRefreshToken.token_hash == _sha256(token))
            .first()
        )
        if row is None:
            return None
        refresh, grant = row
        if refresh.revoked_at is not None or grant.revoked_at is not None:
            return None
        expires_at = refresh.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= datetime.now(timezone.utc):
            return None
        return {
            "user_id": refresh.user_id,
            "client_id": refresh.client_id,
            "grant_id": refresh.grant_id,
            "scopes": sorted(set(refresh.scopes or []) & set(grant.scopes or [])),
            "token_version": refresh.token_version,
            "expires_at": expires_at,
        }
    finally:
        db.close()


def find_replayed_refresh(token: str, client_id: str) -> Optional[dict]:
    """A presented refresh token that is already spent, from the right client,
    whose grant is still live — i.e. a REPLAY, not just an unknown hash.

    An unknown hash is nothing (a typo, an old install, a scanner) and gets a
    plain ``invalid_grant``. A spent hash means either the client kept a copy
    it should have discarded or somebody else has one, and we cannot tell which
    — so the grant dies and the user reconnects.
    """
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        row = (
            db.query(McpOAuthRefreshToken, McpOAuthGrant)
            .select_from(McpOAuthRefreshToken)
            .join(McpOAuthGrant, McpOAuthGrant.id == McpOAuthRefreshToken.grant_id)
            .filter(McpOAuthRefreshToken.token_hash == _sha256(token))
            .first()
        )
        if row is None:
            return None
        refresh, grant = row
        if refresh.revoked_at is None:
            return None
        if refresh.client_id != client_id or grant.revoked_at is not None:
            return None
        return {
            "grant_id": grant.id,
            "user_id": refresh.user_id,
            "client_id": refresh.client_id,
        }
    finally:
        db.close()


def consume_refresh_token(
    old_token: str, scopes: list[str], token_version: int
) -> Optional[dict]:
    """Spend one refresh token and mint its replacement, atomically.

    The conditional ``UPDATE … WHERE revoked_at IS NULL RETURNING`` is the
    whole point: reading the row in one session and revoking it in another (the
    old shape) let two concurrent uses of the same token both mint a
    descendant, which is exactly the state a stolen token wants. Now the
    database picks one winner and the loser gets ``None``, which the provider
    treats as a replay.

    Returns ``{token, expires_at, grant_id, user_id, client_id}`` or ``None``.
    """
    from app.database import SessionLocal

    new_token = secrets.token_urlsafe(48)
    expires_at = datetime.now(timezone.utc) + REFRESH_TOKEN_TTL
    db = SessionLocal()
    try:
        row = db.execute(
            text(
                "UPDATE mcp_oauth_refresh_tokens "
                "   SET revoked_at = now() "
                " WHERE token_hash = :hash AND revoked_at IS NULL "
                " RETURNING grant_id, user_id, client_id"
            ),
            {"hash": _sha256(old_token)},
        ).first()
        if row is None:
            db.rollback()
            return None
        grant_id, user_id, client_id = row
        db.add(
            McpOAuthRefreshToken(
                token_hash=_sha256(new_token),
                user_id=user_id,
                client_id=client_id,
                grant_id=grant_id,
                scopes=list(scopes),
                token_version=token_version,
                expires_at=expires_at,
                created_at=datetime.now(timezone.utc),
            )
        )
        db.commit()
        return {
            "token": new_token,
            "expires_at": expires_at,
            "grant_id": grant_id,
            "user_id": user_id,
            "client_id": client_id,
        }
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def purge_dead_refresh_tokens() -> int:
    """Drop refresh rows that are revoked or expired past the retention window.

    A live row is never touched, and a REVOKED row has to stay around long
    enough for replay detection to see it — a token replayed the day after it
    was spent must still revoke its grant. 30 days is far past that.
    """
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        cutoff = datetime.now(timezone.utc) - DEAD_REFRESH_RETENTION
        removed = (
            db.query(McpOAuthRefreshToken)
            .filter(
                McpOAuthRefreshToken.revoked_at.isnot(None),
                McpOAuthRefreshToken.revoked_at < cutoff,
            )
            .delete(synchronize_session=False)
        )
        removed += (
            db.query(McpOAuthRefreshToken)
            .filter(
                McpOAuthRefreshToken.revoked_at.is_(None),
                McpOAuthRefreshToken.expires_at < cutoff,
            )
            .delete(synchronize_session=False)
        )
        db.commit()
        return removed
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def purge_stale_clients() -> int:
    """``_cleanup_stale_clients`` as a standalone nightly sweep."""
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        removed = _cleanup_stale_clients(db)
        db.commit()
        return removed
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
