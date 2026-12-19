"""Per-connection copy variants for saved posts.

The canonical copy remains ``Post.content``.  A connection may opt into a
different single-post body through ``per_connection_settings`` without
duplicating the Post (and therefore its media, calendar link, or schedules).

An account on a network that posts one part (its registry ``thread_mode``
``none``: LinkedIn, YouTube, TikTok…) with no version of its own goes out with
part 1 of a shared post of several parts, and only part 1's media
(:func:`effective_post_parts`, the one per-account resolver every reader goes
through: delivery plan, content gates, previews, card issues, MCP and API).
"""

from __future__ import annotations

from typing import Any, Mapping

from app.services.networks.registry import PROVIDERS as _PROVIDERS


CONTENT_OVERRIDE_KEY = "content_override"
PARTS_OVERRIDE_KEY = "parts_override"
MAX_VARIANT_PARTS = 25
# Views over the network providers' settings models (``services/networks``),
# the one place a network's per-account settings are declared.
PLATFORM_ALLOWED_SETTINGS = {
    name: set(provider.setting_keys()) for name, provider in _PROVIDERS.items()
}
PLATFORM_SETTING_KEYS = set().union(*PLATFORM_ALLOWED_SETTINGS.values())
# A stored null here shadows the post's legacy top-level column (``effective_connection_settings``).
_LEGACY_NULLABLE = {"topic_tag", "community_id"}


def effective_post_content(post: Any, connection: Any, *, platform: Any = None) -> str:
    """Return the publish/preview body (part 1) for ``connection``."""
    return effective_post_parts(post, connection, platform=platform)[0]


def canonical_post_parts(post: Any) -> list[str]:
    """Return the canonical Original version without importing ORM helpers."""
    parts = [getattr(post, "content", "") or ""]
    segments = getattr(post, "segments", None) or []
    parts.extend(
        (getattr(segment, "content", "") or "")
        for segment in sorted(segments, key=lambda item: item.position)
    )
    return parts


def takes_parts(platform: Any) -> bool:
    """Whether ``platform``'s network sends a post's later parts (a reply chain or
    comments: ``thread_mode`` not ``none``) — the one rule of "takes multi-part"
    (``threads_util.can_thread``, the composer's ``canThread``, the chat's
    ``versions.account_threads``). An account whose part delivery needs a reconnect
    still takes them: its gate says so."""
    from app.services.threads_util import can_thread

    return can_thread(platform)


def _connection_platform(post: Any, connection: Any) -> str | None:
    """The platform of ``connection`` — a ``SocialConnection`` (or any object with
    ``platform``), else an id looked up in ``post``'s own session; None when
    neither tells (a detached stand-in: no part is dropped)."""
    platform = getattr(connection, "platform", None)
    if platform:
        return str(platform)
    connection_id = getattr(connection, "id", connection)
    if connection_id is None:
        return None
    from sqlalchemy import inspect as sa_inspect

    state = sa_inspect(post, raiseerr=False)
    session = getattr(state, "session", None)
    if session is None:
        return None
    from uuid import UUID

    from app.models.social_connection import SocialConnection

    try:
        key = connection_id if isinstance(connection_id, UUID) else UUID(str(connection_id))
    except (TypeError, ValueError):
        return None
    row = session.get(SocialConnection, key)  # the identity map first: no query for a loaded row
    return getattr(row, "platform", None)


def part_one_only(post: Any, connection: Any, *, platform: Any = None) -> bool:
    """Whether ``connection`` goes out with part 1 alone of ``post``'s shared parts:
    the shared post has several, the account has no own version and its network
    takes no later parts (module docstring)."""
    connection_id = getattr(connection, "id", connection)
    settings = getattr(post, "per_connection_settings", None) or {}
    if has_own_version(settings.get(str(connection_id))):
        return False
    if len(canonical_post_parts(post)) < 2:
        return False
    platform = platform or _connection_platform(post, connection)
    return platform is not None and not takes_parts(platform)


