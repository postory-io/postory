"""A host's own test accounts. The open edition has none: no address or domain is special."""

from __future__ import annotations

from app.config import settings
from app.models.user import User

#: In a non-production environment letters go only to these addresses.
DEV_EMAIL_ALLOWLIST: frozenset[str] = frozenset()
#: Where an operational alert goes.
ADMIN_ALERT_EMAIL = settings.support_email


def canonical_test_email(address: str) -> str:
    """Normalize case and Gmail plus-addressing, to compare two addresses."""
    address = (address or "").strip().lower()
    local, separator, domain = address.partition("@")
    if not separator:
        return address
    if domain in {"gmail.com", "googlemail.com"}:
        local = local.split("+", 1)[0]
        domain = "gmail.com"
    return f"{local}@{domain}"


def is_internal_test_user(user: User) -> bool:
    return False
