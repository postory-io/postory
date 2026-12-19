"""Which accounts a write may name, and what happens when one is gone.

Per-account versions (``per_connection_settings``, the ``connection_*_overrides``
payloads) are keyed by social connection id. Two very different failures hide in
one 400, and this module is where they are told apart: an id that no longer
exists is dropped silently (the account was disconnected after the version was
written), an id owned by somebody else is a tenant boundary and still refused.

Moved out of ``app/api/routes/posts.py`` unchanged, plus
``load_connection`` — the ownership-scoped lookup every write surface needs.
"""

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection


def load_connection(db: Session, user_id, connection_id) -> SocialConnection | None:
    """The caller's own connection, or ``None``.

    Always user-scoped: an unscoped lookup persists any UUID the caller sends and
    then echoes the owning user's platform, handle and avatar back in the response.
    """
    if connection_id is None:
        return None
    return (
        db.query(SocialConnection)
        .filter(
            SocialConnection.id == connection_id,
            SocialConnection.user_id == user_id,
        )
        .first()
    )


def resolve_variant_ids(db: Session, user_id, supplied_ids: set) -> tuple[set, dict]:
    """Split supplied per-account-version ids into "usable" and "gone".

    An id the caller no longer owns is one of two very different things:

    * it does not exist at all — the account was disconnected after the version
      was written. Every composer save of that post then failed with 400 "One or
      more variant accounts are unavailable" and named no account, so the post
      could not be saved, scheduled or published again. Those ids are dropped
      silently instead.
    * it exists and belongs to somebody else — a tenant boundary, still a 400.

    Returns ``(usable_ids, platforms_by_id)``; raises 400 for the tenant case.
    """
    if not supplied_ids:
        return set(), {}
    owned_rows = (
        db.query(SocialConnection.id, SocialConnection.platform)
        .filter(
            SocialConnection.user_id == user_id,
            SocialConnection.id.in_(supplied_ids),
        )
        .all()
    )
    owned_ids = {row[0] for row in owned_rows}
    foreign = (
        db.query(SocialConnection.id)
        .filter(
            SocialConnection.id.in_(supplied_ids.difference(owned_ids)),
        )
        .first()
    )
    if foreign is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="One or more variant accounts are unavailable",
        )
    return owned_ids, {str(row[0]): row[1] for row in owned_rows}


def keep_owned_variants(mapping, usable_ids: set):
    """Drop entries for accounts that no longer exist. ``None`` stays ``None``."""
    if mapping is None:
        return None
    return {key: value for key, value in mapping.items() if key in usable_ids}


def owned_target_ids(db: Session, user_id, primary_id, target_ids) -> list[str]:
    """``[primary, *others]`` — a draft's accounts as stored.

    The primary first, then each other id once, in the given order, that the
    user still owns: a gone account is dropped, another user's is the same 400
    as a foreign version (``resolve_variant_ids``).
    """
    others = [value for value in dict.fromkeys(target_ids or []) if value != primary_id]
    usable, _platforms = resolve_variant_ids(db, user_id, set(others))
    return [str(primary_id)] + [str(value) for value in others if value in usable]


def prune_dead_variant_keys(db: Session, user_id, settings_map: dict) -> dict:
    """Drop stored per_connection_settings entries whose account is gone.

    Disconnecting an account leaves its JSONB key behind on every draft,
    scheduled and archived post (and on duplicates of them). The composer sends
    every key back on save, so one disconnect made the post permanently
    unsaveable. Cleaned up on the next save as well as on disconnect.

    An entry a YouTube Disconnect kept (``youtube_data.KEPT_FROM``: the title,
    tags and description the user wrote) stays until a reconnect takes it back.
    """
    from app.services.post_variants import is_kept_entry

    if not settings_map:
        return settings_map
    live = {
        str(row[0])
        for row in db.query(SocialConnection.id)
        .filter(SocialConnection.user_id == user_id)
        .all()
    }
    return {key: value for key, value in settings_map.items() if key in live or is_kept_entry(value)}