def effective_post_parts(post: Any, connection: Any, *, platform: Any = None) -> list[str]:
    """Return the full ordered copy version for one destination: its own version,
    else the shared parts — part 1 alone on a network that posts one part
    (:func:`part_one_only`). ``connection``: the ``SocialConnection`` (its
    platform decides), or its id (looked up; ``platform`` may name it)."""
    connection_id = getattr(connection, "id", connection)
    settings = getattr(post, "per_connection_settings", None) or {}
    entry = settings.get(str(connection_id)) or {}
    raw_parts = entry.get(PARTS_OVERRIDE_KEY)
    if isinstance(raw_parts, list) and raw_parts:
        # Preserve invalid/blank slots for delivery validation instead of
        # silently dropping them and publishing a shortened chain.
        return [
            value.strip() if isinstance(value, str) else ""
            for value in raw_parts
        ]
    override = entry.get(CONTENT_OVERRIDE_KEY)
    if isinstance(override, str):
        # ``""`` is an Instagram/Facebook account's own blank caption
        # (``merge_content_overrides``); delivery validation judges it.
        return [override]
    parts = canonical_post_parts(post)
    if len(parts) > 1:
        platform = platform or _connection_platform(post, connection)
        if platform is not None and not takes_parts(platform):
            return parts[:1]
    return parts


#: A draft's extra accounts. The web composer picks accounts at
#: schedule/publish time and stores none, so an MCP draft for several accounts
#: marks each non-primary one with ``{"target": True}`` in its settings entry.
#: The merge helpers below keep unknown keys, and ``prune_dead_variant_keys``
#: and disconnect cleanup drop a dead account's whole entry.
TARGET_KEY = "target"


#: A disconnected YouTube channel's entry kept on a draft for a reconnect
#: (``youtube_data.keep_authored``): it is no account the draft is for.
KEPT_FROM_KEY = "kept_from"


def is_kept_entry(entry: Any) -> bool:
    """Whether a settings entry is one a Disconnect kept (``KEPT_FROM_KEY``)."""
    return isinstance(entry, Mapping) and bool(entry.get(KEPT_FROM_KEY))


def has_own_version(entry: Mapping[str, Any] | None) -> bool:
    """Whether a settings entry holds an account's own copy."""
    entry = entry or {}
    parts = entry.get(PARTS_OVERRIDE_KEY)
    if isinstance(parts, list) and parts:
        return True
    # A stored text, ``""`` included (an own blank caption), is the account's.
    return isinstance(entry.get(CONTENT_OVERRIDE_KEY), str)


def draft_target_ids(post: Any, connections: Mapping[str, Any] | None = None) -> list[str]:
    """The accounts a draft is for: its primary, then every account marked
    ``target`` or holding its own version — X, Threads, Bluesky, then handle.

    ``connections`` (``{id: connection}``, the user's live accounts) orders the
    extra ones and drops an id that is no longer connected; without it they
    are ordered by id.
    """
    primary = getattr(post, "social_connection_id", None)
    primary_key = str(primary) if primary is not None else None
    settings = getattr(post, "per_connection_settings", None) or {}
    extra = [
        str(key)
        for key, entry in settings.items()
        if str(key) != primary_key
        and isinstance(entry, Mapping)
        and not is_kept_entry(entry)
        and (entry.get(TARGET_KEY) is True or has_own_version(entry))
    ]
    if connections is not None:
        extra = [key for key in extra if key in connections]

        def order(key: str):
            conn = connections[key]
            platform = getattr(conn, "platform", None) or ""
            handle = (getattr(conn, "platform_username", None) or "").lower()
            provider = _PROVIDERS.get(platform)
            return (provider.order if provider is not None else 1000, handle, key)

        extra.sort(key=order)
    else:
        extra.sort()
    keep_primary = primary_key is not None and (
        connections is None or primary_key in connections
    )
    return ([primary_key] if keep_primary else []) + extra


