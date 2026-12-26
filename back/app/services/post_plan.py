"""What one delivery sends, in order, and when: the one resolver of a post's parts.

``effective_delivery_plan`` answers it for (post, account) — the thread parts
with their delays, then the account's finisher, then the first comment (a reply
to part 1). Preflight, both publishers (through their snapshot), the MCP preview
and the confirmation fingerprint all read it, so what a user approves, what is
validated and what goes out cannot disagree.

**A part is still a ``(text, media_ids)`` pair.** ``PlannedPart`` is a 2-tuple
that also carries ``delay_seconds``, ``kind`` and ``reply_to``, so every reader
that unpacks ``for text, media_ids in parts`` keeps working unchanged and only
the code that waits or targets reads the rest.

**Storage shape** (``resolved_parts`` on both delivery tables): ``{"text",
"media_ids"}`` plus ``delay_seconds`` / ``kind`` / ``reply_to`` /
``network_settings`` / ``alt_texts`` written only when set (a delay, not a
thread part, not replying to the previous part, frozen settings or alt texts). An old row reads as a plain thread, and a plain post's snapshot
and fingerprint are byte-identical to what they were before delays existed.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Iterable, Optional

KIND_THREAD = "thread"
KIND_FINISHER = "finisher"
KIND_COMMENT = "comment"
REPLY_PREVIOUS = "previous"
REPLY_ROOT = "root"

#: ``per_connection_settings[conn]`` key of one account's own first comment.
#: A string; ``""`` means "no comment on this account".
COMMENT_OVERRIDE_KEY = "comment_override"

def _thread_mode(platform: str | None) -> str:
    """How ``platform`` sends a post's later parts (its registry entry's
    ``thread_mode``): a reply chain, comments under part 1, or none — only
    where it sends any can a finisher or a first comment go out."""
    from app.services.networks.registry import PROVIDERS

    provider = PROVIDERS.get(platform or "")
    return provider.thread_mode if provider is not None else "none"


def takes(platform: str | None, capability: str) -> bool:
    """Whether ``platform``'s network offers ``capability`` (``finisher``,
    ``first_comment``): the registry's platform-wide state."""
    from app.services.networks.registry import supports

    return supports(platform, capability)

_UNSET: Any = object()


class PlannedPart(tuple):
    """``(text, media_ids)`` with when and where it is sent.

    ``delay_seconds``: wait after the previous part went out (None: straight
    after). ``kind``: thread | finisher | comment. ``reply_to``: previous (the
    chain) | root (part 1 — the first comment). ``network_settings``: on part 1
    only, the account's network settings that differ from the network's
    defaults (X ``reply_settings``, Threads ``reply_control``, Bluesky gates) —
    frozen with the delivery, so an approval covers them and the provider sends
    these, not whatever the draft says by then. ``alt_texts``: ``{media id:
    alt text or None}`` of the part's attachments as the user approved them
    (``publish.preflight`` sets it for a confirmation) — the provider sends
    these; None (every web delivery) reads each attachment's live alt text.
    """

    def __new__(
        cls,
        text: str,
        media_ids,
        *,
        delay_seconds: Optional[int] = None,
        kind: str = KIND_THREAD,
        reply_to: str = REPLY_PREVIOUS,
        network_settings: Optional[dict] = None,
        alt_texts: Optional[dict] = None,
    ):
        part = super().__new__(cls, (text, media_ids))
        part.delay_seconds = int(delay_seconds) if delay_seconds else None
        part.kind = kind or KIND_THREAD
        part.reply_to = reply_to or REPLY_PREVIOUS
        part.network_settings = dict(network_settings) if network_settings else None
        part.alt_texts = {str(key): value for key, value in alt_texts.items()} if alt_texts is not None else None
        return part

    @property
    def text(self) -> str:
        return self[0]

    @property
    def media_ids(self):
        return self[1]


