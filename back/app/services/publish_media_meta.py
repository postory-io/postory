"""Instagram's and Facebook's media rules as addressable issues.

The numbers are the providers' (``networks/instagram.py`` and its spec
constants, ``networks/facebook.py``'s ``MediaRules``). ``post_type`` is the
delivery's kind (``post`` | ``carousel`` | ``reel`` | ``story`` on Instagram,
``post`` | ``reel`` on Facebook: ``post_type_of``); None judges a file with no post type known
yet (a part's upload, ``posts/media_url_rules``) by what every type shares.

A fact the upload did not record (an image's size, a video's length or frame
rate) skips its check here; Instagram's photo shape is checked again at
delivery (``connectors/instagram_media``). Every message stays inside an
``HTTPException(detail=…)`` literal: ``tests/unit/contract/test_server_strings.py``
scans that shape.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from fastapi import HTTPException, status

from app.services.networks import instagram as ig
from app.services.networks.facebook import PROVIDER as FACEBOOK
from app.services.networks.instagram import PROVIDER as INSTAGRAM
from app.services.post_delivery_validation import Issue, issue_from_http


def post_type_of(post: Any, connection_id: Any, provider=INSTAGRAM, *, item_count: int = 0, media_kind: str | None = None) -> str:
    """The kind of post one delivery is: the account's ``post_type`` setting on
    ``post``, else (unset or unknown) what ``item_count`` items in part 1 make
    it (``effective_post_type``: Instagram's 2+ a carousel)."""
    entry = ((getattr(post, "per_connection_settings", None) or {}).get(str(connection_id)) or {})
    value = entry.get("post_type") if isinstance(entry, dict) else None
    return provider.effective_post_type(value, item_count, media_kind)


def _is_video(item) -> bool:
    return item.media_type == "video"


def _issue(field: str, code: str, exc: HTTPException) -> Issue:
    return issue_from_http(field, code, exc)


def collect_instagram_media_issues(
    items: Sequence[Any], suffix: str = "", *, field: str = "media", post_type: str | None = None,
) -> list[Issue]:
    """Every way this attachment set breaks Instagram's media rules."""
    rules = INSTAGRAM.media
    issues: list[Issue] = []
    videos = [item for item in items if _is_video(item)]
    images = [item for item in items if not _is_video(item)]
    story = post_type == "story"

    if len(items) > rules.max_items_per_part:
        issues.append(_issue(field, "too_many_media", HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Instagram supports at most 20 photos or videos in a carousel{suffix}",
        )))
    if post_type in ("post", "story") and len(items) > 1:
        issues.append(_issue(field, "too_many_media", HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"An Instagram post or story takes one photo or video; choose Carousel for more{suffix}",
        )))
    if post_type == "reel" and (len(items) != 1 or images):
        issues.append(_issue(field, "reel_needs_one_video", HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"An Instagram reel is exactly one video{suffix}",
        )))
    if post_type == "carousel" and 0 < len(items) < ig.CAROUSEL_MIN_ITEMS:
        issues.append(_issue(field, "carousel_needs_more_media", HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"An Instagram carousel needs 2 to 20 photos or videos{suffix}",
        )))
    if any(item.mime_type not in rules.image_mimes for item in images):
        issues.append(_issue(field, "unsupported_image_type", HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Instagram accepts JPEG, PNG and WebP photos only (PNG and WebP are sent as JPEG){suffix}",
        )))
    if any((item.file_size or 0) > rules.max_image_bytes for item in images):
        issues.append(_issue(field, "image_too_large", HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Instagram doesn't accept photos over 8 MB{suffix}",
        )))
    if post_type in ("post", "carousel") and any(
        not ig.aspect_ok((getattr(i, "width", None), getattr(i, "height", None)), ig.FEED_ASPECT_MIN, ig.FEED_ASPECT_MAX)
        for i in images
    ):
        issues.append(_issue(field, "image_aspect_ratio", HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Instagram feed photos must be between 4:5 (portrait) and 1.91:1 (landscape); "
                f"crop the photo or post it as a story{suffix}"
            ),
        )))
    issues.extend(_instagram_video_issues(videos, suffix, field, story=story, post_type=post_type))
    return issues