def draft_main(post: Any) -> tuple[str | None, dict[str, Any]]:
    """A draft's main account and per-account settings as a chat's card holds them. A draft whose main account was
    disconnected (the row's FK clears it) is on its first ``target`` mark, as its card is
    (``account_set.off_gone_main``): never on no account, nor on the chat's main one."""
    settings = dict(getattr(post, "per_connection_settings", None) or {})
    primary = getattr(post, "social_connection_id", None)
    if primary is not None:
        return str(primary), settings
    marked = sorted(str(k) for k, e in settings.items() if isinstance(e, Mapping) and e.get(TARGET_KEY) is True)
    if not marked:
        return None, settings
    return marked[0], mark_draft_targets(settings, marked, primary_id=marked[0])


def retarget_settings(
    settings: Mapping[str, Any] | None,
    target_ids: list[Any],
    *,
    previous_ids: list[Any] = (),
) -> dict[str, Any]:
    """The settings map with ``target_ids`` as the draft's accounts.

    The first id is the primary (``Post.social_connection_id``) and carries no
    marker; every other one is marked. An account in ``previous_ids`` and not
    in ``target_ids`` loses its whole entry (marker, version, settings); an
    entry of any other account is left as it is.
    """
    merged = {str(key): dict(value or {}) for key, value in (settings or {}).items()}
    wanted = [str(value) for value in target_ids]
    for key in {str(value) for value in previous_ids} - set(wanted):
        merged.pop(key, None)
    for index, key in enumerate(wanted):
        entry = merged.get(key) or {}
        if index == 0:
            entry.pop(TARGET_KEY, None)
        else:
            entry[TARGET_KEY] = True
        if entry:
            merged[key] = entry
        else:
            merged.pop(key, None)
    return merged


def mark_draft_targets(
    settings: Mapping[str, Any] | None,
    target_ids: list[Any],
    *,
    primary_id: Any = None,
) -> dict[str, Any]:
    """The settings map with ``target_ids`` marked as the draft's accounts —
    the web composer's save of its account selection.

    Each listed account but the primary carries ``TARGET_KEY``; every other
    entry loses its marker but keeps its version and settings (unlike
    :func:`retarget_settings`, the MCP's replace, which drops a removed
    account's whole entry). An entry left empty is removed.
    """
    merged = {str(key): dict(value or {}) for key, value in (settings or {}).items()}
    primary = str(primary_id) if primary_id is not None else None
    wanted = {str(value) for value in target_ids} - ({primary} if primary else set())
    for key in set(merged) | wanted:
        entry = merged.get(key) or {}
        if key in wanted:
            entry[TARGET_KEY] = True
        else:
            entry.pop(TARGET_KEY, None)
        if entry:
            merged[key] = entry
        else:
            merged.pop(key, None)
    return merged


def merge_comment_overrides(
    settings: Mapping[str, Any] | None,
    overrides: Mapping[Any, str | None],
    *,
    canonical_comment: str | None,
) -> dict[str, Any]:
    """Merge accounts' own first comments (``post_plan.COMMENT_OVERRIDE_KEY``).

    A string is that account's comment — ``""`` means no comment there; null,
    or the same text as the post's ``first_comment``, inherits the post's.
    Other per-account keys are kept.
    """
    from app.services.post_plan import COMMENT_OVERRIDE_KEY

    canonical = (canonical_comment or "").strip()
    merged = {str(key): dict(value or {}) for key, value in (settings or {}).items()}
    for raw_connection_id, raw_comment in overrides.items():
        connection_id = str(raw_connection_id)
        entry = dict(merged.get(connection_id) or {})
        comment = raw_comment.strip() if isinstance(raw_comment, str) else None
        if comment is None or (comment and comment == canonical):
            entry.pop(COMMENT_OVERRIDE_KEY, None)
        else:
            entry[COMMENT_OVERRIDE_KEY] = comment
        if entry:
            merged[connection_id] = entry
        else:
            merged.pop(connection_id, None)
    return merged


