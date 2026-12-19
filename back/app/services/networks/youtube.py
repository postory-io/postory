"""YouTube: a video uploaded to the user's channel.

Public since 2026-11-30, when Google verified the "Postory YouTube" Cloud
project's scopes. One
connection per channel: ``platform_user_id`` is the channel id (``UC…``), its
handle the channel's ``@handle``, its name the channel's title
(``connectors/youtube.py``).

One kind of post, the Video: exactly one video; its cover (``thumbnails.set``)
is the ``thumbnail_media_id`` setting, a JPEG or PNG library file of this
account's alone. A JPEG or PNG photo beside the video in the
post's media is still taken as the cover when no setting names one (posts
made before it, so the media rules keep one photo); YouTube makes it a Short itself (a
vertical or square video up to 3 minutes), the API has no flag for it. Its
text is the video's description (5,000 characters here; 5,000 bytes and no
``<``/``>`` are held at preflight); the title (≤ 100), who sees it and "made
for kids" are settings the user picks (``YouTubeSettings``). No parts and no
first comment.

Publishing is a resumable upload over several publish runs
(``async_delivery``; ``connectors/youtube_publish.py``). YouTube lists a
video in Studio ("Processing will begin shortly") as soon as the upload
session is made, before any byte (proven 2026-11-25: G9yNdohB7vM, l7uHgt4vn9o,
SLZX_MnfYPA), and our scopes cannot delete it. So a session is a commitment: a
cancel before it stops the delivery cleanly, after it is only recorded and the
upload runs to its end; a retried delivery finishes the video or session it
already has instead of uploading it twice (the ``AsyncTransfer`` hooks below).

What it does not do yet, and why: delete and edit a live video need the wider
``youtube`` scope (the connect asks only ``youtube.upload`` and
``youtube.readonly``, decision 2), so both stay unsupported.
"""

from __future__ import annotations

import re
import time

from app.services.networks.base import (
    GB,
    MB,
    Capabilities,
    MediaRules,
    NetworkProvider,
    PostType,
    TextRules,
)
from app.services.networks.settings_models import YouTubeSettings

#: A video id as YouTube issues it (11 URL-safe characters).
_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")


class YouTubeProvider(NetworkProvider):
    platform = "youtube"
    app_settings = ("youtube_client_id", "youtube_client_secret")
    label = "YouTube"
    order = 65
    preview_layout = "media_first"
    caption_optional_with_media = True
    async_delivery = True
    limited_use = True
    text = TextRules(counting="code_points", limit=5000)
    media = MediaRules(
        max_items_per_part=2, max_images=1, max_videos=1, max_gifs=0, mix_images_and_video=True,
        # thumbnails.set: "image/jpeg, image/png", up to 50 MB (revision history 2026-09-14);
        # videos.insert: up to 256 GB and 12 hours (support.google.com/youtube/answer/71673).
        image_mimes=frozenset({"image/jpeg", "image/png"}), max_image_bytes=50 * MB,
        max_video_bytes=256 * GB, max_video_seconds=12 * 3600,
    )
    #: The same video uploaded at an interval is YouTube's "repetitive content", and burns the daily quota.
    capabilities = Capabilities(repeat="unsupported")
    settings_model = YouTubeSettings
    handle_pattern = r"[A-Za-z0-9._-]{3,30}"
    web_hosts = frozenset({"www.youtube.com", "youtube.com", "m.youtube.com", "youtu.be"})
    post_views = False  # Postory reads no video's views (limited use, privacy §14k)

    def post_url(self, post_id: str) -> str | None:
        return f"https://www.youtube.com/watch?v={post_id}" if post_id and _VIDEO_ID.fullmatch(post_id) else None

    def post_types(self) -> tuple[PostType, ...]:
        return (PostType(id="video", label="Video", media_required=True, media_kinds=("video", "image"),
                         max_items=self.media.max_items_per_part, min_items=1, comments=False,
                         title_field="title", required_kind="video"),)

    def media_rule_line(self) -> str:
        return "YouTube: one video; for a cover, set thumbnail_media_id to a JPEG or PNG library file's id."

    def part_media_issues(self, items, suffix, *, field, max_items=None):
        from app.services.publish_media_youtube import collect_youtube_media_issues

        return collect_youtube_media_issues(items, field=field)

    def post_media_issues(self, post, connection, destination_media):
        from app.services.publish_media_youtube import collect_youtube_post_issues

        return collect_youtube_post_issues(post, connection, destination_media)

    async def publish_part(self, db, req):
        # Imported at call time: tests patch the connector by string.
        from app.services.connectors.youtube_publish import publish_video

        return await publish_video(db, req, self.delivery_settings(db, req))

    # The AsyncTransfer hooks (``networks/transfer.py``) over ``youtube_state``.
    def transfer_committed(self, checkpoint):
        """An upload session was made (``started_at``): YouTube already lists its
        video, so a cancel can no longer abandon it — only before the session."""
        return bool(checkpoint.get("started_at") or checkpoint.get("session_uri")
                    or checkpoint.get("video_id") or checkpoint.get("final_sent"))

    def rearm_checkpoint(self, checkpoint):
        """A retry finishes what YouTube already holds: the video made, else its
        session (resumed where YouTube says; a session gone starts a new one and
        counts the copy left in Studio). Nothing made yet: it starts afresh."""
        if checkpoint.get("video_id"):
            keep, phase = ("video_id", "size", "uploaded_at", "thumbnail", "note", "started_at",
                           "unfinished_copies"), "processing"
        elif checkpoint.get("started_at") or checkpoint.get("session_uri"):
            keep, phase = ("session_uri", "size", "offset", "final_sent", "started_at",
                           "unfinished_copies"), "uploading"
        else:
            return None
        return {**{k: checkpoint[k] for k in keep if k in checkpoint}, "phase": phase}

    def transfer_stage(self, checkpoint):
        if checkpoint.get("phase") == "complete":
            return None
        if checkpoint.get("wait") and float(checkpoint.get("wait_until") or 0) > time.time():
            return checkpoint["wait"]
        return "processing" if checkpoint.get("video_id") else "uploading"


PROVIDER = YouTubeProvider()
