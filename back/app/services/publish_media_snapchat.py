"""Snapchat's rules on one delivery as addressable issues (``publish_media_preflight``).

The catalog's rules (one file, its kind for the kind of post, the size and the length
cap) are every network's; here is what only Snapchat asks: an MP4 of 5 seconds or
longer, a photo of up to 4320 x 7680, a vertical video under a link, a Saved Story's
title. A fact the upload did not record (a size, a length) skips its check.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.services.networks.snapchat import MAX_PHOTO_HEIGHT, MAX_PHOTO_WIDTH, MIN_VIDEO_SECONDS, PROVIDER, VIDEO_MIMES
from app.services.post_delivery_validation import Issue

_PLATFORM = {"platform": PROVIDER.platform}
#: 9:16, or 16:9 (a phone's vertical video, stored turned), with rounding slack.
_LINK_RATIOS, _RATIO_SLACK = (9 / 16, 16 / 9), 0.02


def _size(item: Any) -> tuple[int, int] | None:
    width, height = getattr(item, "width", None), getattr(item, "height", None)
    return (width, height) if width and height else None


def collect_snapchat_media_issues(items: Sequence[Any], *, field: str = "media") -> list[Issue]:
    issues: list[Issue] = []
    videos = [item for item in items if item.media_type == "video"]
    if any(item.mime_type and item.mime_type not in VIDEO_MIMES for item in videos):
        issues.append(Issue(field, "unsupported_video_type", "Snapchat takes MP4 videos.", fields=_PLATFORM))
    if any(0 < (getattr(item, "duration_seconds", None) or 0) < MIN_VIDEO_SECONDS for item in videos):
        issues.append(Issue(field, "video_too_short", f"Snapchat takes videos of {MIN_VIDEO_SECONDS} seconds or longer.",
                            fields={**_PLATFORM, "min_seconds": MIN_VIDEO_SECONDS}))
    for item in items:
        size = _size(item) if item.media_type == "image" else None
        if size and (size[0] > MAX_PHOTO_WIDTH or size[1] > MAX_PHOTO_HEIGHT):
            issues.append(Issue(field, "image_too_large",
                                f"Snapchat takes photos up to {MAX_PHOTO_WIDTH} x {MAX_PHOTO_HEIGHT} pixels.",
                                fields={**_PLATFORM, "max_width": MAX_PHOTO_WIDTH, "max_height": MAX_PHOTO_HEIGHT}))
    return issues


def collect_snapchat_post_issues(post: Any, connection: Any, destination_media: list[list[Any]]) -> list[Issue]:
    items = destination_media[0] if destination_media else []
    entry = (getattr(post, "per_connection_settings", None) or {}).get(str(connection.id)) or {}
    entry = entry if isinstance(entry, dict) else {}
    kind = PROVIDER.effective_post_type(entry.get("post_type"), len(items), items[0].media_type if items else None)
    issues: list[Issue] = []
    if kind == "saved_story" and not str(entry.get("title") or "").strip():
        issues.append(Issue("settings.title", "setting_required", "Give this Snapchat Saved Story a title.",
                            fields={**_PLATFORM, "field": "title"}))
    if kind != "saved_story" and entry.get("link"):
        for item in items:
            size = _size(item) if item.media_type == "video" else None
            if size and all(abs(size[0] / size[1] - ratio) > _RATIO_SLACK * ratio for ratio in _LINK_RATIOS):
                issues.append(Issue("media", "video_aspect_ratio", "A Snapchat video with a link must be vertical (9:16).",
                                    fields=_PLATFORM))
    return issues
