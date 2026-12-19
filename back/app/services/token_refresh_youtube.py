"""Keep a YouTube access token fresh (an hour each) from its refresh token.

The steps are every Google network's (``connectors/google_oauth.GoogleConnect.ensure_token_fresh``):
``invalid_grant`` (the user removed Postory at myaccount.google.com/permissions,
changed their password, or the consent lapsed) marks the row ``revoked``, which
the reconnect alert and the next Schedule read; anything else that fails is a
503 ``token_check_unavailable``.
"""

from __future__ import annotations

from app.models.social_connection import SocialConnection
from app.services.connectors import youtube


async def ensure_youtube_token_fresh(conn: SocialConnection, db) -> bool:
    """Whether the row's access token may be used now, refreshing it when due."""
    return await youtube.GOOGLE.ensure_token_fresh(conn, db)
