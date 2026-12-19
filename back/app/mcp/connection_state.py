"""Display credential health separately from standing delivery authority.

An AI app's credential is its OAuth client row and refresh tokens:
``active`` · ``awaiting_connection`` · ``reconnect_required``. A ``pst_`` key
(``McpOAuthGrant.kind`` ``api_key``, ``models/api_key.py``)
has neither — its credential is the key itself, so its state is the grant's
own: ``active`` · ``paused`` (the owner paused this key) · ``revoked`` ·
``signed_out`` (a sign-out-everywhere bumped the user's token version), never
``reconnect_required``.
"""
from datetime import datetime, timezone

from sqlalchemy import func

from app.mcp.oauth_store import ACCESS_TOKEN_TTL, CODE_TTL_SECONDS
from app.models.mcp_oauth import McpOAuthClient, McpOAuthGrant, McpOAuthRefreshToken
from app.models.user import User


def _key_states(db, keys):
    """grant id → the key grant's own state (module docstring)."""
    versions = dict(db.query(User.id, User.token_version).filter(
        User.id.in_({g.user_id for g in keys}),
    ).all())
    out = {}
    for grant in keys:
        if grant.revoked_at is not None:
            out[grant.id] = "revoked"
        elif (grant.token_version or 0) != (versions.get(grant.user_id) or 0):
            out[grant.id] = "signed_out"
        elif getattr(grant, "paused_at", None) is not None:
            out[grant.id] = "paused"
        else:
            out[grant.id] = "active"
    return out


def credential_states(db, grants):
    if not grants:
        return {}
    keys = [g for g in grants if (getattr(g, "kind", None) or "oauth") != "oauth"]
    out = _key_states(db, keys) if keys else {}
    grants = [g for g in grants if (getattr(g, "kind", None) or "oauth") == "oauth"]
    if not grants:
        return out
    ids = [g.id for g in grants]
    now = datetime.now(timezone.utc)
    clients = {
        row[0] for row in db.query(McpOAuthClient.client_id).filter(
            McpOAuthClient.client_id.in_([g.client_id for g in grants]),
        ).all()
    }
    live_refresh = {row[0] for row in db.query(McpOAuthRefreshToken.grant_id).filter(
        McpOAuthRefreshToken.grant_id.in_(ids),
        McpOAuthRefreshToken.revoked_at.is_(None),
        McpOAuthRefreshToken.expires_at > now,
    ).distinct().all()}
    latest = dict(db.query(McpOAuthRefreshToken.grant_id,
                           func.max(McpOAuthRefreshToken.created_at)).filter(
        McpOAuthRefreshToken.grant_id.in_(ids),
    ).group_by(McpOAuthRefreshToken.grant_id).all())
    for grant in grants:
        minted = latest.get(grant.id)
        if minted and minted.tzinfo is None:
            minted = minted.replace(tzinfo=timezone.utc)
        created = grant.created_at
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        if grant.client_id not in clients:
            value = "reconnect_required"
        elif grant.id in live_refresh or (minted and minted + ACCESS_TOKEN_TTL > now):
            value = "active"
        elif minted is None and (now - created).total_seconds() < CODE_TTL_SECONDS:
            value = "awaiting_connection"
        else:
            value = "reconnect_required"
        out[grant.id] = value
    return out


def reconnect_preview(user_id, client_id):
    """Snapshot only: the warning also covers deliveries queued after this read."""
    from app.database import SessionLocal
    from app.models.publish_task import PublishTask
    from app.models.scheduled_post import ScheduledPost

    with SessionLocal() as db:
        grant_ids = [row[0] for row in db.query(McpOAuthGrant.id).filter(
            McpOAuthGrant.user_id == user_id, McpOAuthGrant.client_id == client_id,
            McpOAuthGrant.revoked_at.is_(None),
        ).all()]
        count = 0
        if grant_ids:
            count = db.query(PublishTask).filter(
                PublishTask.user_id == user_id, PublishTask.mcp_grant_id.in_(grant_ids),
                PublishTask.status == "pending",
            ).count() + db.query(ScheduledPost).filter(
                ScheduledPost.user_id == user_id, ScheduledPost.mcp_grant_id.in_(grant_ids),
                ScheduledPost.status.in_(("pending", "reminded")),
            ).count()
        return bool(grant_ids), count
