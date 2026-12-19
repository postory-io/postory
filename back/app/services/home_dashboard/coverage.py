"""Owner-scoped account selection for the attention strip."""

from typing import Optional
from app.models.social_connection import SocialConnection

def resolve_scope(
    connections: list[SocialConnection], connection_id
) -> Optional[SocialConnection]:
    """The connection the strip is scoped to, or None for "all accounts"."""
    if connection_id is None:
        return None
    for c in connections:
        if c.id == connection_id:
            return c
    return None
