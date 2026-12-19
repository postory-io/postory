"""Coded refusals of tool connectors: one exception, a stable code, an HTTP status.

The web route turns a :class:`ToolConnectorError` into ``CodedHTTPException``
(``{"detail", "code", ...fields}``); a client branches on ``code``, never on the
words. ``detail`` never carries a token, a header or a server's
answer body — only our own sentence and, at most, a host name.
"""

from __future__ import annotations

from typing import Any

NOT_FOUND = "tool_connector_not_found"
UNKNOWN_PROVIDER = "tool_connector_unknown_provider"
LIMIT_REACHED = "tool_connector_limit_reached"
URL_INVALID = "tool_connector_url_invalid"
UNSAFE_URL = "tool_connector_unsafe_url"
UNREACHABLE = "tool_connector_unreachable"
RESPONSE_TOO_LARGE = "tool_connector_response_too_large"
REDIRECT_REFUSED = "tool_connector_redirect_refused"
AUTH_UNSUPPORTED = "tool_connector_auth_unsupported"
RESOURCE_MISMATCH = "tool_connector_resource_mismatch"
REGISTRATION_FAILED = "tool_connector_registration_failed"
STATE_INVALID = "tool_connector_oauth_state_invalid"
ISSUER_MISMATCH = "tool_connector_issuer_mismatch"
TOKEN_EXCHANGE_FAILED = "tool_connector_token_exchange_failed"
AUTH_REJECTED = "tool_connector_auth_rejected"
SERVER_ERROR = "tool_connector_server_error"
POLICY_LOCKED = "tool_connector_policy_locked"
UNKNOWN_TOOL = "tool_connector_unknown_tool"
NOTHING_TO_REVIEW = "tool_connector_nothing_to_review"
ENCRYPTION_UNAVAILABLE = "tool_connector_encryption_unavailable"
#: The grant is gone (``invalid_grant`` on refresh, a 401 after one): status ``reconnect``.
RECONNECT_NEEDED = "tool_connector_reconnect_needed"
#: The token endpoint could not be reached or answered oddly: try again later.
REFRESH_UNAVAILABLE = "tool_connector_refresh_unavailable"
#: The connection was reconnected (a new grant) since the caller read it.
IDENTITY_CHANGED = "tool_connector_identity_changed"
#: A catalog connector that signs in with the user's API key was started without one.
API_KEY_REQUIRED = "tool_connector_api_key_required"

#: The HTTP status each code answers with.
STATUS: dict[str, int] = {
    NOT_FOUND: 404,
    UNKNOWN_PROVIDER: 404,
    LIMIT_REACHED: 400,
    URL_INVALID: 422,
    UNSAFE_URL: 400,
    UNREACHABLE: 502,
    RESPONSE_TOO_LARGE: 502,
    REDIRECT_REFUSED: 502,
    AUTH_UNSUPPORTED: 422,
    RESOURCE_MISMATCH: 422,
    REGISTRATION_FAILED: 502,
    STATE_INVALID: 400,
    ISSUER_MISMATCH: 400,
    TOKEN_EXCHANGE_FAILED: 502,
    AUTH_REJECTED: 422,
    SERVER_ERROR: 502,
    POLICY_LOCKED: 422,
    UNKNOWN_TOOL: 422,
    NOTHING_TO_REVIEW: 409,
    ENCRYPTION_UNAVAILABLE: 503,
    RECONNECT_NEEDED: 409,
    REFRESH_UNAVAILABLE: 502,
    IDENTITY_CHANGED: 409,
    API_KEY_REQUIRED: 422,
}


class ToolConnectorError(Exception):
    """A refusal with a stable ``code``; ``fields`` are safe to return as-is."""

    def __init__(self, code: str, detail: str, **fields: Any) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.fields = fields

    @property
    def status_code(self) -> int:
        return STATUS.get(self.code, 400)