def _instagram_video_issues(videos: list, suffix: str, field: str, *, story: bool, post_type) -> list[Issue]:
    rules = INSTAGRAM.media
    issues: list[Issue] = []
    if not videos:
        return issues
    if any(item.mime_type not in ig.VIDEO_MIMES for item in videos):
        issues.append(_issue(field, "unsupported_video_type", HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Instagram accepts MP4 and MOV videos only{suffix}",
        )))
    max_bytes = ig.STORY_MAX_VIDEO_BYTES if story else rules.max_video_bytes
    if any((item.file_size or 0) > max_bytes for item in videos):
        if story:
            exc = HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Instagram doesn't accept story videos over 100 MB{suffix}",
            )
        else:
            exc = HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Instagram doesn't accept videos over 300 MB{suffix}",
            )
        issues.append(_issue(field, "video_too_large", exc))
    durations = [d for d in (getattr(item, "duration_seconds", None) for item in videos) if d is not None]
    max_seconds = ig.STORY_MAX_VIDEO_SECONDS if story else rules.max_video_seconds
    if any(d > max_seconds for d in durations):
        if story:
            exc = HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Instagram doesn't accept story videos longer than 60 seconds{suffix}",
            )
        else:
            exc = HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Instagram doesn't accept videos longer than 15 minutes{suffix}",
            )
        issues.append(_issue(field, "video_too_long", exc))
    if any(d < ig.MIN_VIDEO_SECONDS for d in durations):
        issues.append(_issue(field, "video_too_short", HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Instagram needs videos at least 3 seconds long{suffix}",
        )))
    low = ig.STORY_ASPECT_MIN if story else ig.REEL_ASPECT_MIN
    if post_type in ("reel", "story", "post") and any(
        not ig.aspect_ok((getattr(i, "width", None), getattr(i, "height", None)), low, ig.VIDEO_ASPECT_MAX)
        for i in videos
    ):
        issues.append(_issue(field, "video_aspect_ratio", HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Instagram can't take this video's shape; 9:16 (vertical) works best{suffix}",
        )))
    return issues


def collect_instagram_post_issues(post: Any, connection: Any, destination_media: list[list]) -> list[Issue]:
    """One Instagram delivery's media: part 1 is the post (media required), later
    parts are comments (text only); a story takes no comments. A post that
    answers a received comment is a comment itself: text only."""
    from app.services.post_plan import comment_text

    if getattr(post, "reply_to_platform_post_id", None):
        if any(destination_media):
            return [_issue("media", "comment_media", HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Instagram comments can't carry photos or videos",
            ))]
        return []
    first = destination_media[0] if destination_media else []
    post_type = post_type_of(post, connection.id, item_count=len(first))
    issues: list[Issue] = []
    if not first:
        issues.append(_issue("media", "media_required", HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Instagram needs a photo or a video",
        )))
    else:
        issues.extend(collect_instagram_media_issues(first, field="media.parts[0]", post_type=post_type))
    for index, items in enumerate(destination_media[1:], start=1):
        if items:
            issues.append(_issue(f"media.parts[{index}]", "comment_media", HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Instagram comments can't carry photos or videos",
            )))
            break
    if post_type == "story" and (len(destination_media) > 1 or comment_text(post, connection.id)):
        issues.append(_issue("parts", "story_no_comments", HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="An Instagram story takes no comments; remove the other parts and the first comment",
        )))
    return issues


def _mime_names(mimes) -> str:
    names = sorted(m.split("/", 1)[-1].upper() for m in mimes or ())
    return " and ".join([", ".join(names[:-1]), names[-1]]) if len(names) > 1 else "".join(names)