class PartText(str):
    """One part's copy that still knows its ``kind`` (thread | finisher | comment):
    what the content gates validate (:func:`delivery_texts`), so a refusal names
    the first comment or the finisher instead of calling it part N."""

    kind: str

    def __new__(cls, text: str, kind: str = KIND_THREAD):
        value = super().__new__(cls, text)
        value.kind = kind or KIND_THREAD
        return value


def part_text(part) -> PartText:
    """``part``'s copy with its kind (a plain tuple reads as a thread part)."""
    return PartText(part[0], getattr(part, "kind", KIND_THREAD))


def part_extras(part) -> dict:
    """The non-default timing/target keys of one part (a plain tuple has none)."""
    extras: dict = {}
    delay = getattr(part, "delay_seconds", None)
    if delay:
        extras["delay_seconds"] = int(delay)
    kind = getattr(part, "kind", KIND_THREAD)
    if kind and kind != KIND_THREAD:
        extras["kind"] = kind
    reply_to = getattr(part, "reply_to", REPLY_PREVIOUS)
    if reply_to and reply_to != REPLY_PREVIOUS:
        extras["reply_to"] = reply_to
    network_settings = getattr(part, "network_settings", None)
    if network_settings:
        extras["network_settings"] = dict(network_settings)
    alt_texts = getattr(part, "alt_texts", None)
    if alt_texts is not None:
        extras["alt_texts"] = dict(alt_texts)
    return extras


def with_alt_texts(part, alt_texts: dict) -> PlannedPart:
    """``part`` with its attachments' alt texts frozen from ``alt_texts``
    (``{media id: alt or None}``); a part with no attachment is unchanged."""
    if not part[1]:
        return part
    return PlannedPart(
        part[0], part[1],
        delay_seconds=getattr(part, "delay_seconds", None),
        kind=getattr(part, "kind", KIND_THREAD),
        reply_to=getattr(part, "reply_to", REPLY_PREVIOUS),
        network_settings=getattr(part, "network_settings", None),
        alt_texts={str(media_id): alt_texts.get(str(media_id)) for media_id in part[1]},
    )


def plan_to_snapshot(parts: Iterable) -> list[dict]:
    """The ``resolved_parts`` storage shape (module docstring)."""
    return [
        {
            "text": part[0],
            "media_ids": [str(value) for value in (part[1] or [])],
            **part_extras(part),
        }
        for part in parts
    ]


def part_from_item(item: dict, *, uuid_media: bool = True) -> PlannedPart:
    """One stored ``resolved_parts`` item back as a ``PlannedPart``."""
    from uuid import UUID

    media = item.get("media_ids", [])
    return PlannedPart(
        item["text"],
        [UUID(value) for value in media] if uuid_media else list(media),
        delay_seconds=item.get("delay_seconds"),
        kind=item.get("kind") or KIND_THREAD,
        reply_to=item.get("reply_to") or REPLY_PREVIOUS,
        network_settings=item.get("network_settings"),
        alt_texts=item.get("alt_texts"),
    )


def plan_from_snapshot(items: Iterable[dict] | None) -> list[PlannedPart]:
    return [part_from_item(item) for item in (items or [])]


def load_prefs(db, connection_id):
    """The account's publish prefs row, or None (no finisher)."""
    from app.models.connection_publish_prefs import ConnectionPublishPrefs

    if connection_id is None:
        return None
    return (
        db.query(ConnectionPublishPrefs)
        .filter(ConnectionPublishPrefs.connection_id == connection_id)
        .first()
    )


def comment_text(post, connection_id) -> str:
    """This account's first comment: its own override, else the post's."""
    settings = getattr(post, "per_connection_settings", None) or {}
    entry = settings.get(str(connection_id)) or {}
    if isinstance(entry, dict) and isinstance(entry.get(COMMENT_OVERRIDE_KEY), str):
        return entry[COMMENT_OVERRIDE_KEY].strip()
    return (getattr(post, "first_comment", None) or "").strip()


