"""What a provider's ``delete_post`` answers and raises.

``delete_post`` returns :data:`DELETED` or :data:`ALREADY_GONE` (the platform
no longer has it: as good as deleted, so a repeat is safe) and raises
:class:`DeleteFailed` with one of the codes below — a code the caller records
and the web words, never the platform's prose.
"""

from __future__ import annotations

from typing import Any

from app.services.networks.base import CapState

DELETED = "deleted"
ALREADY_GONE = "already_gone"

#: The account's authorization is gone: reconnect, then try again.
AUTH = "auth"
#: The platform asked us to slow down: try again later.
RATE_LIMITED = "rate_limited"
#: The platform refused this delete (not the account's post, a restriction).
FORBIDDEN = "forbidden"
#: The platform answered without deleting it (X ``deleted: false``).
NOT_DELETED = "not_deleted"
#: Anything else the platform or the network failed with: try again.
PLATFORM_ERROR = "platform_error"

FAILURE_CODES = frozenset({AUTH, RATE_LIMITED, FORBIDDEN, NOT_DELETED, PLATFORM_ERROR})


class DeleteFailed(Exception):
    """A part could not be deleted; ``code`` is one of :data:`FAILURE_CODES`."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or code)
        self.code = code
        self.detail = detail


def account_delete_state(state: CapState, account: Any) -> CapState:
    """Narrow a platform-wide ``available`` delete to one account: an account
    whose token is no longer valid must reconnect first. A stand-in without a
    token status (a state dict, None) keeps the platform's state."""
    if state != "available" or account is None:
        return state
    token_status = getattr(account, "token_status", None)
    if token_status is not None and token_status != "valid":
        return "needs_reconnect"
    return state