def collect_facebook_media_issues(
    items: Sequence[Any], suffix: str = "", *, field: str = "media", post_type: str | None = None,
) -> list[Issue]:
    """Every way this attachment set breaks a Facebook Page post's media rules."""
    rules = FACEBOOK.media
    issues: list[Issue] = []
    videos = [item for item in items if _is_video(item)]
    images = [item for item in items if not _is_video(item)]
    if len(images) > rules.max_images:
        issues.append(_issue(field, "too_many_media", HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Facebook supports at most {rules.max_images} photos per post{suffix}",
        )))
    if len(videos) > rules.max_videos:
        issues.append(_issue(field, "too_many_videos", HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Facebook supports one video per post{suffix}",
        )))
    if videos and images and not rules.mix_images_and_video:
        issues.append(_issue(field, "mixed_media", HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"A Facebook post takes photos or one video, not both{suffix}",
        )))
    if post_type == "reel" and (len(items) != 1 or images):
        issues.append(_issue(field, "reel_needs_one_video", HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"A Facebook reel is exactly one video{suffix}",
        )))
    if rules.image_mimes and any(item.mime_type not in rules.image_mimes for item in images):
        issues.append(_issue(field, "unsupported_image_type", HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Facebook accepts {_mime_names(rules.image_mimes)} photos only{suffix}",
        )))
    if rules.max_image_bytes and any((item.file_size or 0) > rules.max_image_bytes for item in images):
        issues.append(_issue(field, "image_too_large", HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Facebook doesn't accept photos over {rules.max_image_bytes // (1024 * 1024)} MB{suffix}",
        )))
    if rules.max_video_bytes and any((item.file_size or 0) > rules.max_video_bytes for item in videos):
        issues.append(_issue(field, "video_too_large", HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Facebook doesn't accept videos over {rules.max_video_bytes // (1024 ** 3)} GB{suffix}",
        )))
    if rules.max_video_seconds and any(
        (getattr(item, "duration_seconds", None) or 0) > rules.max_video_seconds for item in videos
    ):
        issues.append(_issue(field, "video_too_long", HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Facebook doesn't accept videos longer than {rules.max_video_seconds // 60} minutes{suffix}",
        )))
    return issues


def _facebook_comment_issues(destination_media: list[list], start: int) -> list[Issue]:
    """Each part from ``start`` on that a Facebook comment refuses, by its
    provider's ``comment_media`` (one photo at most, no video:
    ``connectors/facebook_publish``)."""
    rules = FACEBOOK.comment_media
    if rules is None:
        return []
    issues: list[Issue] = []
    for index, items in enumerate(destination_media[start:], start=start):
        videos = sum(1 for item in items if _is_video(item))
        if videos > rules.max_videos or len(items) - videos > rules.max_images:
            issues.append(_issue(f"media.parts[{index}]", "comment_media", HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="A Facebook comment takes one photo at most, and no video",
            )))
    return issues


def collect_facebook_post_issues(post: Any, connection: Any, destination_media: list[list]) -> list[Issue]:
    """One Facebook delivery's media: part 1 is the post, later parts are
    comments (one photo at most, no video). A post that answers a received
    comment is a comment itself."""
    if getattr(post, "reply_to_platform_post_id", None):
        return _facebook_comment_issues(destination_media, 0)
    first = destination_media[0] if destination_media else []
    post_type = post_type_of(post, connection.id, FACEBOOK, item_count=len(first))
    issues: list[Issue] = []
    if first:
        issues.extend(collect_facebook_media_issues(first, field="media.parts[0]", post_type=post_type))
    elif post_type == "reel":
        issues.append(_issue("media", "reel_needs_one_video", HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A Facebook reel is exactly one video",
        )))
    return issues + _facebook_comment_issues(destination_media, 1)


#: The networks whose post takes media with no words (a photo-only post, a story).
from app.services.networks.registry import PROVIDERS

MEDIA_WITHOUT_TEXT = frozenset(p.platform for p in PROVIDERS.values() if p.caption_optional_with_media)


def blank_root_allowed(post: Any, connection: Any) -> bool:
    """Whether this delivery's part 1 may carry no text: an Instagram or Facebook
    post (not a comment answering one) with media on part 1 — the uploaded rows
    the publisher sends (``post.media`` is part 1's)."""
    if getattr(connection, "platform", None) not in MEDIA_WITHOUT_TEXT:
        return False
    if getattr(post, "reply_to_platform_post_id", None):
        return False
    return any(getattr(item, "status", None) == "uploaded" for item in getattr(post, "media", None) or ())
