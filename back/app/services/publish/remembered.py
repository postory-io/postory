"""What an account's owner chose the last time they published there.

A setting marked ``x-postory-remembered`` (TikTok's audience and interactions) that a
post leaves unset takes the account's last choice: ``connection_publish_prefs.
default_settings``, read by :func:`overlay` wherever the post's settings are read.
Every delivery made settles them (:func:`settle`): the choices it goes out with are
written into the post, so a later choice elsewhere never changes a post already queued,
and become the account's last ones.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import object_session
from sqlalchemy.orm.attributes import set_committed_value
from sqlalchemy.orm.exc import UnmappedInstanceError


def _provider(platform: str | None):
    from app.services.networks.registry import PROVIDERS

    return PROVIDERS.get(platform or "")


def last_choices(db, connection) -> dict[str, Any]:
    """The account's last remembered choices, those its network's model still takes."""
    from app.services.networks.settings_models import NetworkSettingsInvalid
    from app.services.post_plan import load_prefs

    provider = _provider(connection.platform)
    keys = provider.remembered_keys() if provider is not None else ()
    prefs = load_prefs(db, connection.id) if keys and db is not None else None
    stored = {k: v for k, v in (getattr(prefs, "default_settings", None) or {}).items() if k in keys}
    if not stored:
        return {}
    try:
        provider.validate_settings(stored)
    except NetworkSettingsInvalid as exc:
        bad = {error["field"].split(".")[0] for error in exc.errors}
        return {k: v for k, v in stored.items() if k not in bad}
    return stored


def _session(*rows):
    for row in rows:
        try:
            if (db := object_session(row)) is not None:
                return db
        except UnmappedInstanceError:  # a stand-in shape: nothing to read
            continue
    return None


def overlay(post, connection, entry: Mapping[str, Any] | None) -> dict[str, Any]:
    """``entry`` (the account's settings on ``post``) over its last choices: a key the
    post sets wins, ``False`` included."""
    own = dict(entry) if isinstance(entry, Mapping) else {}
    provider = _provider(getattr(connection, "platform", None))
    keys = provider.remembered_keys() if provider is not None else ()
    if all(key in own for key in keys):
        return own
    db = _session(connection, post)
    return {**(last_choices(db, connection) if db is not None else {}), **own}


def settle(db, user_id, post, connections: Iterable[Any]) -> None:
    """Called where a delivery of ``post`` is made, inside its transaction (no commit)."""
    from app.models.connection_publish_prefs import ConnectionPublishPrefs
    from app.models.post import Post

    settings = dict(post.per_connection_settings or {})
    changed = False
    for connection in sorted(connections, key=lambda c: str(c.id)):
        provider = _provider(connection.platform)
        keys = provider.remembered_keys() if provider is not None else ()
        if not keys:
            continue
        own = settings.get(str(connection.id)) or {}
        full = overlay(post, connection, own)
        chosen = {key: full[key] for key in keys if full.get(key) is not None}
        if not chosen:
            continue
        if any(key not in own for key in chosen):
            settings[str(connection.id)] = {**own, **chosen}
            changed = True
        # An upsert: two first deliveries at once both find no row.
        new = insert(ConnectionPublishPrefs).values(
            connection_id=connection.id, user_id=user_id, default_settings=chosen)
        db.execute(new.on_conflict_do_update(
            index_elements=["connection_id"],
            set_={"default_settings": ConnectionPublishPrefs.default_settings.op("||")(new.excluded.default_settings)},
        ))
    if changed:
        # Not an edit of the post: its revision (``updated_at``) stands, so an open composer's save still lands.
        db.execute(update(Post).where(Post.id == post.id)
                   .values(per_connection_settings=settings, updated_at=Post.updated_at)
                   .execution_options(synchronize_session=False))
        set_committed_value(post, "per_connection_settings", settings)


__all__ = ["last_choices", "overlay", "settle"]
