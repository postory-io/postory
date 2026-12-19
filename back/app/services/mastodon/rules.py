"""What a Mastodon delivery must keep, judged before it is scheduled
by its registered provider.

Each part (a status of the reply chain) holds at most the server's own
characters (``configuration.statuses.max_characters``, stored at connect;
500 when the server named none) and its attachments: up to the server's
``max_media_attachments`` (4 by default) images, or one video, GIF or audio alone —
Mastodon makes a GIF a looping video, and a video never shares a status
(docs.joinmastodon.org/methods/statuses/#create, ``media_ids``).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.services.post_delivery_validation import Issue


def media_cap(connection: Any) -> int:
    """Attachments one status takes on this account's server."""
    from app.services.mastodon.api import meta
    from app.services.networks.mastodon import PROVIDER

    stored = meta(connection).get("max_media_attachments") if getattr(connection, "platform_auth_meta", None) else None
    return stored if isinstance(stored, int) and stored > 0 else PROVIDER.media.max_items_per_part


def _alone(item: Any) -> bool:
    return item.media_type in ("video", "audio") or getattr(item, "mime_type", None) == "image/gif"


def collect_mastodon_media_issues(items: Sequence[Any], *, field: str, max_items: int | None = None) -> list[Issue]:
    cap = media_cap(None) if max_items is None else max_items
    issues = []
    if len(items) > cap:
        issues.append(Issue(field, "too_many_media",
                            f"Your Mastodon server takes up to {cap} attachments a post.",
                            fields={"platform": "mastodon", "max_items": cap}))
    if len(items) > 1 and any(_alone(item) for item in items):
        issues.append(Issue(field, "mixed_media", "A Mastodon post takes images, or one video, GIF or audio file alone.",
                            fields={"platform": "mastodon"}))
    return issues
