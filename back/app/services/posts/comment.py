"""A draft's first comment and account markers on save — the web composer's
fields beside the parts (``create_post`` / ``update_post``).

* ``first_comment`` is a reply to part 1 that every account of the post sends
  (``services/post_plan.py`` resolves it); one account may have its own
  (``comment_override``, ``""`` = none there).
* A comment is checked against each account's own text limit through the
  network registry (``TextRules.publish_limit``, counted as that network
  counts): an account's own comment against its account, the post's comment
  against every account the draft is for that does not have its own. A refusal
  is a 422 ``first_comment_too_long`` naming the account, its network and limit.
* ``target_connection_ids`` marks every account the composer had selected
  (``post_variants.mark_draft_targets``), so a reopened draft selects them all.
* A comment goes only to an account whose network takes one (the registry's
  ``first_comment``; LinkedIn takes none). The post's comment on a post
  for X and LinkedIn is fine — X sends it, LinkedIn does not; it is refused
  (422 ``capability_unsupported``, ``capability_gate``) when no account of the
  post takes one, or as an account's own comment on a network that takes none.
  Save checks it (``check_comment_limits``), and so do the content gates at
  schedule and publish (``comment_capability_refusal``).
"""

from __future__ import annotations

from typing import Any, Mapping
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection

#: The 422 code of a comment longer than its account's network allows.
FIRST_COMMENT_TOO_LONG = "first_comment_too_long"


def _limit_for(connection: SocialConnection) -> int | None:
    from app.services.networks.registry import PROVIDERS

    provider = PROVIDERS.get(connection.platform or "")
    return provider.text.publish_limit(connection) if provider is not None else None


def over_limit(connection: SocialConnection, text: str) -> tuple[int, int] | None:
    """``(limit, count)`` when ``text`` passes the account's own publish limit
    (the network registry's ``TextRules``, counted as that network counts)."""
    from app.services.post_length import post_length

    limit = _limit_for(connection)
    if limit is None or not text:
        return None
    count = post_length(connection.platform, text, connection)
    return (limit, count) if count > limit else None


def _refuse_if_too_long(connection: SocialConnection, text: str) -> None:
    from app.services.coded_http_error import CodedHTTPException

    over = over_limit(connection, text)
    if over is not None:
        limit, count = over
        raise CodedHTTPException(
            422,
            "The first comment is longer than this account's network allows.",
            code=FIRST_COMMENT_TOO_LONG,
            fields={
                "connection_id": str(connection.id),
                "platform": connection.platform,
                "handle": connection.platform_username,
                "limit": limit,
                "count": count,
            },
        )


def _takes_comment(platform: str | None) -> bool:
    from app.services.networks.registry import supports

    return supports(platform, "first_comment")


def _own_comment(settings: Mapping[str, Any], connection_id: Any) -> str:
    """The account's own comment ("" when it has none, or chose none)."""
    from app.services.post_plan import COMMENT_OVERRIDE_KEY

    entry = settings.get(str(connection_id)) or {}
    own = entry.get(COMMENT_OVERRIDE_KEY) if isinstance(entry, Mapping) else None
    return own.strip() if isinstance(own, str) else ""


def _refusal(connection: Any):
    from app.services.networks.capability_gate import capability_refusal
    from app.services.networks.registry import get_provider

    state = get_provider(connection.platform).capabilities.first_comment
    return capability_refusal(connection, "first_comment", state)


def comment_refusal_among(post: Any, connections: list) -> Any:
    """The 422 ``capability_unsupported`` a comment of ``post`` earns among the
    accounts it is for (``connections``), else None: an account's own comment
    on a network that takes none, or the post's comment when none of them
    takes one. A network off the registry is not judged here."""
    from app.services.networks.registry import PROVIDERS

    settings: Mapping[str, Any] = getattr(post, "per_connection_settings", None) or {}
    judged = [c for c in connections if (c.platform or "") in PROVIDERS]
    for connection in judged:
        if _own_comment(settings, connection.id) and not _takes_comment(connection.platform):
            return _refusal(connection)
    canonical = (getattr(post, "first_comment", None) or "").strip()
    if canonical and judged and not any(_takes_comment(c.platform) for c in judged):
        primary = getattr(post, "social_connection_id", None)
        first = next((c for c in judged if str(c.id) == str(primary)), judged[0])
        return _refusal(first)
    return None


