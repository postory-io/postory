"""Pinterest's rules on one delivery as addressable issues (``publish_media_preflight``).

A Pin is 1-5 images (a carousel of 2+ images of one size) or one video of
4 s to 15 min (the file limits themselves: ``file_limit_issues``), on a board
the user picked: a setting with no default left empty is an issue here, so a
Pin without its board is refused at Schedule, not at send time. A fact the
upload did not record (a size, a length) skips its check.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.services.networks.pinterest import CAROUSEL_MIN_ITEMS, MIN_VIDEO_SECONDS
from app.services.networks.pinterest import PROVIDER as PINTEREST
from app.services.networks.settings_models import NO_DEFAULT
from app.services.post_delivery_validation import Issue


def collect_pinterest_media_issues(items: Sequence[Any], *, field: str = "media") -> list[Issue]:
    rules = PINTEREST.media
    platform = {"platform": PINTEREST.platform}
    videos = [item for item in items if item.media_type == "video"]
    images = [item for item in items if item.media_type != "video"]
    issues: list[Issue] = []
    if not items:
        issues.append(Issue(field, "media_required", "A Pin needs 1-5 images or one video.", fields=platform))
        return issues
    if len(videos) > rules.max_videos or len(images) > rules.max_images or (images and videos):
        issues.append(Issue(field, "unsupported_media_set", PINTEREST.media_rule_line(), fields=platform))
    if any(item.mime_type not in rules.image_mimes for item in images):
        issues.append(Issue(field, "unsupported_image_type", "Pinterest accepts JPEG, PNG and WebP images.",
                            fields=platform))
    sizes = {(item.width, item.height) for item in images
             if getattr(item, "width", None) and getattr(item, "height", None)}
    if len(images) >= CAROUSEL_MIN_ITEMS and len(sizes) > 1:
        issues.append(Issue(field, "carousel_image_sizes", "A carousel Pin's images must all be the same size.",
                            fields=platform))
    if any(0 < (getattr(item, "duration_seconds", None) or 0) < MIN_VIDEO_SECONDS for item in videos):
        issues.append(Issue(field, "video_too_short", f"Pinterest takes videos of {MIN_VIDEO_SECONDS} seconds or longer.",
                            fields={**platform, "min_seconds": MIN_VIDEO_SECONDS}))
    return issues


def _chosen(value: Any) -> bool:
    """A pick was made: anything but missing, None or blank — ``False`` is a
    choice ("not made for kids"), never an empty one."""
    return value is not None and not (isinstance(value, str) and not value.strip())


def missing_choice_issues(provider, post: Any, connection: Any, *, post_type: str = "") -> list[Issue]:
    """Each setting the user must pick (``x-postory-no-default``) still empty
    on ``post`` for ``connection``, where it applies (``x-postory-requires``) and the
    account has no last choice of it (``publish/remembered``): what the composer
    lists as an issue, held on the server too."""
    from app.services.publish.remembered import overlay

    entry = overlay(post, connection, (getattr(post, "per_connection_settings", None) or {}).get(str(connection.id)))
    properties = provider.settings_schema().get("properties") or {}
    return [
        Issue(f"settings.{name}", "setting_required", f"Choose a {provider.label} {name.removesuffix('_id').replace('_', ' ')} for this post.",
              fields={"platform": provider.platform, "field": name})
        for name, spec in properties.items()
        if spec.get(NO_DEFAULT) and not _chosen(entry.get(name)) and provider.setting_applies(name, entry, post_type)
    ]


def collect_pinterest_post_issues(post: Any, connection: Any, destination_media: list) -> list[Issue]:
    items = destination_media[0] if destination_media else []
    return collect_pinterest_media_issues(items) + missing_choice_issues(PINTEREST, post, connection)
