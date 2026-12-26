"""Connected-account roster and reconnect state for the attention strip."""

from typing import Optional

from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.models.user import User
from app.schemas.home import HomeAttentionAccount
from app.services.connectors import connections_for_list
from app.services.connectors.instagram_graph import instagram_auth_variant
from app.services.x_connector import x_requires_reauth

# Token statuses that mean the user has to reconnect before anything publishes.
DEAD_TOKEN_STATUSES = {"expired", "refresh_failed", "revoked"}


def _reconnect_reason(c: SocialConnection) -> Optional[str]:
    """Why the account must be reconnected, or None when it needn't be.

    ``reauth`` wins: a legacy X connection has to go through the new sign-in
    whatever its token says, and the card's copy for it is different.
    """
    if x_requires_reauth(c):
        return "reauth"
    status = c.token_status or "valid"
    return status if status in DEAD_TOKEN_STATUSES else None


def accounts_section(
    db: Session, user: User, connections: Optional[list[SocialConnection]] = None
) -> list[HomeAttentionAccount]:
    """The user's connections as the strip's roster rows.

    No read-repair here, unlike ``GET /api/accounts``. Repair is a write, this is
    the hottest read in the app, and the accounts page plus the welcome wizard's
    poll loop already run it (with the beat reaper behind them). The caller
    preloads ``connections`` once and shares them with the scope check.
    """
    if connections is None:
        connections = connections_for_list(db, user.id)
    # A channel paused past the plan's channels is not in ``connections``,
    # so no row here is ever ``suspended``; the strip counts paused ones apart.
    return [
        HomeAttentionAccount(
            connection_id=c.id,
            platform=c.platform,
            handle=c.platform_username,
            display_name=c.platform_display_name,
            avatar_url=c.platform_avatar_url,
            needs_reconnect=_reconnect_reason(c) is not None,
            reconnect_reason=_reconnect_reason(c),
            processing_status=c.processing_status,
            auth_variant=instagram_auth_variant(c),
        )
        for c in connections
    ]