def effective_connection_settings(post: Any, connection_id: Any) -> dict[str, Any]:
    """Resolve platform settings without leaking the primary to other accounts.

    Legacy posts may only have top-level settings. Those values belong to the
    post's primary connection; a different connection without a map entry must
    receive clean defaults rather than another account's topic/community/ghost.
    """
    connection_key = str(connection_id)
    settings = getattr(post, "per_connection_settings", None) or {}
    entry = dict(settings.get(connection_key) or {})
    primary_id = getattr(post, "social_connection_id", None)
    is_primary = primary_id is not None and str(primary_id) == connection_key

    return {
        "topic_tag": entry.get(
            "topic_tag",
            getattr(post, "topic_tag", None) if is_primary else None,
        ),
        "community_id": entry.get(
            "community_id",
            getattr(post, "community_id", None) if is_primary else None,
        ),
        "share_with_followers": bool(
            entry.get(
                "share_with_followers",
                getattr(post, "share_with_followers", True) if is_primary else True,
            )
        ),
        "is_ghost": bool(
            entry.get(
                "is_ghost",
                getattr(post, "is_ghost", False) if is_primary else False,
            )
        ),
    }


def merge_platform_settings(
    settings: Mapping[str, Any] | None,
    updates: Mapping[Any, Mapping[str, Any]],
    *,
    platforms: Mapping[str, str],
) -> dict[str, Any]:
    """Merge per-account publishing settings without cross-platform leakage.

    Copy/thread override keys in the same JSON entry are preserved. Settings a
    platform cannot use are removed, so a Threads topic or ghost flag can never
    follow an account into the X/Bluesky publisher by mistake. The account's
    own settings are validated through its network's model and stored as it
    normalises them; a refused value raises a 422 ``CodedHTTPException``
    (code ``network_settings_invalid``, fields ``platform`` and ``errors``:
    ``[{"field", "code"}]``) and nothing is merged.
    """

    merged = {str(key): dict(value or {}) for key, value in (settings or {}).items()}
    for raw_connection_id, update in updates.items():
        connection_id = str(raw_connection_id)
        entry = dict(merged.get(connection_id) or {})
        allowed = PLATFORM_ALLOWED_SETTINGS.get(platforms.get(connection_id, ""), set())

        for key in PLATFORM_SETTING_KEYS - allowed:
            entry.pop(key, None)
        provider = _PROVIDERS.get(platforms.get(connection_id, ""))
        for key in provider.stale_settings(update) if provider is not None else ():
            entry.pop(key, None)
        for key in allowed:
            if key not in update:
                continue
            value = update[key]
            if key == "share_with_followers":
                entry[key] = True if value is None else bool(value)
            elif key == "is_ghost":
                entry[key] = bool(value)
            elif value is None and key not in _LEGACY_NULLABLE:
                # Null = back to the network's default (no legacy column to shadow).
                entry.pop(key, None)
            else:
                entry[key] = value
        _validate_network_settings(entry, platforms.get(connection_id, ""), allowed)

        if entry:
            merged[connection_id] = entry
        else:
            merged.pop(connection_id, None)
    return merged


def _validate_network_settings(entry: dict[str, Any], platform: str, allowed: set[str]) -> None:
    """Check the entry's settings through ``platform``'s model; store its normal form."""
    from app.services.coded_http_error import CodedHTTPException
    from app.services.networks.settings_models import NetworkSettingsInvalid

    present = {key: entry[key] for key in allowed if key in entry}
    if not present:
        return
    try:
        model = _PROVIDERS[platform].validate_settings(present)
    except NetworkSettingsInvalid as exc:
        # 422 with the code, platform and per-field error codes (never prose to
        # parse); the prose names the fields for a person reading it.
        fields = (str(error.get("field") or "").split(".")[0] for error in exc.errors)
        names = ", ".join(dict.fromkeys(f.replace("_", " ") for f in fields if f and f != "__root__"))
        raise CodedHTTPException(
            422, f"These post settings are not valid for this network: {names}." if names
            else "These post settings are not valid for this network.",
            code=exc.code, fields={"platform": exc.platform, "errors": exc.errors},
        ) from exc
    for key in present:
        entry[key] = getattr(model, key)


