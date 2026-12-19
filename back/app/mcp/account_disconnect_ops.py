"""Disconnect an account over ``/api/v1`` — the body of the REST-only operation
``disconnect_account`` (``DELETE /api/v1/accounts/{connection_id}``).
Never an MCP tool or the Postory Agent's: the
account's data goes with it, and a permanent delete is the user's own act —
the API may, MCP and the agent give the Settings → Channels link (
``list_accounts``' ``manage_url``).

The engine is the web's Disconnect (``routes/connectors.disconnect``):
``connectors/lifecycle.disconnect_connection`` — the provider revoke, the cleanup,
the posts put back where they belong — and the same
``social_account_disconnected`` event, with ``source: api``.

Any connection of the user, as Settings → Channels lists them (any network,
suspended, needing a reconnect, on a paused network). The app's dialog counts
the queued deliveries (``pending`` / ``reminded``) the disconnect cancels; here an
account with any is refused ``account_has_queued_posts`` unless ``force``.
"""

from __future__ import annotations

from typing import Optional
from uuid import UUID

import anyio
import anyio.to_thread

from app.mcp.errors import McpFailure
from app.mcp.gates import require_writer
from app.services.cloud_accounts import refuse_on_cloud

#: A delivery still to go out: the app's dialog counts these two
#: (``ConnectorDisconnectDialog``), replies included.
QUEUED_STATUSES = ("pending", "reminded")


def _not_found() -> McpFailure:
    return McpFailure("No connected account of this user has that connection_id.", code="account_not_found")


def check(caller, connection_id: UUID, force: bool) -> dict:
    """The account's facts for the answer, or the refusal; writes nothing. Worker thread."""
    from app.database import SessionLocal
    from app.models.scheduled_post import ScheduledPost
    from app.models.social_connection import SocialConnection

    db = SessionLocal()
    try:
        # Disconnecting is a write the app lets a lapsed account make;
        # the other checks stand.
        require_writer(db, caller, read_only_ok=True)
        conn = (
            db.query(SocialConnection.id, SocialConnection.platform, SocialConnection.platform_username)
            .filter(SocialConnection.id == connection_id, SocialConnection.user_id == caller.user_id)
            .first()
        )
        if conn is None:
            raise _not_found()
        queued = (
            db.query(ScheduledPost.id)
            .filter(
                ScheduledPost.social_connection_id == connection_id,
                ScheduledPost.user_id == caller.user_id,
                ScheduledPost.status.in_(QUEUED_STATUSES),
            )
            .count()
        )
        refuse_on_cloud(conn)
        if queued and not force:
            raise McpFailure(
                f"This account has {queued} queued "
                + ("delivery" if queued == 1 else "deliveries")
                + "; disconnecting cancels "
                + ("it" if queued == 1 else "them")
                + ". Nothing was changed.",
                code="account_has_queued_posts",
                connection_id=str(connection_id),
                queued_deliveries=queued,
                hint="Ask the user; on their yes, send the request again with force=true.",
            )
        return {
            "connection_id": str(conn.id),
            "platform": conn.platform,
            "handle": conn.platform_username,
            "cancelled_deliveries": queued,
        }
    finally:
        db.close()


async def disconnect(caller, connection_id: UUID, force: bool) -> dict:
    """Check, then run the web's disconnect on the event loop, as its route does."""
    from fastapi import BackgroundTasks, HTTPException

    from app.database import SessionLocal
    from app.services.analytics import capture
    from app.services.connectors.lifecycle import disconnect_connection

    facts = await anyio.to_thread.run_sync(check, caller, connection_id, bool(force))
    # The revoke is queued to Celery; a broker that refuses it falls back to one
    # attempt through `tasks` (`connector_revoke.enqueue_revoke`), run below off
    # the loop. Shielded: the call's timeout never stops a disconnect half-way.
    tasks = BackgroundTasks()
    with anyio.CancelScope(shield=True):
        db = SessionLocal()
        try:
            await disconnect_connection(db, caller.user_id, connection_id, tasks)
        except HTTPException as exc:
            if exc.status_code == 404:  # gone between the check and the delete
                raise _not_found() from None
            raise
        finally:
            db.close()
        await tasks()
    capture(
        distinct_id=caller.user_id,
        event="social_account_disconnected",
        properties={"platform": facts["platform"], "connection_id": facts["connection_id"], "source": "api"},
    )
    return {"disconnected": True, **facts}


def audit_summary(result: Optional[dict]) -> dict:
    """The audit row's account and what went (ids and counts only)."""
    if not isinstance(result, dict):
        return {}
    return {key: result[key] for key in ("platform", "cancelled_deliveries") if key in result}
