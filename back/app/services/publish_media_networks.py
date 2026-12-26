"""Bluesky's, LinkedIn's and TikTok's media rules, the per-file caps, and
what kind each media issue code is (:data:`FILE_ISSUE_CODES`).

Split out of ``publish_media_preflight`` (its file cap); that module re-exports
both and is still where every caller reads them. Every message stays inside an
``HTTPException(detail=…)`` literal: ``tests/unit/contract/test_server_strings.py``
scans that shape.
"""

from collections.abc import Sequence

from fastapi import HTTPException, status

from app.models.post_media import PostMedia
from app.services.bluesky.publish import MAX_VIDEO_BYTES
from app.services.networks.base import duration_label, size_label
from app.services.networks.bluesky import PROVIDER as BLUESKY
from app.services.networks.linkedin import PROVIDER as LINKEDIN
from app.services.post_delivery_validation import Issue, issue_from_http

#: The codes the part collectors (each provider's ``part_media_issues`` and
#: :func:`file_limit_issues`) emit, by what fixes them. A FILE code is the file
#: itself breaking a limit (type, bytes, length, shape, frame rate): only a new
#: file passes, so a refusal says make one (``posts/media_url_rules``,
#: ``media_file_unfit``). A SET code is the part's count or mix: room in the
#: part, or another part, takes the file (``media_free_part``).
#: ``tests/unit/services/test_media_issue_kinds.py`` fails on a collector code
#: in neither set.
FILE_ISSUE_CODES = frozenset({
    "unsupported_image_type", "unsupported_video_type", "image_too_large", "image_too_small",
    "image_aspect_ratio", "video_too_large", "video_too_long", "video_too_short",
    "video_frame_rate", "video_aspect_ratio", "video_dimensions",
    "audio_not_supported", "unsupported_audio_type", "audio_too_large",
})
SET_ISSUE_CODES = frozenset({
    "too_many_media", "too_many_images", "too_many_videos", "mixed_media", "gif_not_combinable",
    "unsupported_media_set", "reel_needs_one_video", "carousel_needs_more_media", "carousel_image_sizes",
    "post_type_media", "media_required", "too_many_audio", "audio_not_alone",
})

#: The codes of audio's own rule (:func:`audio_issues`).
AUDIO_ISSUE_CODES = frozenset({
    "audio_not_supported", "too_many_audio", "audio_not_alone", "unsupported_audio_type", "audio_too_large",
})


def file_issues_only(issues) -> bool:
    """Every issue is about the file itself (:data:`FILE_ISSUE_CODES`)."""
    return bool(issues) and all(issue.code in FILE_ISSUE_CODES for issue in issues)


def file_limit_issues(platform, items, field, post_type=None):
    from app.services.networks.registry import PROVIDERS, attachment_limits

    provider = PROVIDERS.get(platform)
    if provider is None:
        return []
    limits = attachment_limits(provider)
    issues = audio_issues(provider, items, field, limits)
    label = f"{provider.label} {post_type.label}" if post_type else provider.label
    for item in items:
        if item.media_type == "audio":
            continue  # judged by audio_issues
        video = item.media_type == "video"
        limit = limits["max_video_bytes" if video else "max_image_bytes"]
        if getattr(item, "mime_type", None) == "image/gif" and limits["max_gif_bytes"]:
            limit = limits["max_gif_bytes"]
        if video and post_type and post_type.max_video_bytes:
            limit = min(limit, post_type.max_video_bytes)
        if limit and (getattr(item, "file_size", 0) or 0) > limit:
            issues.append(Issue(field, "video_too_large" if video else "image_too_large",
                                f"{label} accepts files up to {size_label(limit)}.", fields={"platform": platform, "max_bytes": limit}))
        seconds = (post_type.max_video_seconds if post_type else None) or limits["max_video_seconds"]
        if video and seconds and (getattr(item, "duration_seconds", 0) or 0) > seconds:
            issues.append(Issue(field, "video_too_long", f"{label} accepts videos up to {duration_label(seconds)}.",
                                fields={"platform": platform, "max_seconds": seconds}))
    return issues


#: How the audio types read in a refusal, in the order a list names them.
_AUDIO_FORMAT_NAMES = (
    ("MP3", {"audio/mpeg", "audio/mp3"}), ("M4A", {"audio/mp4", "audio/x-m4a", "audio/m4a"}),
    ("WAV", {"audio/wav", "audio/x-wav", "audio/wave", "audio/vnd.wave"}), ("OGG", {"audio/ogg"}),
    ("Opus", {"audio/opus"}),
)


def _either(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} or {names[-1]}"


