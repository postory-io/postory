"""Why a grant may not mint tokens — the verdict the token endpoint keeps to itself.

Split out of ``oauth_provider`` on the object boundary: that module is the OAuth
authorization server's flow; this is the one decision it makes at both the code
exchange and the refresh — may this grant snapshot still mint for this subject,
client and ``token_version`` — now with a REASON, which goes to product analytics
(``telemetry_lifecycle.token_exchange_failed``) and never to the client.
"""

from __future__ import annotations

from uuid import UUID

from mcp.server.auth.provider import TokenError

from app.mcp import telemetry_lifecycle as lifecycle
from app.mcp.scopes import BASE_SCOPE
from app.models.user import BLOCKED_STATUSES


def grant_revoked(grant_type: str, reason: str, client) -> TokenError:
    # One uniform error — no oracle for which of user-gone / banned /
    # version-bumped / grant-revoked / token-replayed invalidated the grant.
    # The reason goes to product analytics only.
    lifecycle.token_exchange_failed(
        grant_type=grant_type, reason=reason, client_id=client.client_id, client_name=client.client_name
    )
    return TokenError(error="invalid_grant", error_description="Grant is no longer valid")


def grant_unusable(snapshot: dict | None, token_version: int, user_id: UUID, client_id: str) -> str | None:
    """Why a caller snapshot may NOT mint tokens for this subject, client and
    ``token_version`` — None when it may."""
    if snapshot is None:
        return "grant_not_found"
    if snapshot["status"] in BLOCKED_STATUSES:
        return "user_blocked"
    if (snapshot["token_version"] or 0) != token_version:
        return "token_version_mismatch"
    if snapshot["grant_revoked_at"] is not None:
        return "grant_revoked"
    if (snapshot["grant_token_version"] or 0) != (snapshot["token_version"] or 0):
        return "grant_version_stale"
    if snapshot["grant_user_id"] != user_id:
        return "grant_user_mismatch"
    if snapshot["grant_client_id"] != client_id:
        return "grant_client_mismatch"
    if BASE_SCOPE not in (snapshot["grant_scopes"] or []):
        # Tokens are minted FROM this row (``oauth_provider._mint_tokens``), so
        # this is where the base scope is enforced now. A grant without it would
        # mint a token the SDK's bearer middleware refuses on every call.
        return "grant_missing_base_scope"
    return None
