"""Media compatibility checks shared by every automatic publish path.

The platform connectors remain defensive at publish time, but validation also
runs before durable publish/schedule rows are created.  This keeps a batch
all-or-nothing and prevents a connector from silently dropping attachments.
Reminder schedules intentionally skip these checks because Postory does not
publish those posts on the user's behalf.

Same two-entry-point shape as ``post_delivery_validation``:
``collect_media_issues`` / ``collect_x_media_issues`` return every problem as an
addressable ``Issue``; ``validate_publish_media`` / ``validate_x_media_items``
raise the first one, which — because the collectors check in the old raising
order — is byte-identical to what those functions used to raise.

Every message stays inside an ``HTTPException(detail=…)`` literal on purpose:
``tests/unit/contract/test_server_strings.py`` AST-scans exactly that shape and
freezes the result, so moving the copy into an ``Issue(message=…)`` kwarg would
silently drop this whole surface out of the translate-the-app registry.
"""

from collections.abc import Iterable, Sequence
from types import SimpleNamespace
from typing import TYPE_CHECKING

from fastapi import HTTPException, status

from app.models.post_media import PostMedia
from app.services.networks.base import duration_label, size_label
from app.services.networks.threads import PROVIDER as THREADS
from app.services.networks.x import PROVIDER as X
from app.services.post_delivery_validation import Issue, issue_from_http
# Re-exported: the per-network collectors moved to their own module.
from app.services.publish_media_networks import (  # noqa: F401
    AUDIO_ISSUE_CODES,
    _collect_bluesky_media_issues,
    collect_linkedin_media_issues,
    collect_tiktok_post_issues,
    file_limit_issues,
)

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from app.models.post import Post
    from app.models.social_connection import SocialConnection


def _part_label(post: "Post", index: int) -> str:
    return f" in thread part {index + 1}" if getattr(post, "is_thread", False) else ""


def collect_x_media_issues(
    items: Sequence[PostMedia],
    suffix: str = "",
    *,
    field: str = "media",
) -> list[Issue]:
    """Every way this attachment set breaks X's one-entity rule.

    Postory stores ordinary images (including any GIF classified as an image)
    separately from videos.  Mixed image/video sets are rejected because X's
    API does not accept them as one Post entity.
    """
    issues: list[Issue] = []
    rules = X.media
    images, gifs, videos = rules.max_images, rules.max_gifs, rules.max_videos
    video_count = sum(item.media_type == "video" for item in items)
    gif_count = sum(
        item.media_type != "video" and item.mime_type == "image/gif"
        for item in items
    )
    image_count = len(items) - video_count - gif_count
    if video_count > videos:
        issues.append(
            issue_from_http(
                field,
                "too_many_videos",
                HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"X supports at most {videos} video{suffix}",
                ),
            )
        )
    if gif_count > gifs or (gif_count and (image_count or video_count)):
        issues.append(
            issue_from_http(
                field,
                "gif_not_combinable",
                HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"X supports up to {images} images, {gifs} GIF, or {videos} video{suffix}",
                ),
            )
        )
    if video_count and image_count:
        issues.append(
            issue_from_http(
                field,
                "mixed_media",
                HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"X supports up to {images} images, {gifs} GIF, or {videos} video, "
                        f"not mixed media{suffix}"
                    ),
                ),
            )
        )
    if image_count > images:
        issues.append(
            issue_from_http(
                field,
                "too_many_images",
                HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"X supports at most {images} images{suffix}",
                ),
            )
        )
    return issues


#: Threads' media rules (Meta's publishing API): one item is an image or a
#: video post, 2-20 a carousel (``connectors/threads_publish.py``). The counts,
#: types, sizes and duration are the provider's (``networks/threads.py``). The
#: duration comes from the upload's moov (``services/media_video.py``); a row
#: without it (unreadable file, confirmed before 2026-11-13) skips that check.
#: No width or frame-rate limit, though Meta's spec says 1920 px and 23-60 fps:
#: Threads takes 2784 to 7680 px and 10 to 240 fps and fits them itself
#: (measured against Threads itself).
THREADS_MAX_MEDIA = THREADS.media.max_items_per_part
THREADS_IMAGE_MIMES = THREADS.media.image_mimes
THREADS_MAX_IMAGE_BYTES = THREADS.media.max_image_bytes
THREADS_MAX_VIDEO_BYTES = THREADS.media.max_video_bytes
THREADS_MAX_VIDEO_SECONDS = THREADS.media.max_video_seconds


