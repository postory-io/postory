"""Resolver helpers for per-account settings on SocialConnection."""

from typing import Any, Optional

from app.models.social_connection import SocialConnection


def resolve_field(
    auto_value: Any,
    override_value: Any,
    auto_enabled: bool,
) -> Any:
    """Return override_value if not auto_enabled and override is set, else auto_value."""
    if not auto_enabled and override_value is not None:
        return override_value
    return auto_value


def get_resolved_bio(conn: SocialConnection) -> Optional[str]:
    """Resolve the effective bio for a connection."""
    return resolve_field(conn.enriched_bio or conn.bio, conn.bio_override, conn.bio_auto_enabled)
