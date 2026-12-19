"""Google Business Profile's preflight: its one photo, and an event's or offer's facts.

One collector for the whole delivery on the Google Business Profile provider,
run before durable rows are made, so a post Google would refuse never waits in
the calendar: more than one attachment or a video, a photo that is not JPEG or
PNG or is under Google's minimum (10 KB, 250 px on the short side; the 5 MB cap
is ``file_limit_issues``'), and an event or offer missing its title or dates.
"""

from __future__ import annotations

from typing import Any

from app.services.post_delivery_validation import Issue


def collect_google_business_media_issues(items: list[Any], *, field: str = "media") -> list[Issue]:
    from app.services.networks.google_business import MIN_PHOTO_BYTES, MIN_PHOTO_SIDE, PROVIDER

    fields = {"platform": PROVIDER.platform}
    issues: list[Issue] = []
    if len(items) > 1 or any(item.media_type == "video" for item in items):
        issues.append(Issue(field, "unsupported_media_set", PROVIDER.media_rule_line(), fields=fields))
    photos = [item for item in items if item.media_type != "video"]
    if any(item.mime_type not in PROVIDER.media.image_mimes for item in photos):
        issues.append(Issue(field, "unsupported_image_type", "Google Business Profile accepts JPEG and PNG photos.",
                            fields=fields))
    small = [item for item in photos
             if 0 < (item.file_size or 0) < MIN_PHOTO_BYTES
             or any(side is not None and side < MIN_PHOTO_SIDE
                    for side in (getattr(item, "width", None), getattr(item, "height", None)))]
    if small:
        issues.append(Issue(field, "image_too_small",
                            f"Google Business Profile needs photos of at least 10 KB and {MIN_PHOTO_SIDE} px "
                            "on each side.",
                            fields={**fields, "min_bytes": MIN_PHOTO_BYTES, "min_side": MIN_PHOTO_SIDE}))
    return issues


def collect_google_business_post_issues(post: Any, connection: Any, destination_media: list[list[Any]]) -> list[Issue]:
    from app.services.connectors.google_business import SETTINGS_PROBLEM_TEXT, settings_problem
    from app.services.networks.google_business import PROVIDER
    from app.services.networks.settings_models import NetworkSettingsInvalid

    issues = collect_google_business_media_issues(destination_media[0] if destination_media else [])
    entry = ((getattr(post, "per_connection_settings", None) or {}).get(str(connection.id)) or {})
    values = {key: entry[key] for key in PROVIDER.setting_keys() if isinstance(entry, dict) and key in entry}
    try:
        options = PROVIDER.validate_settings(values)
    except NetworkSettingsInvalid:
        return issues  # saved past the model: the send falls back to defaults (``stored_settings``)
    problem = settings_problem(options)
    if problem:
        issues.append(Issue("settings", problem, SETTINGS_PROBLEM_TEXT[problem],
                            fields={"platform": PROVIDER.platform}))
    return issues
