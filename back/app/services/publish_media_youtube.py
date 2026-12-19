"""YouTube's preflight: one video, its cover, and the video's words.

One collector for the whole delivery on the YouTube provider, run before
durable rows are made, so a video YouTube would refuse never waits in the
calendar. The media set is the catalog's (the Video post type takes one video
and one photo, ``required_kind`` video: a photo alone is no post — the
composer reads the same fields). The cover is the account's
``thumbnail_media_id`` setting: one of the user's live library
files, a JPEG or PNG up to 50 MB (:func:`cover_asset`, :func:`cover_problem`,
read again at upload). A photo beside the video in the post's media is still
taken as the cover where no setting names one (posts made before it), JPEG or
PNG up to 50 MB too (the size itself is ``file_limit_issues``'). The description (the post's text) is
at most 5,000 bytes, and it and the title take no ``<`` or ``>`` (YouTube's
``invalidDescription`` / ``invalidTitle``). The title, who sees it and "made
for kids" must be picked (``missing_choice_issues``; ``False`` is a pick).
A long video on a channel without verification is known only at upload
(``connectors/youtube_publish``).
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.services.networks.validation import NetworkValidation
from app.services.post_delivery_validation import Issue

#: YouTube's description limit is in bytes (UTF-8), not characters.
DESCRIPTION_MAX_BYTES = 5000
#: Where a cover issue points: the account's cover setting.
COVER_FIELD = "settings.thumbnail_media_id"


def cover_asset(db: Any, user_id: Any, asset_id: Any) -> Any:
    """The user's live library file the cover setting names; None when it is
    another user's, deleted, not uploaded yet, or no file at all."""
    from app.models.media_asset import MediaAsset

    try:
        wanted = asset_id if isinstance(asset_id, UUID) else UUID(str(asset_id))
    except ValueError:
        return None
    return db.query(MediaAsset).filter(
        MediaAsset.id == wanted, MediaAsset.user_id == user_id,
        MediaAsset.deleted_at.is_(None), MediaAsset.status == "uploaded",
    ).first()


def cover_problem(asset: Any) -> tuple[str, str] | None:
    """Why ``asset`` (:func:`cover_asset`'s answer) cannot be the cover, as
    ``(code, message)``; None when it can (``thumbnails.set``: JPEG or PNG, ≤ 50 MB)."""
    from app.services.networks.youtube import PROVIDER

    if asset is None:
        return "cover_unavailable", "The YouTube cover is no longer in your media library. Pick another or remove it."
    if asset.media_type != "image" or asset.mime_type not in PROVIDER.media.image_mimes:
        return "cover_unsupported_type", "A YouTube cover must be a JPEG or PNG image."
    if int(asset.file_size or 0) > int(PROVIDER.media.max_image_bytes or 0):
        return "cover_too_large", "A YouTube cover takes up to 50 MB."
    return None


def _cover_issues(post: Any, entry: dict, fields: dict) -> list[Issue]:
    """The cover setting's file checked as the upload will read it. A post with
    no session (a sketch no database holds) is checked at upload only."""
    from sqlalchemy.orm import object_session
    from sqlalchemy.orm.exc import UnmappedInstanceError

    asset_id = entry.get("thumbnail_media_id")
    if not asset_id:
        return []
    try:
        db = object_session(post)
    except UnmappedInstanceError:
        db = None
    if db is None:
        return []
    problem = cover_problem(cover_asset(db, getattr(post, "user_id", None), asset_id))
    return [Issue(COVER_FIELD, problem[0], problem[1], fields=fields)] if problem else []


def collect_youtube_media_issues(items: list[Any], *, field: str = "media") -> list[Issue]:
    """One part's set (also each media-by-URL step: a cover may come first, so a
    photo without its video is the whole delivery's issue, not a part's)."""
    from app.services.networks.youtube import PROVIDER

    fields = {"platform": PROVIDER.platform}
    videos = [item for item in items if item.media_type == "video"]
    photos = [item for item in items if item.media_type != "video"]
    issues: list[Issue] = []
    if len(videos) > 1 or len(photos) > 1:
        issues.append(Issue(field, "unsupported_media_set", PROVIDER.media_rule_line(), fields=fields))
    if any(item.mime_type not in PROVIDER.media.image_mimes for item in photos):
        issues.append(Issue(field, "unsupported_image_type", "YouTube accepts JPEG and PNG cover photos.",
                            fields=fields))
    return issues


def collect_youtube_post_issues(post: Any, connection: Any, destination_media: list[list[Any]]) -> list[Issue]:
    from app.services.networks.settings_models import youtube_tags_length, YOUTUBE_TAGS_MAX
    from app.services.networks.youtube import PROVIDER
    from app.services.post_variants import effective_post_parts
    from app.services.publish_media_pinterest import missing_choice_issues

    fields = {"platform": PROVIDER.platform}
    # The catalog's rules (counts, kinds, media required, the video required) as every network's.
    issues = NetworkValidation.post_media_issues(PROVIDER, post, connection, destination_media)
    parts = effective_post_parts(post, connection)
    description = parts[0] if parts else ""
    if len(description.encode("utf-8")) > DESCRIPTION_MAX_BYTES:
        issues.append(Issue("content", "description_too_long",
                            f"A YouTube description takes up to {DESCRIPTION_MAX_BYTES:,} bytes.",
                            fields={**fields, "max_bytes": DESCRIPTION_MAX_BYTES}))
    if "<" in description or ">" in description:
        issues.append(Issue("content", "description_angle_brackets",
                            "A YouTube description can't contain < or >.", fields=fields))
    entry = ((getattr(post, "per_connection_settings", None) or {}).get(str(connection.id)) or {})
    entry = entry if isinstance(entry, dict) else {}
    title = entry.get("title")
    if isinstance(title, str) and (len(title.strip()) > 100 or "<" in title or ">" in title):
        issues.append(Issue("settings.title", "title_invalid",
                            "A YouTube title takes up to 100 characters, without < or >.", fields=fields))
    tags = entry.get("tags")
    if isinstance(tags, list) and youtube_tags_length([t for t in tags if isinstance(t, str)]) > YOUTUBE_TAGS_MAX:
        issues.append(Issue("settings.tags", "tags_too_long",
                            f"YouTube takes up to {YOUTUBE_TAGS_MAX} characters of tags.", fields=fields))
    return issues + _cover_issues(post, entry, fields) + missing_choice_issues(PROVIDER, post, connection)
