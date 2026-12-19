"""The grant store: what one MCP client may do on one user's behalf.

Split out of ``oauth_store`` on the object boundary, not to hit a line count:
the rest of that module is OAuth FLOW plumbing (parked authorize transactions,
single-use codes, DCR client rows, refresh-token rotation), while a grant is
the standing authorization itself — created once at consent, re-read on every
single MCP call, edited from Settings, and the thing a revoke actually kills.

Everything here is synchronous and opens its own short-lived ``SessionLocal``
— the async provider runs these through ``anyio.to_thread.run_sync`` (repo
convention).

The invariant: **one LIVE grant per (user_id, client_id)**, held by the partial
unique index ``uq_mcp_grants_live``. Revoked rows stay as history.
"""

from __future__ import annotations

import logging
import uuid
from typing import Optional
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.mcp.grant_lifecycle import revoke_row, record_revoked
from app.models.mcp_oauth import McpOAuthGrant

logger = logging.getLogger(__name__)

#: Why a grant stopped being live. ``reconsent`` is the grant a newer consent
#: for the same client replaced; ``refresh_reuse`` is a replayed refresh token.
GRANT_REVOKE_REASONS = ("user", "reconsent", "client_revoke", "refresh_reuse")


def _grant_lock_key(user_id: UUID, client_id: str) -> str:
    return f"mcp-grant:{user_id}:{client_id}"


def create_grant(
    user_id: UUID, client_id: str, scopes: list[str], token_version: int
) -> UUID:
    """Create the live grant for ``(user_id, client_id)``, replacing any earlier
    one, and return its id. ``create_grant_replacing`` also says whether one
    was replaced."""
    return create_grant_replacing(user_id, client_id, scopes, token_version)[0]


def create_grant_replacing(
    user_id: UUID, client_id: str, scopes: list[str], token_version: int
) -> tuple[UUID, bool]:
    """Compatibility API: return the replacement flag without queue counts."""
    grant_id, replaced, _ = create_grant_replacing_with_counts(
        user_id, client_id, scopes, token_version,
    )
    return grant_id, replaced


def create_grant_replacing_with_counts(
    user_id: UUID, client_id: str, scopes: list[str], token_version: int
) -> tuple[UUID, bool, int]:
    """Return new grant id, replacement flag, and cancelled delivery count.

    Two consents for the same client racing each other must not both end up
    live — ``uq_mcp_grants_live`` would reject the second insert and 500 the
    consent page. A transaction-scoped advisory lock on the pair serializes
    them, so the second consent revokes the first grant and inserts its own;
    the unique index is the backstop, and a loser on it retries once (two
    different Postgres backends, one having committed between our lock release
    and our insert).
    """
    for attempt in (1, 2):
        try:
            grant_id, replaced = _create_grant_once(user_id, client_id, scopes, token_version)
        except IntegrityError:
            if attempt == 2:
                raise
            logger.warning(
                "MCP grant insert lost the unique index; retrying once",
                extra={"failure_kind": "mcp_grant_race"},
            )
            continue
        return grant_id, bool(replaced), sum(row["cancelled_schedules"] for row in replaced)
    raise RuntimeError("unreachable")  # pragma: no cover


def _create_grant_once(
    user_id: UUID, client_id: str, scopes: list[str], token_version: int
) -> tuple[UUID, list[dict]]:
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
            {"key": _grant_lock_key(user_id, client_id)},
        )
        old_grants = db.query(McpOAuthGrant).filter(
            McpOAuthGrant.user_id == user_id,
            McpOAuthGrant.client_id == client_id,
            McpOAuthGrant.revoked_at.is_(None),
        ).with_for_update().all()
        replaced = [revoke_row(db, old, "reconsent") for old in old_grants]
        grant = McpOAuthGrant(
            id=uuid.uuid4(),
            user_id=user_id,
            client_id=client_id,
            scopes=list(scopes),
            token_version=token_version,
        )
        db.add(grant)
        db.commit()
        for transition in replaced:
            record_revoked(db, transition)
        return grant.id, replaced
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def revoke_grant(grant_id: UUID, reason: str) -> Optional[dict]:
    """Revoke a live grant. Returns its ``{user_id, client_id}`` when this call
    is the one that revoked it, ``None`` when it was already dead.

    Conditional on ``revoked_at IS NULL`` so the reason of record is the FIRST
    one — a user's own "disconnect" is not overwritten by a later replay
    detection, and a double /revoke is a no-op instead of a rewrite.
    """
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        grant = db.query(McpOAuthGrant).filter(
            McpOAuthGrant.id == grant_id,
        ).with_for_update().first()
        transition = revoke_row(db, grant, reason) if grant is not None else None
        db.commit()
        record_revoked(db, transition)
        return transition
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def still_connected(db, user_id: UUID) -> Optional[bool]:
    """Whether ``user_id`` has any live AI-app grant left — for the
    ``mcp_connected`` person property after a revoke. A ``pst_`` key
    is a grant too but no connected AI app (``kind = 'oauth'`` only, as
    the MCP metrics read it). One indexed EXISTS, and none at all when
    analytics is off (None). Synchronous: callers are on a worker thread, except
    the Settings disconnect, whose service already runs on the request."""
    from app.mcp.telemetry import enabled

    if not enabled():
        return None
    return bool(
        db.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM mcp_oauth_grants "
                " WHERE user_id = :uid AND kind = 'oauth' AND revoked_at IS NULL)"
            ),
            {"uid": str(user_id)},
        ).scalar()
    )
