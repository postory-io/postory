"""Keep a Google Business Profile access token fresh (an hour each) from its refresh token.

The steps are every Google network's (``connectors/google_oauth.GoogleConnect.ensure_token_fresh``):
``invalid_grant`` marks the row and its consent's other rows holding the same
token ``revoked``; anything else that fails is a 503 ``token_check_unavailable``.
"""

from __future__ import annotations

from app.models.social_connection import SocialConnection
from app.services.connectors import google_business as gbp


async def ensure_google_business_token_fresh(conn: SocialConnection, db) -> bool:
    """Whether the row's access token may be used now, refreshing it when due."""
    return await gbp.GOOGLE.ensure_token_fresh(conn, db)