def audio_issues(provider, items, field, limits=None):
    """Audio's rule for one part on ``provider``'s network (``MediaRules.max_audios``,
    ``audio_mimes``, ``max_audio_bytes``): a network without audio refuses it
    (``audio_not_supported``, naming the networks that take it), more than its count
    (``too_many_audio``), an audio beside any other file (``audio_not_alone``), a type
    it does not take (``unsupported_audio_type``), a file past its size (``audio_too_large``)."""
    from app.services.networks.registry import PROVIDERS, attachment_limits, audio_platforms

    audios = [item for item in items if getattr(item, "media_type", None) == "audio"]
    if not audios:
        return []
    limits = limits or attachment_limits(provider)
    rules, label, fields = provider.media, provider.label, {"platform": provider.platform}
    if rules.max_audios <= 0:
        takers = ", ".join(PROVIDERS[name].label for name in audio_platforms())
        return [Issue(field, "audio_not_supported", f"{label} does not take audio files. Audio goes to: {takers}.",
                      fields=fields)]
    issues = []
    if len(audios) > rules.max_audios:
        issues.append(Issue(field, "too_many_audio",
                            f"{label} takes {rules.max_audios} audio file{'s' if rules.max_audios > 1 else ''} a post.",
                            fields={**fields, "max_audios": rules.max_audios}))
    if len(items) > len(audios):
        issues.append(Issue(field, "audio_not_alone", f"{label} takes an audio file alone in its post.", fields=fields))
    if rules.audio_mimes is not None and any(item.mime_type not in rules.audio_mimes for item in audios):
        names = [name for name, mimes in _AUDIO_FORMAT_NAMES if mimes & rules.audio_mimes]
        issues.append(Issue(field, "unsupported_audio_type", f"{label} takes {_either(names)} audio.",
                            fields={**fields, "audio_types": sorted(rules.audio_mimes)}))
    cap = limits.get("max_audio_bytes")
    if cap and any((getattr(item, "file_size", 0) or 0) > cap for item in audios):
        issues.append(Issue(field, "audio_too_large", f"{label} accepts audio files up to {size_label(cap)}.",
                            fields={**fields, "max_bytes": cap}))
    return issues


def require_sendable_audio(db, *, platform, user_id, post_id, media_ids) -> None:
    """The send-time half of :func:`audio_issues`, for every part a delivery sends
    (``publish/delivery.py``): the part's files as the connector will load them
    (``media_ids``, else the post's when ``post_id`` lends them), refused before
    the connector sees an audio its network does not take — a delivery queued by
    a path that skipped the preflight, or a file attached since. Terminal
    (``client_error``): the same send fails the same way."""
    from app.services.networks.registry import PROVIDERS
    from app.services.publish_failure_codes import CLIENT_ERROR, with_failure_code

    provider = PROVIDERS.get(platform)
    # An explicit empty list is a text-only part; None lends the post's files.
    if provider is None or media_ids == [] or (media_ids is None and post_id is None):
        return
    query = db.query(PostMedia.media_type, PostMedia.mime_type, PostMedia.file_size).filter(
        PostMedia.user_id == user_id, PostMedia.status == "uploaded",
    )
    if media_ids:
        query = query.filter(PostMedia.id.in_(media_ids))
    else:
        query = query.filter(PostMedia.post_id == post_id, PostMedia.unplaced.is_(False))
    rows = query.all()
    issues = audio_issues(provider, rows, "media") if any(row.media_type == "audio" for row in rows) else []
    if issues:
        raise with_failure_code(issues[0].as_http(), CLIENT_ERROR)


#: A frame rate is an average: half a frame of slack each side keeps a 59.94 or
#: 60.3 fps phone video in (as Threads' and Instagram's checks).
_FRAME_RATE_SLACK = 0.5


def tiktok_video_spec_codes(item):
    """Which of TikTok's video limits (``networks/tiktok``) this attachment
    breaks, by issue code. A fact the upload did not record passes."""
    from app.services.networks import tiktok as tt

    if item.media_type != "video":
        return []
    codes = []
    rate = getattr(item, "frame_rate", None)
    if rate is not None and not (tt.MIN_FRAME_RATE - _FRAME_RATE_SLACK <= rate <= tt.MAX_FRAME_RATE + _FRAME_RATE_SLACK):
        codes.append("video_frame_rate")
    sides = [side for side in (getattr(item, "width", None), getattr(item, "height", None)) if side is not None]
    if any(not tt.MIN_VIDEO_SIDE <= side <= tt.MAX_VIDEO_SIDE for side in sides):
        codes.append("video_dimensions")
    return codes