#: Settings the delivery options already carry and freeze (``confirmed_settings``,
#: ``tasks/publisher/options``): not repeated in ``network_settings``.
_OPTION_KEYS = frozenset({"topic_tag", "community_id", "share_with_followers", "is_ghost"})
# Frozen even at its default value: unset means something else at send.
_KEPT_WHEN_SET = frozenset({"post_type"})


def network_settings_for(post, conn) -> dict:
    """The account's stored network settings that differ from the defaults,
    and ``post_type`` whenever the user set it: an unset one follows the media
    at send (``effective_post_type``: Instagram's 2+ items a carousel), so an
    explicit default ("post") must stay frozen to mean itself.

    Read through the network's settings model, as save validated them; a
    stored value the model refuses falls back to its default, the way the
    provider's ``stored_settings`` treats it. A setting the post leaves unset
    and its network remembers is the account's last choice (``publish/remembered``).
    """
    from app.services.networks.registry import get_provider
    from app.services.networks.settings_models import NetworkSettingsInvalid
    from app.services.publish.remembered import overlay

    try:
        provider = get_provider(conn.platform)
    except Exception:  # noqa: BLE001 — an unknown network has no settings
        return {}
    settings = getattr(post, "per_connection_settings", None) or {}
    entry = overlay(post, conn, settings.get(str(conn.id)))
    keys = provider.setting_keys() - _OPTION_KEYS
    values = {key: entry[key] for key in keys if key in entry}
    if not values:
        return {}
    try:
        model = provider.validate_settings(values)
    except NetworkSettingsInvalid as exc:
        bad = {err["field"].split(".")[0] for err in exc.errors}
        try:
            model = provider.validate_settings({k: v for k, v in values.items() if k not in bad})
        except NetworkSettingsInvalid:
            return {}
    chosen = model.model_dump()
    defaults = provider.settings_model().model_dump()
    explicit = _KEPT_WHEN_SET & model.model_fields_set
    return {key: chosen[key] for key in sorted(keys)
            if key in explicit or chosen.get(key) != defaults.get(key)}


def _segment_delays(post) -> list[Optional[int]]:
    """Delay before part i (index 0 = part 1, always None), by position."""
    segments = sorted(getattr(post, "segments", None) or [], key=lambda s: s.position)
    return [None] + [getattr(segment, "delay_seconds", None) for segment in segments]


