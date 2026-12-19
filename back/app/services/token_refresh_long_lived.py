"""Provider calls for refreshable long-lived social tokens."""

import logging

import httpx

logger = logging.getLogger(__name__)

THREADS_REFRESH_URL = "https://graph.threads.net/refresh_access_token"
LINKEDIN_TOKEN_URL = "https://www.linkedin.com/oauth/v2/accessToken"


# Meta OAuth codes that mean the token is gone for good: 190 "invalid/expired
# token" (covers the user de-authorizing the app) and 102 "invalid session".
# Retrying either one can only echo the same error back.
THREADS_TERMINAL_OAUTH_CODES = (102, 190)


async def refresh_threads_token_detail(
    connection_id, access_token: str
) -> tuple[dict | None, int | None]:
    """Refresh one Threads long-lived token.

    Returns ``(result, error_code)``: the new token on success, otherwise the
    Meta OAuth error code when the provider named one, so the caller can tell a
    revoked authorization from a transient failure.
    """
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(
                THREADS_REFRESH_URL,
                params={
                    "grant_type": "th_refresh_token",
                    "access_token": access_token,
                },
            )
            if resp.status_code == 200:
                data = resp.json()
                return {
                    "access_token": data["access_token"],
                    "expires_in": data.get("expires_in", 5184000),
                }, None
            logger.warning(
                "Threads token refresh failed for connection %s: status=%d body=%s",
                connection_id,
                resp.status_code,
                resp.text,
            )
            return None, _oauth_error_code(resp)
    except Exception:
        logger.exception("Threads token refresh error for connection %s", connection_id)
        return None, None


def _oauth_error_code(resp: httpx.Response) -> int | None:
    """The Meta OAuth error code in a failed response body, if it carries one."""
    try:
        code = (resp.json().get("error") or {}).get("code")
    except (ValueError, AttributeError):
        return None
    return code if isinstance(code, int) else None


async def refresh_threads_token(connection_id, access_token: str) -> dict | None:
    """Attempt to refresh one Threads long-lived token."""
    result, _ = await refresh_threads_token_detail(connection_id, access_token)
    return result


async def refresh_linkedin_token(connection_id, refresh_token: str) -> dict | None:
    """Attempt to refresh one LinkedIn access token."""
    from app.config import settings

    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                LINKEDIN_TOKEN_URL,
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                    "client_id": settings.linkedin_client_id,
                    "client_secret": settings.linkedin_client_secret,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            if resp.status_code == 200:
                data = resp.json()
                return {
                    "access_token": data["access_token"],
                    "expires_in": data.get("expires_in", 5184000),
                }
            logger.warning(
                "LinkedIn token refresh failed for connection %s: status=%d body=%s",
                connection_id,
                resp.status_code,
                resp.text,
            )
            return None
    except Exception:
        logger.exception("LinkedIn token refresh error for connection %s", connection_id)
        return None
