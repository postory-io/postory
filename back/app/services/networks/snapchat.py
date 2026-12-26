"""Snapchat: a video or photo on the user's Public Profile (the Public Profile API).

In preview (``release``) until Snap allowlists our app: the API is "currently
allowlist only", so admins and app reviewers alone see it. One connection per
Public Profile: ``platform_user_id`` is the profile's id, its handle the Snapchat
username it is hosted on.

Three kinds of post, each one file (developers.snap.com/marketing-api/Public-Profile-API/
ProfileAssetManagement, read 2026-12-25):

- Spotlight: one MP4 of 5-300 seconds with a description of up to 160
  characters, an optional link and its language (``locale``, required by the API);
- Story: one photo or MP4 on the public story, for a day up to a week, an
  optional link. It shows no text of ours;
- Saved Story: one photo or MP4 kept on the profile under a title (45 characters).

A link needs a vertical 9:16 video (16:9 passes: phones store vertical video so).

Publishing runs over several publish runs (``async_delivery``;
``connectors/snapchat_publish.py``): the file goes up encrypted in parts, then one
request posts it. Until that request a cancel ends the delivery cleanly: an
unposted upload expires at Snap by itself in 24 hours.

What it does not do, and why:

- Delete a Story: the API returns no id for one and has no call to delete it.
- Archive and analytics: not read yet (the API has both, for the account's owner).
- Later parts and a first comment: a snap has neither.
"""

from __future__ import annotations

from typing import Any

from app.services.networks.base import (
    GB,
    MB,
    CapState,
    Capabilities,
    MediaRules,
    NetworkProvider,
    PartRequest,
    PostType,
    TextRules,
)
from app.services.networks.deletion import account_delete_state
from app.services.networks.settings_models import SnapchatSettings

MIN_VIDEO_SECONDS, MAX_VIDEO_SECONDS = 5, 300
#: "Larger photos are rejected with MEDIA_INVALID."
MAX_PHOTO_WIDTH, MAX_PHOTO_HEIGHT = 4320, 7680
VIDEO_MIMES = frozenset({"video/mp4"})
#: A stored post id's prefix, for the two kinds whose id is no Spotlight's: a
#: Story (its upload's id: the API gives a Story none) and a Saved Story.
STORY_PREFIX, SAVED_PREFIX = "story:", "saved:"


class SnapchatProvider(NetworkProvider):
    platform = "snapchat"
    app_settings = ("snapchat_client_id", "snapchat_client_secret")
    label = "Snapchat"
    release = "preview"
    #: Studio writes for it only once Snap opens it to all (no writing-only entry).
    preview_writing = False
    order = 75
    preview_layout = "media_first"
    caption_optional_with_media = True
    async_delivery = True
    caption_hashtags = True
    text = TextRules(counting="code_points", limit=160)
    media = MediaRules(
        max_items_per_part=1, max_images=1, max_videos=1, max_gifs=0, mix_images_and_video=False,
        image_mimes=frozenset({"image/jpeg", "image/png"}), max_image_bytes=20 * MB,
        max_video_bytes=1 * GB, max_video_seconds=MAX_VIDEO_SECONDS,
    )
    capabilities = Capabilities(delete="available")
    settings_model = SnapchatSettings
    handle_pattern = r"[A-Za-z0-9._-]{3,30}"
    web_hosts = frozenset({"www.snapchat.com", "snapchat.com"})
    post_views = False

    def post_url(self, post_id: str) -> str | None:
        """A Spotlight's page; a Story and a Saved Story have none of their own."""
        if not post_id or post_id.startswith((STORY_PREFIX, SAVED_PREFIX)):
            return None
        return f"https://www.snapchat.com/spotlight/{post_id}"

    def post_types(self) -> tuple[PostType, ...]:
        shared = {"media_required": True, "max_items": 1, "min_items": 1, "comments": False, "frame": "vertical"}
        return (
            PostType(id="spotlight", label="Spotlight", media_kinds=("video",), **shared),
            PostType(id="story", label="Story", media_kinds=("image", "video"), caption=False, **shared),
            PostType(id="saved_story", label="Saved Story", media_kinds=("image", "video"), caption=False,
                     title_field="title", **shared),
        )

    def media_rule_line(self) -> str:
        return "Snapchat: one MP4 video of 5 seconds to 5 minutes, or one photo in a Story or Saved Story."

    def part_media_issues(self, items, suffix, *, field, max_items=None):
        from app.services.publish_media_snapchat import collect_snapchat_media_issues

        return super().part_media_issues(items, suffix, field=field, max_items=max_items) + (
            collect_snapchat_media_issues(items, field=field))

    def post_media_issues(self, post, connection, destination_media):
        from app.services.publish_media_snapchat import collect_snapchat_post_issues

        return super().post_media_issues(post, connection, destination_media) + (
            collect_snapchat_post_issues(post, connection, destination_media))

    def capability_state(self, account: Any, name: str) -> CapState:
        state = super().capability_state(account, name)
        if name == "delete":
            return account_delete_state(state, account)
        return state

    async def publish_part(self, db: Any, req: PartRequest) -> dict:
        # Imported at call time: tests patch the connector by string.
        from app.services.connectors.snapchat_publish import publish_snap

        return await publish_snap(db, req, self.delivery_settings(db, req))

    def takes_delete(self, platform_post_id: str) -> bool:
        return not platform_post_id.startswith(STORY_PREFIX)

    async def delete_post(self, db: Any, account: Any, platform_post_id: str, *, is_first: bool = False) -> str:
        from app.services.connectors.snapchat_publish import delete_snap

        return await delete_snap(db, account, platform_post_id)

    # The AsyncTransfer hooks (``networks/transfer.py``) over ``snapchat_state``.
    def transfer_committed(self, checkpoint):
        """The request that posts it was sent: it may be public. An upload alone is not."""
        return bool(checkpoint.get("sent_at"))

    def rearm_checkpoint(self, checkpoint):
        """A retry keeps a post Snapchat made; anything before it starts afresh
        (an upload expires, and an unanswered send is retried only by its owner)."""
        if not checkpoint.get("post_id"):
            return None
        return {k: checkpoint[k] for k in ("post_id", "sent_at", "permalink") if k in checkpoint} | {"phase": "reviewing"}

    def transfer_stage(self, checkpoint):
        phase = checkpoint.get("phase")
        if not phase or phase == "complete":
            return None
        return "processing" if checkpoint.get("sent_at") else "uploading"


PROVIDER = SnapchatProvider()
