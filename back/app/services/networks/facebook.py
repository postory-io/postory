"""Facebook: Pages only — Meta gives no way to post to a personal profile since
2018. One connection
per Page the user picks; its "handle" is the Page's name.

Public since 2026-12-11, when Meta approved the app's Pages permissions (App
Review round 1).

A post is text with optional media: several photos (``/photos`` unpublished,
then ``/feed`` with ``attached_media``) or one video; a reel is one video. A
video's (a reel's too) cover is the ``thumbnail_media_id`` setting's picture.
63,206 characters (Facebook's post length limit). Later parts and the first
comment go out as comments under part 1 (``thread_mode="comment"``). Facebook
is the first network that edits a live post's text (``edit_published``).
The Graph calls: ``connectors/facebook_publish.py`` and ``facebook_graph.py``.
"""

from __future__ import annotations

from typing import Any

from app.services.networks.base import (
    GB,
    MB,
    CapState,
    Capabilities,
    CommentMediaRules,
    MediaRules,
    NetworkProvider,
    PartRequest,
    PostType,
    TextRules,
)
from app.services.networks.deletion import account_delete_state
from app.services.networks.settings_models import FacebookSettings, NetworkSettings

#: A reel's longest video (the Reels API).
REEL_MAX_VIDEO_SECONDS = 90

#: The Page permission each capability needs (plan "…" 5): a connection
#: whose granted scopes lack it must reconnect first.
_NEEDS_SCOPE = {
    "thread": "pages_manage_engagement",
    "first_comment": "pages_manage_engagement",
    "replies": "pages_manage_engagement",
    "delete": "pages_manage_posts",
    "edit_published": "pages_manage_posts",
}


class FacebookProvider(NetworkProvider):
    platform = "facebook"
    app_settings = ("meta_app_id", "meta_app_secret")
    caption_optional_with_media = True
    # Its media links are oe=-signed Meta CDN URLs (~4-5 days): every archive refresh rewrites them.
    archive_media_expires = True
    label = "Facebook"
    brand = "Facebook"
    order = 50
    multi_image = "swipe"
    thread_mode = "comment"
    # Counted as Studio has always counted it (characters, ``post_length``'s default).
    text = TextRules(counting="code_points", limit=63206)
    # Photos (JPEG or PNG) or one video, never both in one post. Page photos:
    # "Files can not exceed 10MB" (developers.facebook.com/docs/graph-api/
    # reference/page/photos/, read 2026-11-22); the upload cap still holds a
    # photo to 8 MB (``registry.attachment_limits``).
    media = MediaRules(
        max_items_per_part=10, max_images=10, max_videos=1, max_gifs=0,
        mix_images_and_video=False,
        image_mimes=frozenset({"image/jpeg", "image/png"}),
        max_image_bytes=10 * MB, max_video_bytes=10 * GB, max_video_seconds=240 * 60,
    )
    # A comment (part 2+, or a post answering a received comment) takes one
    # photo at most and no video (``connectors/facebook_publish``).
    comment_media = CommentMediaRules(max_images=1, max_videos=0)
    # Comments as parts, a first comment, delete and edit on Facebook; the
    # archive, replies and the numbers come with S6.
    capabilities = Capabilities(
        thread="available", first_comment="available", delete="available", edit_published="available",
        alt_text="not_available_yet",
        # The channel refresh reads posts, counts and comments; comments are answered.
        replies="available", archive="available", analytics="available",
    )
    settings_model = FacebookSettings
    handle_prefix = ""  # the "handle" is the Page's name
    web_hosts = frozenset({"facebook.com", "www.facebook.com", "m.facebook.com", "fb.com"})
    media_origins = ("https://*.fbcdn.net",)

    def post_types(self) -> tuple[PostType, ...]:
        m = self.media
        return (
            PostType(id="post", label="Post", media_required=False, media_kinds=("image", "video"),
                     max_items=m.max_items_per_part),
            # Reels API: "Duration: 3 to 90 seconds" (developers.facebook.com/docs/
            # video-api/guides/reels-publishing, read 2026-11-22).
            PostType(id="reel", label="Reel", media_required=True, media_kinds=("video",), max_items=1,
                     frame="vertical", max_video_seconds=REEL_MAX_VIDEO_SECONDS),
        )

    def part_media_issues(self, items, suffix, *, field, max_items=None):
        from app.services.publish_media_meta import collect_facebook_media_issues

        return collect_facebook_media_issues(items, suffix, field=field)

    def post_media_issues(self, post, connection, destination_media):
        from app.services.publish_media_meta import collect_facebook_post_issues

        return collect_facebook_post_issues(post, connection, destination_media)

    def media_rule_line(self) -> str:
        return (f"Facebook: up to {self.media.max_images} photos or one video per post, not mixed; "
                "a reel is one video.")

    def capability_state(self, account: Any, name: str) -> CapState:
        state = super().capability_state(account, name)
        if state != "available" or account is None:
            return state
        scope = _NEEDS_SCOPE.get(name)
        granted = getattr(account, "granted_scopes", None)
        if scope and granted and scope not in granted.split():
            return "needs_reconnect"
        if name in ("delete", "edit_published"):
            return account_delete_state(state, account)
        return state

    async def publish_part(self, db: Any, req: PartRequest) -> dict:
        # Imported at call time: tests patch the connector by string.
        from app.services.connectors.facebook_publish import publish_to_facebook

        settings = self.delivery_settings(db, req) if req.is_root else None
        return await publish_to_facebook(
            db=db, user_id=req.user_id, text=req.text, connection_id=req.connection_id,
            post_id=req.post_id if req.is_first else None,
            reply_to_id=req.reply_to,
            post_type=settings.post_type if settings is not None else "post",
            # Part 1's video alone takes the cover; the connector ignores it on a post with none.
            cover_media_id=settings.thumbnail_media_id if settings is not None else None,
            **req.media_kwargs(),
            **req.prepare_kwargs(),
        )

    async def delete_post(self, db: Any, account: Any, platform_post_id: str, *, is_first: bool = False) -> str:
        from app.services.connectors.facebook_graph import delete_from_facebook

        return await delete_from_facebook(db, account, platform_post_id)

    async def edit_post(
        self, db: Any, account: Any, platform_post_id: str, text: str, *, settings: NetworkSettings | None = None,
    ) -> None:
        from app.services.connectors.facebook_graph import edit_on_facebook

        await edit_on_facebook(db, account, platform_post_id, text)


PROVIDER = FacebookProvider()