def effective_delivery_plan(
    db,
    post,
    conn,
    *,
    prefs: Any = _UNSET,
    canonical: Optional[list] = None,
    is_ghost: Optional[bool] = None,
    with_media: bool = True,
) -> list[PlannedPart]:
    """Every part one delivery of ``post`` to ``conn`` sends, in order.

    Thread parts are the account's own version (``get_effective_parts_media``)
    with each part's delay taken BY POSITION from the canonical segments, as its
    media is; a version part past the canonical count has no delay. Then, on a
    network that chains replies and unless the post is a ghost or a reply:

    * the finisher — enabled, with text, and the thread has at least
      ``finisher_min_parts`` parts;
    * the first comment — replying to part 1 (``reply_to="root"``).

    ``conn`` is the ``SocialConnection`` (its platform decides the extras).
    ``prefs`` may be passed by a caller that already read them; ``is_ghost``
    by one that resolved the delivery's options (else the post's settings).
    ``with_media=False`` skips the media read (every part's ids are ``[]``):
    for a caller that validates the copy only (:func:`delivery_texts`).
    """
    from app.services.post_variants import effective_connection_settings, effective_post_parts
    from app.services.threads_util import get_effective_parts_media

    if with_media:
        base = get_effective_parts_media(db, post, conn, canonical=canonical)
    else:
        base = [(text, []) for text in effective_post_parts(post, conn)]
    delays = _segment_delays(post)
    parts = [
        PlannedPart(
            text,
            media_ids,
            delay_seconds=delays[index] if 0 < index < len(delays) else None,
        )
        for index, (text, media_ids) in enumerate(base)
    ]
    if parts:
        parts[0].network_settings = network_settings_for(post, conn) or None
    if is_ghost is None:
        is_ghost = bool(effective_connection_settings(post, conn.id)["is_ghost"])
    if is_ghost:
        return parts[:1]
    mode = _thread_mode(conn.platform)
    if mode == "comment":
        # Each later part is a comment under part 1, never a reply to the one before.
        for part in parts[1:]:
            part.reply_to = REPLY_ROOT
    if mode == "none" or getattr(post, "reply_to_platform_post_id", None):
        return parts

    if prefs is _UNSET:
        prefs = load_prefs(db, conn.id)
    finisher = (getattr(prefs, "finisher_text", None) or "").strip() if prefs else ""
    if (
        prefs is not None
        and takes(conn.platform, "finisher")
        and prefs.finisher_enabled
        and finisher
        and len(parts) >= max(1, int(prefs.finisher_min_parts or 1))
    ):
        parts.append(
            PlannedPart(
                finisher, [], delay_seconds=prefs.finisher_delay_seconds, kind=KIND_FINISHER,
                reply_to=REPLY_ROOT if mode == "comment" else REPLY_PREVIOUS,
            )
        )
    # A comment for a network that takes none never goes out; save and the
    # content gates refuse it first (``posts/comment.py``,
    # ``post_delivery_validation.collect_capability_issues``).
    comment = comment_text(post, conn.id) if takes(conn.platform, "first_comment") else ""
    if comment:
        parts.append(
            PlannedPart(
                comment,
                [],
                delay_seconds=getattr(post, "first_comment_delay_seconds", None),
                kind=KIND_COMMENT,
                reply_to=REPLY_ROOT,
            )
        )
    return parts


def delivery_texts(db, post, conn) -> list[str]:
    """The copy of every part one delivery sends (no media read) — what the
    content gates validate: the finisher and the first comment go out too."""
    return [part_text(part) for part in effective_delivery_plan(db, post, conn, with_media=False)]


def reply_target(part, ids: list, first_target: Optional[str]) -> Optional[str]:
    """The platform id this part answers: the delivery's target for part 1,
    part 1 for a root reply (the comment), else the previous part."""
    if not ids:
        return first_target
    if getattr(part, "reply_to", REPLY_PREVIOUS) == REPLY_ROOT:
        return ids[0]
    return ids[-1]


def remaining_schedule(
    snapshot: Iterable[dict] | None, published_count: int, next_part_at: Optional[datetime]
) -> list[dict]:
    """The parts still to go and about when: ``[{"n", "kind", "at"}]``.

    The first waits for the cursor; each later one adds its own delay (a part
    with none follows straight after). ``at`` is ISO UTC, an estimate (the
    scanner runs every 30 s).
    """
    items = list(snapshot or [])[published_count:]
    if not items or next_part_at is None:
        return []
    out = []
    at = next_part_at
    for offset, item in enumerate(items):
        if offset:
            at = at + timedelta(seconds=int(item.get("delay_seconds") or 0))
        out.append({
            "n": published_count + offset + 1,
            "kind": item.get("kind") or KIND_THREAD,
            "at": at.isoformat(),
        })
    return out


__all__ = [
    "COMMENT_OVERRIDE_KEY",
    "KIND_COMMENT",
    "KIND_FINISHER",
    "KIND_THREAD",
    "PlannedPart",
    "REPLY_PREVIOUS",
    "REPLY_ROOT",
    "comment_text",
    "delivery_texts",
    "effective_delivery_plan",
    "load_prefs",
    "network_settings_for",
    "part_extras",
    "part_from_item",
    "plan_from_snapshot",
    "plan_to_snapshot",
    "remaining_schedule",
    "reply_target",
]
