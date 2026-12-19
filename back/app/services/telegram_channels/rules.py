"""What a Telegram delivery must keep, judged before it is scheduled
by its registered provider.

Each part (a message of the reply chain) carries up to 10 photos and videos —
an album (``sendMediaGroup``: 2-10 items, photos and videos may mix) — or one
GIF alone: Telegram sends a GIF as an animation, which no album takes — or one
MP3 or M4A alone (``sendAudio``: an album takes audio only with audio). File
sizes, and audio's own rule, are ``file_limit_issues``'.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.services.post_delivery_validation import Issue


def collect_telegram_media_issues(items: Sequence[Any], *, field: str = "media") -> list[Issue]:
    """One message's attachments (a draft's URL media, ``posts/media_url_rules``)."""
    from app.services.networks.telegram import PROVIDER

    cap = PROVIDER.media.max_items_per_part
    issues: list[Issue] = []
    if len(items) > cap:
        issues.append(Issue(field, "too_many_media", f"A Telegram post takes up to {cap} photos and videos.",
                            fields={"platform": "telegram", "max_items": cap}))
    if len(items) > 1 and any(getattr(item, "mime_type", None) == "image/gif" for item in items):
        issues.append(Issue(field, "gif_not_combinable", "A Telegram post takes a GIF alone.",
                            fields={"platform": "telegram"}))
    if len(items) > 1 and any(getattr(item, "media_type", None) == "audio" for item in items):
        issues.append(Issue(field, "audio_not_alone", "Telegram takes an audio file alone in its post.",
                            fields={"platform": "telegram"}))
    return issues