def collect_threads_media_issues(
    items: Sequence[PostMedia], suffix: str = "", *, field: str = "media"
) -> list[Issue]:
    """Every way this attachment set breaks Threads' media rules."""
    issues: list[Issue] = []
    if len(items) > THREADS_MAX_MEDIA:
        issues.append(
            issue_from_http(
                field,
                "too_many_media",
                HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Threads supports at most {THREADS_MAX_MEDIA} media items per post{suffix}",
                ),
            )
        )
    images = [item for item in items if item.media_type != "video"]
    if any(item.mime_type not in THREADS_IMAGE_MIMES for item in images):
        issues.append(
            issue_from_http(
                field,
                "unsupported_image_type",
                HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Threads accepts JPEG and PNG images only{suffix}",
                ),
            )
        )
    if any((item.file_size or 0) > THREADS_MAX_IMAGE_BYTES for item in images):
        issues.append(
            issue_from_http(
                field,
                "image_too_large",
                HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Threads doesn't accept images over {size_label(THREADS_MAX_IMAGE_BYTES)}{suffix}",
                ),
            )
        )
    if any(
        item.media_type == "video" and (item.file_size or 0) > THREADS_MAX_VIDEO_BYTES
        for item in items
    ):
        issues.append(
            issue_from_http(
                field,
                "video_too_large",
                HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Threads doesn't accept videos over {size_label(THREADS_MAX_VIDEO_BYTES)}{suffix}",
                ),
            )
        )
    if any(
        item.media_type == "video" and (getattr(item, "duration_seconds", None) or 0) > THREADS_MAX_VIDEO_SECONDS
        for item in items
    ):
        issues.append(
            issue_from_http(
                field,
                "video_too_long",
                HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Threads doesn't accept videos longer than {duration_label(THREADS_MAX_VIDEO_SECONDS)}{suffix}",
                ),
            )
        )
    return issues


def validate_x_media_items(items: Sequence[PostMedia], suffix: str = "") -> None:
    """Enforce X's entity rule: ``X.media``'s images, or one video/GIF."""
    issues = collect_x_media_issues(items, suffix)
    if issues:
        raise issues[0].as_http()


def uploaded_post_media(db: "Session", post: "Post") -> list[PostMedia]:
    """The rows the publisher actually sends, ordered as it sends them (never an
    ``unplaced`` one: it is on no part yet)."""
    return (
        db.query(PostMedia)
        .filter(
            PostMedia.post_id == post.id,
            PostMedia.user_id == post.user_id,
            PostMedia.status == "uploaded",
            PostMedia.unplaced.is_(False),
        )
        .order_by(PostMedia.position)
        .all()
    )


#: The status only the retention sweep writes on ``post_media``
#: (``media_cleanup.cleanup_expired_media``): the file is deleted from R2, the
#: row stays bound to its post and part. A user who removes an attachment
#: deletes its row (``media.delete_media``; the composer's Re-upload deletes the
#: expired row before it uploads the new file), so a row in this status is an
#: attachment the post still carries and can no longer send — never one the
#: user chose to drop. ``expires_at`` cannot tell the two apart (an uploaded row
#: past it may still be held by a schedule and sendable); the status can.
EXPIRED_MEDIA_STATUS = "removed"


def sendable_and_expired_media(
    db: "Session", post: "Post"
) -> tuple[list[PostMedia], list[PostMedia]]:
    """One read: the rows the publisher sends (as :func:`uploaded_post_media`)
    and the attachments whose file the retention sweep deleted."""
    rows = (
        db.query(PostMedia)
        .filter(
            PostMedia.post_id == post.id,
            PostMedia.user_id == post.user_id,
            PostMedia.status.in_(("uploaded", EXPIRED_MEDIA_STATUS)),
            PostMedia.unplaced.is_(False),
        )
        .order_by(PostMedia.position)
        .all()
    )
    return (
        [row for row in rows if row.status == "uploaded"],
        [row for row in rows if row.status == EXPIRED_MEDIA_STATUS],
    )


def collect_expired_media_issues(
    post: "Post",
    connections: Iterable["SocialConnection"],
    expired: Sequence[PostMedia],
) -> list[Issue]:
    """``media_unavailable`` when a destination sends a part whose file expired.

    The publisher sends ``uploaded`` rows only, so that part would go out
    without its image or video — a different post from the one the user made,
    with no error. It is refused instead, with the same
    words a snapshot naming a deleted file gets. Only the parts a destination
    sends count (its own version may be shorter than the post), and a Threads
    ghost post is text-only anyway. One issue at most: the fix is the same
    for every destination.
    """
    if not expired:
        return []
    from app.services.post_variants import effective_connection_settings, effective_post_parts
    from app.services.publish.media_selection import media_unavailable_error

    part_expired = media_by_part(post, expired)
    for connection in connections:
        if (
            connection.platform == "threads"
            and effective_connection_settings(post, connection.id)["is_ghost"]
        ):
            continue
        sent = part_expired[: len(effective_post_parts(post, connection))]
        for index, items in enumerate(sent):
            if items:
                field = f"media.parts[{index}]" if post.is_thread else "media"
                return [issue_from_http(field, "media_unavailable", media_unavailable_error())]
    return []


