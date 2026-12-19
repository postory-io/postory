"""Delete one post from LinkedIn: ``DELETE /rest/posts/{encoded post urn}``.

https://learn.microsoft.com/linkedin/marketing/community-management/shares/posts-api
(Delete Posts, ``li-lms-2026-11``): the member's own post under
``w_member_social``, headers ``LinkedIn-Version``, ``X-Restli-Protocol-Version:
2.0.0`` and ``X-RestLi-Method: DELETE``. Success is ``204`` — idempotent, a
post already deleted answers ``204`` too — and ``404``/``410`` mean it is gone.
Answers ``deletion.DELETED`` or ``ALREADY_GONE``, else raises
``deletion.DeleteFailed`` with a code read from the HTTP status, never
LinkedIn's prose.
"""

from __future__ import annotations

import logging
from urllib.parse import quote

import httpx
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.services.linkedin_connector import LINKEDIN_API_VERSION, LINKEDIN_POSTS_URL
from app.services.networks import deletion

logger = logging.getLogger(__name__)

#: What publish stores as the post id: ``x-restli-id``, a share or ugcPost URN.
_POST_URN_PREFIXES = ("urn:li:share:", "urn:li:ugcPost:")


async def delete_from_linkedin(db: Session, connection: SocialConnection, post_urn: str) -> str:
    if not str(post_urn).startswith(_POST_URN_PREFIXES):
        raise deletion.DeleteFailed(deletion.PLATFORM_ERROR, "not a LinkedIn post URN")
    if not connection.access_token or (connection.token_status and connection.token_status != "valid"):
        raise deletion.DeleteFailed(deletion.AUTH, "LinkedIn authorization expired")

    from app.services.token_refresh import ensure_linkedin_token_fresh

    if not await ensure_linkedin_token_fresh(connection, db):
        raise deletion.DeleteFailed(deletion.AUTH, "LinkedIn authorization expired")
    access_token = connection.access_token
    # The freshness check may have written the row: never hold a transaction across the call.
    db.commit()

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.delete(
                f"{LINKEDIN_POSTS_URL}/{quote(post_urn, safe='')}",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "LinkedIn-Version": LINKEDIN_API_VERSION,
                    "X-Restli-Protocol-Version": "2.0.0",
                    "X-RestLi-Method": "DELETE",
                },
            )
    except httpx.HTTPError as exc:
        raise deletion.DeleteFailed(deletion.PLATFORM_ERROR, f"LinkedIn unreachable: {type(exc).__name__}") from exc

    if resp.status_code in (200, 204):
        return deletion.DELETED
    if resp.status_code in (404, 410):
        return deletion.ALREADY_GONE
    if resp.status_code == 401:
        connection.token_status = "expired"
        db.commit()
        raise deletion.DeleteFailed(deletion.AUTH, "LinkedIn answered 401")
    if resp.status_code == 429:
        raise deletion.DeleteFailed(deletion.RATE_LIMITED, "LinkedIn answered 429")
    if resp.status_code == 403:
        logger.warning("LinkedIn delete forbidden (403) for %s: %s", post_urn, resp.text[:300])
        raise deletion.DeleteFailed(deletion.FORBIDDEN, "LinkedIn answered 403")
    logger.error("LinkedIn delete failed (%s) for %s: %s", resp.status_code, post_urn, resp.text[:300])
    raise deletion.DeleteFailed(deletion.PLATFORM_ERROR, f"LinkedIn answered {resp.status_code}")
