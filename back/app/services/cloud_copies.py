"""People's own copies of Postory that publish through this server.

Only Postory Cloud serves them: the hosted edition replaces this module. Here there are none.
"""

from typing import Iterable, Optional


def offered(user) -> bool:
    """Whether Settings → API keys offers ``user`` a key for their own copy."""
    return False


def key_room(working: int) -> None:
    """Refuse a new copy key when the account already holds ``working`` of them that work. Here: never."""
    return None


def about(db, grant_ids: Iterable) -> dict:
    """The copy working with each key's grant: its address, version and when it last called."""
    return {}


def delivery_grant(db, row) -> Optional[object]:
    """The grant of the copy that queued this delivery, if one did."""
    return None


def delivery_denial(db, row) -> Optional[str]:
    """Why a delivery a copy queued may not go out (``mcp_authorization``'s ``DENIAL_*``)."""
    return None


def network_stopped(db, grant_id, platform: str) -> bool:
    """Whether what this grant set may not go out to this network: a copy's, where copies may not publish."""
    return False


def queued_counts(db, user_id, grant_ids: Iterable) -> dict:
    """Per grant, how many deliveries :func:`cancel_deliveries` would take out now."""
    return {}


def cancel_deliveries(db, user, grant_id, *, reason: str) -> list:
    """Cancel what a copy queued with this grant; the ids of the rows. No commit."""
    return []


def held_credits(db, user_id, *, since=None, until=None):
    """What the open AI calls of the user's copies may still take."""
    return 0