def merge_content_overrides(
    settings: Mapping[str, Any] | None,
    overrides: Mapping[Any, str | None],
    *,
    canonical_content: str,
    platforms: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Merge explicitly supplied overrides into a JSON-safe settings map.

    Null and canonical-equivalent values mean "inherit shared copy" and remove
    the stored key. A blank string is an Instagram or Facebook account's own
    empty caption (``publish_media_meta.MEDIA_WITHOUT_TEXT``; ``platforms``:
    ``{connection id: platform}``), stored as ``""`` — whether the post has the
    media that lets it go out empty is delivery validation's call. For every
    other platform a blank inherits too. Other per-connection settings are kept.
    """
    from app.services.publish_media_meta import MEDIA_WITHOUT_TEXT

    platforms = platforms or {}
    merged = {str(key): dict(value or {}) for key, value in (settings or {}).items()}
    for raw_connection_id, raw_content in overrides.items():
        connection_id = str(raw_connection_id)
        entry = dict(merged.get(connection_id) or {})
        content = raw_content.strip() if isinstance(raw_content, str) else None
        if content == "" and platforms.get(connection_id) in MEDIA_WITHOUT_TEXT:
            entry[CONTENT_OVERRIDE_KEY] = ""
        elif not content or content == canonical_content:
            entry.pop(CONTENT_OVERRIDE_KEY, None)
        else:
            entry[CONTENT_OVERRIDE_KEY] = content
        if entry:
            merged[connection_id] = entry
        else:
            merged.pop(connection_id, None)
    return merged


def merge_parts_overrides(
    settings: Mapping[str, Any] | None,
    overrides: Mapping[Any, list[Any] | None],
    *,
    canonical_parts: list[str],
) -> dict[str, Any]:
    """Merge full per-account multipart versions into the settings JSON.

    The public schema supplies small ``{content}`` objects. Session-state callers
    may supply plain strings, so both shapes are accepted here.
    """
    merged = {str(key): dict(value or {}) for key, value in (settings or {}).items()}
    canonical = [part.strip() for part in canonical_parts]
    for raw_connection_id, raw_parts in overrides.items():
        connection_id = str(raw_connection_id)
        entry = dict(merged.get(connection_id) or {})
        parts: list[str] = []
        if raw_parts is not None:
            if len(raw_parts) > MAX_VARIANT_PARTS:
                raise ValueError(
                    f"Account versions support at most {MAX_VARIANT_PARTS} parts"
                )
            for raw_part in raw_parts:
                value = (
                    raw_part.get("content")
                    if isinstance(raw_part, Mapping)
                    else getattr(raw_part, "content", raw_part)
                )
                content = value.strip() if isinstance(value, str) else ""
                if not content:
                    raise ValueError("Every multipart part must contain text")
                parts.append(content)

        if not parts or parts == canonical:
            entry.pop(PARTS_OVERRIDE_KEY, None)
        else:
            entry[PARTS_OVERRIDE_KEY] = parts
        # New multipart versions supersede the legacy first-body-only override;
        # a clear beside an own blank caption (``""``) keeps the caption.
        if parts or entry.get(CONTENT_OVERRIDE_KEY) != "":
            entry.pop(CONTENT_OVERRIDE_KEY, None)
        if entry:
            merged[connection_id] = entry
        else:
            merged.pop(connection_id, None)
    return merged
