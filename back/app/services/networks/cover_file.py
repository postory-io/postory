"""A video's cover the user picks from their media library: the settings field whose schema widget is
``cover`` (``thumbnail_media_id``) — a YouTube video's thumbnail, an Instagram reel's cover
and a video's on Pinterest, Facebook, LinkedIn, Telegram and Mastodon. One account's alone,
never the post's shared media, so no other network gets it.

The file is one of the user's live library images of a type its network takes, no larger than it takes
(:func:`cover_mimes`, the provider's ``max_image_bytes``): checked at save (chat, MCP, API), in the
preflight (:func:`video_cover_issues`, every network) and again at upload, by :func:`cover_asset` and
:func:`cover_problem`.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

#: The settings field that names the cover, on every network that has one.
COVER_KEY = "thumbnail_media_id"
#: Where a cover issue points: the account's cover setting.
COVER_FIELD = f"settings.{COVER_KEY}"

_TYPE_WORDS = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WebP"}
#: A network that takes any image (``media.image_mimes`` None) takes these as a cover.
_STILL_IMAGES = frozenset(_TYPE_WORDS)


def cover_mimes(platform: str) -> frozenset[str]:
    """The image types ``platform`` takes as a cover: its own cover types, else its images', never a GIF (a
    cover is a still)."""
    from app.services.networks.registry import PROVIDERS

    media = PROVIDERS[platform].media
    return frozenset(m for m in (media.cover_mimes or media.image_mimes or _STILL_IMAGES) if m != "image/gif")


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


def _types(mimes) -> str:
    order = list(_TYPE_WORDS)
    ranked = sorted(mimes, key=lambda m: (order.index(m) if m in order else len(order), m))
    words = [_TYPE_WORDS.get(m, m) for m in ranked]
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} or {words[-1]}"


def cover_words(platform: str) -> dict[str, str]:
    """``{network, types, mb}``: how a refusal names ``platform``'s cover rule."""
    from app.services.networks.registry import PROVIDERS

    provider = PROVIDERS[platform]
    return {"network": provider.label, "types": _types(cover_mimes(platform)),
            "mb": str(int(provider.media.max_image_bytes or 0) // (1024 * 1024))}


def cover_problem(asset: Any, platform: str) -> tuple[str, str] | None:
    """Why ``asset`` (:func:`cover_asset`'s answer) cannot be ``platform``'s cover, as
    ``(code, message)``; None when it can."""
    from app.services.networks.registry import PROVIDERS

    media, rule = PROVIDERS[platform].media, cover_words(platform)
    if asset is None:
        return "cover_unavailable", "The {network} cover is no longer in your media library. Pick another or remove it.".format(**rule)
    if asset.media_type != "image" or asset.mime_type not in cover_mimes(platform):
        return "cover_unsupported_type", "A {network} cover must be a {types} image.".format(**rule)
    limit = int(media.max_image_bytes or 0)
    if limit and int(asset.file_size or 0) > limit:
        return "cover_too_large", "A {network} cover takes up to {mb} MB.".format(**rule)
    return None


def cover_issues(post: Any, entry: dict, platform: str, fields: dict) -> list:
    """The cover setting's file checked as the upload will read it. A post with
    no session (a sketch no database holds) is checked at upload only."""
    from sqlalchemy.orm import object_session
    from sqlalchemy.orm.exc import UnmappedInstanceError

    from app.services.post_delivery_validation import Issue

    asset_id = entry.get(COVER_KEY)
    if not asset_id:
        return []
    try:
        db = object_session(post)
    except UnmappedInstanceError:
        db = None
    if db is None:
        return []
    problem = cover_problem(cover_asset(db, getattr(post, "user_id", None), asset_id), platform)
    return [Issue(COVER_FIELD, problem[0], problem[1], fields=fields)] if problem else []


def video_cover_issues(provider: Any, post: Any, connection: Any, destination_media: list[list[Any]]) -> list:
    """The preflight of a delivery's cover setting, on every network that has one: checked where it applies
    (part 1 holds a video, its ``x-postory-requires`` hold), as the upload will read it."""
    props = provider.settings_schema().get("properties") or {}
    if (props.get(COVER_KEY) or {}).get("x-postory-widget") != "cover":
        return []
    first = destination_media[0] if destination_media else []
    if not any(getattr(item, "media_type", None) == "video" for item in first):
        return []
    entry = (getattr(post, "per_connection_settings", None) or {}).get(str(connection.id))
    entry = entry if isinstance(entry, dict) else {}
    post_type = provider.effective_post_type(entry.get("post_type"), len(first), first[0].media_type)
    if not provider.setting_applies(COVER_KEY, entry, post_type):
        return []
    return cover_issues(post, entry, provider.platform, {"platform": provider.platform})