def collect_tiktok_media_issues(items, *, field="media", post_type=None):
    from app.services.networks import tiktok as tt
    from app.services.networks.tiktok import PROVIDER

    rules = PROVIDER.media
    videos = [item for item in items if item.media_type == "video"]
    images = [item for item in items if item.media_type != "video"]
    issues = []
    if not items or len(videos) > rules.max_videos or len(images) > rules.max_images or (images and videos):
        issues.append(Issue(field, "unsupported_media_set", PROVIDER.media_rule_line(), fields={"platform": PROVIDER.platform}))
    if (post_type == "video" and images) or (post_type == "photo" and videos):
        issues.append(Issue(field, "post_type_media", f"TikTok {post_type} requires matching media.", fields={"platform": PROVIDER.platform}))
    if any(item.mime_type not in rules.image_mimes for item in images):
        issues.append(Issue(field, "unsupported_image_type", "TikTok accepts JPEG, PNG and WebP photos.", fields={"platform": PROVIDER.platform}))
    spec = {code for item in videos for code in tiktok_video_spec_codes(item)}
    if "video_frame_rate" in spec:
        issues.append(Issue(field, "video_frame_rate",
                            f"TikTok needs videos at {tt.MIN_FRAME_RATE}-{tt.MAX_FRAME_RATE} frames per second",
                            fields={"platform": PROVIDER.platform, "min_frame_rate": tt.MIN_FRAME_RATE,
                                    "max_frame_rate": tt.MAX_FRAME_RATE}))
    if "video_dimensions" in spec:
        issues.append(Issue(field, "video_dimensions",
                            f"TikTok needs videos {tt.MIN_VIDEO_SIDE}-{tt.MAX_VIDEO_SIDE} px wide and tall",
                            fields={"platform": PROVIDER.platform, "min_side": tt.MIN_VIDEO_SIDE,
                                    "max_side": tt.MAX_VIDEO_SIDE}))
    return issues


#: The audiences TikTok takes branded content for (its Content Sharing Guidelines).
TIKTOK_BRANDED_AUDIENCES = frozenset({"PUBLIC_TO_EVERYONE", "MUTUAL_FOLLOW_FRIENDS"})


def collect_tiktok_post_issues(post, connection, destination_media):
    from app.services.networks.tiktok import PROVIDER
    from app.services.publish.remembered import overlay
    from app.services.publish_media_meta import post_type_of
    from app.services.publish_media_pinterest import missing_choice_issues

    items = destination_media[0] if destination_media else []
    kind = items[0].media_type if items else None
    post_type = post_type_of(post, connection.id, PROVIDER, item_count=len(items), media_kind=kind)
    issues = collect_tiktok_media_issues(items, post_type=post_type)
    entry = overlay(post, connection, (getattr(post, "per_connection_settings", None) or {}).get(str(connection.id)))
    direct = entry.get("post_mode", "DIRECT_POST") == "DIRECT_POST"
    fields = {"platform": PROVIDER.platform}
    if ("video.publish" if direct else "video.upload") not in (getattr(connection, "granted_scopes", None) or "").split():
        issues.append(Issue("connection_id", "tiktok_publish_scope_missing",
                            "Reconnect TikTok and allow Postory to post to it.", http_status=409, fields=fields))
    issues += missing_choice_issues(PROVIDER, post, connection, post_type=post_type)
    if direct and entry.get("brand_content_toggle") and (audience := entry.get("privacy_level")) \
            and audience not in TIKTOK_BRANDED_AUDIENCES:
        issues.append(Issue("settings.privacy_level", "branded_content_private",
                            "TikTok takes branded content only for Everyone or Friends. Choose one of them.",
                            fields=fields))
    return issues


def _collect_bluesky_media_issues(
    items: Sequence[PostMedia], suffix: str, field: str
) -> list[Issue]:
    issues: list[Issue] = []
    rules = BLUESKY.media
    images, videos = rules.max_images, rules.max_videos
    video_count = sum(item.media_type == "video" for item in items)
    image_count = len(items) - video_count
    mixed = image_count and video_count and not rules.mix_images_and_video
    if image_count > images or video_count > videos or mixed:
        issues.append(
            issue_from_http(
                field,
                "unsupported_media_set",
                HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"Bluesky supports up to {images} images or {videos} video, "
                        f"not mixed media{suffix}"
                    ),
                ),
            )
        )
    if any(
        item.media_type == "video" and item.file_size > MAX_VIDEO_BYTES
        for item in items
    ):
        issues.append(
            issue_from_http(
                field,
                "video_too_large",
                HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"Bluesky doesn't accept videos over {size_label(MAX_VIDEO_BYTES)}. "
                        "Remove the video or deselect your Bluesky account "
                        "to continue."
                    ),
                ),
            )
        )
    return issues


def collect_linkedin_media_issues(
    items: Sequence[PostMedia], *, field: str = "media"
) -> list[Issue]:
    """LinkedIn Personal: up to 20 images or one video per post, never mixed
    (``networks/linkedin``); an image in a format the Images API refuses (WebP)
    would fail the upload."""
    issues: list[Issue] = []
    rules = LINKEDIN.media
    video_count = sum(item.media_type == "video" for item in items)
    image_count = len(items) - video_count
    if image_count > rules.max_images or video_count > rules.max_videos or (image_count and video_count):
        issues.append(
            issue_from_http(
                field,
                "unsupported_media_set",
                HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"LinkedIn supports up to {rules.max_images} images or "
                        f"{rules.max_videos} video, not mixed media"
                    ),
                ),
            )
        )
    if any(item.media_type != "video" and item.mime_type not in LINKEDIN.media.image_mimes for item in items):
        issues.append(
            issue_from_http(
                field,
                "unsupported_image_type",
                HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="LinkedIn accepts JPEG, PNG and GIF images only",
                ),
            )
        )
    return issues
