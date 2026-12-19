"""Settings → AI apps: one row per app, and its superseded connections.

claude.ai registers a NEW OAuth client every time its connector is re-added,
and Claude Code every time it logs in, so one app piles up live grants, most
idle for weeks, each with an unexpired 90-day refresh token. The list groups them by app family
(``mcp/client_family``) and folds the superseded ones away.

**Older** is a grant that (a) is not the most recently active one of its
group, (b) has shown no activity for ``STALE_AFTER`` and (c) is not paused
(a pause is the user keeping it on purpose). Activity is the latest of the
grant's creation, its last tool call and its last token refresh: a client
that only refreshes is still alive.

Nothing is revoked on its own. Two live grants of one family can both be
real — the same Postory user signed in to two claude.ai accounts, or a Make
scenario that runs monthly — and no registration field tells an abandoned
claude.ai client from a dormant live one. A wrong automatic revoke breaks a
working client silently; a stale grant only costs a row, which the fold
hides. So the user prunes with one click (``prune_older``), and the server
re-reads the rule under the row locks: a grant used since the page loaded is
never revoked.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Iterable, Mapping, Optional
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.mcp.client_family import OTHER, client_family
from app.models.mcp_oauth import McpOAuthClient, McpOAuthGrant, McpOAuthRefreshToken
from app.models.user import User

#: Idle this long, and superseded, a grant folds under "Older connections".
STALE_AFTER = timedelta(days=30)


def _utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def group_key(family: str, client_name: Optional[str]) -> str:
    """Known families group by family; unknown apps by their own name, so two
    unrelated unknown clients are never one row. The UI builds the same key."""
    if family != OTHER:
        return family
    return f"{OTHER}:{(client_name or '').strip()}"


def client_facts(db: Session, client_ids: Iterable[str]) -> dict[str, tuple[str, Optional[str]]]:
    """client_id → (family, client_name), one query. A swept client is absent."""
    ids = list(set(client_ids))
    if not ids:
        return {}
    rows = (
        db.query(McpOAuthClient.client_id, McpOAuthClient.client_data)
        .filter(McpOAuthClient.client_id.in_(ids))
        .all()
    )
    out = {}
    for client_id, data in rows:
        name = data.get("client_name") if isinstance(data, dict) else None
        out[client_id] = (client_family(data), str(name)[:200] if name else None)
    return out


def last_active(db: Session, grants: list[McpOAuthGrant]) -> dict[UUID, datetime]:
    """grant id → its latest sign of life: created, last tool call, last refresh."""
    if not grants:
        return {}
    minted = dict(
        db.query(McpOAuthRefreshToken.grant_id, func.max(McpOAuthRefreshToken.created_at))
        .filter(McpOAuthRefreshToken.grant_id.in_([g.id for g in grants]))
        .group_by(McpOAuthRefreshToken.grant_id)
        .all()
    )
    return {
        g.id: max(
            t for t in (_utc(g.created_at), _utc(g.last_used_at), _utc(minted.get(g.id)))
            if t is not None
        )
        for g in grants
    }


def older_ids(
    grants: list[McpOAuthGrant],
    keys: Mapping[UUID, str],
    active: Mapping[UUID, datetime],
    now: Optional[datetime] = None,
) -> set[UUID]:
    """The superseded grants: see the module docstring for the rule."""
    cutoff = (now or datetime.now(timezone.utc)) - STALE_AFTER
    groups: dict[str, list[McpOAuthGrant]] = {}
    for grant in grants:
        groups.setdefault(keys[grant.id], []).append(grant)
    older: set[UUID] = set()
    for members in groups.values():
        members.sort(key=lambda g: active[g.id], reverse=True)
        for grant in members[1:]:
            if grant.paused_at is None and active[grant.id] < cutoff:
                older.add(grant.id)
    return older


def keys_for(db: Session, grants: list[McpOAuthGrant]) -> dict[UUID, str]:
    facts = client_facts(db, [g.client_id for g in grants])
    return {
        g.id: group_key(*facts.get(g.client_id, (OTHER, None))) for g in grants
    }


def older_for(db: Session, grants: list[McpOAuthGrant]) -> set[UUID]:
    """``older_ids`` for a list of live grants, reading what it needs."""
    return older_ids(grants, keys_for(db, grants), last_active(db, grants))


def prune_older(db: Session, user: User, key: str) -> tuple[int, int]:
    """Disconnect the older connections of one group. → (revoked, cancelled).

    The live grants are locked first and the rule re-read under the locks, so a
    grant that called or refreshed after the page loaded stays connected. Each
    revoke is the same transition as a single Disconnect (``revoke_row``):
    reason ``user``, queued deliveries cancelled, one audit row each.
    """
    from app.mcp.grant_lifecycle import record_revoked, revoke_row

    grants = (
        db.query(McpOAuthGrant)
        .filter(
            McpOAuthGrant.user_id == user.id, McpOAuthGrant.revoked_at.is_(None),
            McpOAuthGrant.kind == "oauth",  # an API key is never an AI app's "older connection"
        )
        .order_by(McpOAuthGrant.id)
        .with_for_update()
        .all()
    )
    keys = keys_for(db, grants)
    older = older_ids(grants, keys, last_active(db, grants))
    transitions = [
        revoke_row(db, g, "user") for g in grants if g.id in older and keys[g.id] == key
    ]
    db.commit()
    done = [t for t in transitions if t is not None]
    for transition in done:
        record_revoked(db, transition)
    return len(done), sum(t["cancelled_schedules"] for t in done)