def comment_capability_refusal(post: Any, connection: Any) -> Any:
    """The content gates' half (``post_delivery_validation``): None unless
    ``connection``'s network takes no comment and this delivery has one —
    its own, or the post's while no other account of the post takes one."""
    if post is None or connection is None or _takes_comment(getattr(connection, "platform", None)):
        return None
    from app.services.networks.registry import PROVIDERS

    if (getattr(connection, "platform", None) or "") not in PROVIDERS:
        return None
    settings: Mapping[str, Any] = getattr(post, "per_connection_settings", None) or {}
    if _own_comment(settings, getattr(connection, "id", None)):
        return _refusal(connection)
    if not (getattr(post, "first_comment", None) or "").strip():
        return None
    from sqlalchemy.orm import object_session

    session = object_session(post) if hasattr(post, "_sa_instance_state") else None
    if session is None:  # a stand-in post: its other accounts are unknown, save judged them
        return None
    others = [c for c in _post_connections(session, post) if str(c.id) != str(connection.id)]
    return comment_refusal_among(post, [connection, *others])


def _post_connection_ids(post: Any) -> set[str]:
    """The accounts the post is for: the primary and every entry marked or
    holding its own comment."""
    from app.services.post_plan import COMMENT_OVERRIDE_KEY
    from app.services.post_variants import TARGET_KEY

    settings: Mapping[str, Any] = getattr(post, "per_connection_settings", None) or {}
    ids: set[str] = set()
    if post.social_connection_id is not None:
        ids.add(str(post.social_connection_id))
    for key, entry in settings.items():
        if isinstance(entry, Mapping) and (
            entry.get(TARGET_KEY) is True or isinstance(entry.get(COMMENT_OVERRIDE_KEY), str)
        ):
            ids.add(str(key))
    return ids


def _post_connections(db: Session, post: Any) -> list:
    ids = _post_connection_ids(post)
    if not ids:
        return []
    return (
        db.query(SocialConnection)
        .filter(SocialConnection.user_id == post.user_id, SocialConnection.id.in_([UUID(i) for i in ids]))
        .all()
    )


def check_comment_limits(db: Session, post: Any, user_id: UUID) -> None:
    """422 when a first comment the draft would send cannot go out: an
    account's network takes none (``comment_refusal_among``), or it passes
    its account's limit.

    Reads the post as it is about to be saved: its ``first_comment``, each
    entry's ``comment_override`` and the accounts it is for (the primary and
    every entry marked or holding its own comment) — so adding an account to
    a post that has a comment is judged too.
    """
    from app.services.post_plan import COMMENT_OVERRIDE_KEY

    settings: Mapping[str, Any] = getattr(post, "per_connection_settings", None) or {}
    canonical = (getattr(post, "first_comment", None) or "").strip()
    ids = _post_connection_ids(post)
    if not ids:
        return
    has_override = any(
        isinstance(entry, Mapping) and isinstance(entry.get(COMMENT_OVERRIDE_KEY), str)
        for entry in settings.values()
    )
    if not canonical and not has_override:
        return
    connections = (
        db.query(SocialConnection)
        .filter(SocialConnection.user_id == user_id, SocialConnection.id.in_([UUID(i) for i in ids]))
        .all()
    )
    refusal = comment_refusal_among(post, connections)
    if refusal is not None:
        raise refusal
    from app.services.networks.registry import PROVIDERS

    for connection in connections:
        if (connection.platform or "") in PROVIDERS and not _takes_comment(connection.platform):
            continue  # it sends no comment: no limit to hold it to
        entry = settings.get(str(connection.id)) or {}
        own = entry.get(COMMENT_OVERRIDE_KEY) if isinstance(entry, Mapping) else None
        _refuse_if_too_long(connection, own.strip() if isinstance(own, str) else canonical)


def apply_comment_fields(db: Session, post: Any, user_id: UUID, data: Any, settings_map: dict) -> dict:
    """Write the supplied comment fields onto ``post``; returns the settings map
    with any ``connection_comment_overrides`` merged (owned accounts only)."""
    from .ownership import keep_owned_variants, resolve_variant_ids

    provided = data.model_fields_set
    if "first_comment" in provided:
        post.first_comment = (data.first_comment or "").strip() or None
    if "first_comment_delay_seconds" in provided:
        post.first_comment_delay_seconds = data.first_comment_delay_seconds
    overrides = data.connection_comment_overrides
    if overrides:
        from app.services.post_variants import merge_comment_overrides

        usable, _platforms = resolve_variant_ids(db, user_id, set(overrides))
        settings_map = merge_comment_overrides(
            settings_map,
            keep_owned_variants(overrides, usable),
            canonical_comment=post.first_comment,
        )
    return settings_map


def apply_target_marks(db: Session, user_id: UUID, data: Any, settings_map: dict, primary_id) -> dict:
    """Mark the composer's selected accounts when the request names them."""
    if "target_connection_ids" not in data.model_fields_set or data.target_connection_ids is None:
        return settings_map
    from app.services.post_variants import mark_draft_targets

    from .ownership import resolve_variant_ids

    wanted = list(dict.fromkeys(data.target_connection_ids))
    usable, _platforms = resolve_variant_ids(db, user_id, set(wanted))
    return mark_draft_targets(
        settings_map, [value for value in wanted if value in usable], primary_id=primary_id
    )
