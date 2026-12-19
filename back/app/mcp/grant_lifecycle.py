"""One durable revoke transition and one audit event across all entry points."""
from datetime import datetime, timezone
import logging

from app.mcp import audit, telemetry_lifecycle
from app.models.user import User

logger = logging.getLogger(__name__)


def revoke_row(db, grant, reason):
    """Caller holds the grant row lock and commits the whole transition."""
    from app.services.publish.mcp_cancel import cancel_grant_deliveries

    if grant.revoked_at is not None:
        return None
    reason = reason[:32]
    grant.revoked_at = datetime.now(timezone.utc)
    grant.revoked_reason = reason
    db.flush()
    user = db.get(User, grant.user_id)
    cancelled = cancel_grant_deliveries(
        db, user, grant.id, reason=reason, commit=False,
    ) if user is not None else None
    from app.services.webhooks.endpoints import disable_grant_webhooks

    disable_grant_webhooks(db, grant.id)  # a revoked key's webhooks stop
    return dict(user_id=grant.user_id, client_id=grant.client_id,
                grant_id=grant.id, reason=reason,
                cancelled_schedules=cancelled.count if cancelled else 0,
                cancelled_schedule_ids=cancelled.scheduled_ids if cancelled else [])


def record_revoked(db, transition):
    """Called once, after commit. Failed/repeated attempts have no transition."""
    from app.mcp.grant_store import still_connected

    if transition is None:
        return
    reason = transition["reason"]
    tool = {"user": "grant.revoke", "reconsent": "oauth.reconsent",
            "client_revoke": "oauth.revoke", "refresh_reuse": "oauth.refresh"}.get(reason, "oauth.revoke")
    audit.record(
        user_id=transition["user_id"], client_id=transition["client_id"],
        grant_id=transition["grant_id"], tool=tool,
        tool_class="SETTINGS" if reason == "user" else "AUTH",
        status="denied" if reason == "refresh_reuse" else "ok",
        error_code="refresh_reuse" if reason == "refresh_reuse" else None,
        args_summary={"reason": reason, "revoked_now": True,
                      "cancelled_schedules": transition["cancelled_schedules"]},
    )
    try:
        telemetry_lifecycle.connection_revoked(
            user_id=transition["user_id"], client_id=transition["client_id"],
            grant_id=transition["grant_id"], reason=reason,
            still_connected=still_connected(db, transition["user_id"]),
        )
    except Exception:
        logger.error("MCP revocation telemetry failed after commit", exc_info=True)
    # The user hears of each queued post the revoke took out: a revoke
    # from inside the AI app shows them nothing else.
    from app.services.publish.mcp_cancel import notify_cancelled

    notify_cancelled(db, transition["grant_id"], transition["cancelled_schedule_ids"])