def require_unexpired_media(
    db: "Session",
    *,
    post_id,
    connection_id,
    platform: str,
    is_ghost: bool,
) -> None:
    """The send-time half of :func:`collect_expired_media_issues`.

    A delivery queued before the preflight refused expired files (or by a path
    that skips it) re-reads the current draft at send time and would publish
    the part text-only; this raises ``media_unavailable`` before part 1 goes.
    """
    from uuid import UUID

    from app.models.post import Post

    if post_id is None or (platform == "threads" and is_ghost):
        return
    post = db.get(Post, post_id if isinstance(post_id, UUID) else UUID(str(post_id)))
    if post is None:
        return
    connection = SimpleNamespace(id=connection_id, platform=platform)
    _sendable, expired = sendable_and_expired_media(db, post)
    if collect_expired_media_issues(post, [connection], expired):
        from app.services.publish.media_selection import media_unavailable_error

        raise media_unavailable_error()


def media_by_part(post: "Post", media: Sequence[PostMedia]) -> list[list[PostMedia]]:
    """Group a flat media list onto part 1 (``segment_id IS NULL``) and each segment.
    An ``unplaced`` row is on no part."""
    segments = sorted(getattr(post, "segments", None) or [], key=lambda s: s.position)
    return [
        [item for item in media if item.segment_id is None and not getattr(item, "unplaced", False)],
        *[
            [item for item in media if item.segment_id == segment.id]
            for segment in segments
        ],
    ]


def collect_media_issues(
    db: "Session",
    post: "Post",
    connections: Iterable["SocialConnection"],
    *,
    media: Sequence[PostMedia] | None = None,
) -> list[Issue]:
    """Every attachment set a target platform cannot publish intact.

    Only uploaded rows are considered because those are exactly the rows the
    publisher sends — except an attachment whose file expired, which comes
    first as ``media_unavailable`` (:func:`collect_expired_media_issues`).
    Limits are checked per thread part for X, Threads and Bluesky, matching the
    explicit ``media_ids`` passed by the workers.

    ``media`` is the uploaded rows a caller already loaded (``posts/validation.py``
    needs them for its expiry warnings); the rules check those. Either way one
    read here finds the expired attachments, and supplies the uploaded rows
    when ``media`` is omitted.

    Order matters: it is the order ``validate_publish_media`` used to raise in,
    so ``issues[0]`` is the exception that function used to raise.
    """
    connections = list(connections)
    sendable, expired = sendable_and_expired_media(db, post)
    issues: list[Issue] = collect_expired_media_issues(post, connections, expired)
    if media is None:
        media = sendable

    part_media = media_by_part(post, media)
    size_issues: list[Issue] = []

    for connection in connections:
        platform = connection.platform
        from app.services.post_variants import effective_post_parts

        effective_part_count = len(effective_post_parts(post, connection))
        destination_media = part_media[:effective_part_count]

        # Apply effective file limits to every destination, including legacy uploads.
        from app.services.networks.registry import PROVIDERS
        from app.services.publish_media_meta import post_type_of

        provider = PROVIDERS.get(platform)
        if provider is None:
            continue
        if any(destination_media):
            count = len(destination_media[0]) if destination_media else 0
            first_kind = destination_media[0][0].media_type if count else None
            selected = post_type_of(post, connection.id, provider, item_count=count, media_kind=first_kind)
            post_type = next((kind for kind in provider.post_types() if kind.id == selected), None)
            for index, items in enumerate(destination_media):
                found = file_limit_issues(platform, items, f"media.parts[{index}]", post_type if index == 0 else None)
                # Audio's own rule first: an audio-only post is refused for its audio.
                issues.extend(issue for issue in found if issue.code in AUDIO_ISSUE_CODES)
                size_issues.extend(issue for issue in found if issue.code not in AUDIO_ISSUE_CODES)

        # A network's collector judges the photos and videos; audio was judged above.
        without_audio = [[item for item in items if item.media_type != "audio"] for items in destination_media]
        issues.extend(provider.post_media_issues(post, connection, without_audio))
        from app.services.networks.cover_file import video_cover_issues

        issues.extend(video_cover_issues(provider, post, connection, without_audio))

    return issues + size_issues


def validate_publish_media(
    db: "Session",
    post: "Post",
    connections: Iterable["SocialConnection"],
) -> None:
    """Reject attachment sets that a target platform cannot publish intact."""
    issues = collect_media_issues(db, post, connections)
    if issues:
        raise issues[0].as_http()
