"""Instagram: professional accounts (Business or Creator), connected two ways
(Instagram Login or through a Facebook Page, ``platform_auth_meta.auth_variant``),
one network.

Public since 2026-12-11, when Meta approved the app's Instagram permissions
(App Review round 1). Publishing (S3): ``connectors/instagram_publish.py`` — a photo or video
post, a carousel, a reel, a story; later parts and the first comment as
comments under it (``thread_mode`` ``comment``). Delete: media only through
Facebook Login with ``instagram_manage_contents`` (``capability_state``).

Numbers against Meta's Content Publishing docs
(https://developers.facebook.com/docs/instagram-platform/content-publishing/):
a carousel takes up to 20 images, videos or a mix; JPEG is the only image
format (Postory converts PNG and WebP at delivery, S3); ``alt_text`` on image
posts only. Caption 2,200 characters and 30 hashtags (Meta's IG User Media
reference: https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media/).
"""

from __future__ import annotations

from typing import Any

from app.config import settings
from app.services.networks.base import (
    MB,
    Capabilities,
    CapState,
    MediaRules,
    NetworkProvider,
    PartRequest,
    PostType,
    TextRules,
)
from app.services.networks.deletion import account_delete_state
from app.services.networks.settings_models import InstagramSettings

#: Hashtags Instagram's API takes in one caption: what a publish is refused past.
MAX_HASHTAGS = 30
#: What to write for: Instagram's Help Center says "up to 5 tags on a post" (help.instagram.com/351460621611097,
#: read 2026-12-25). Not a refusal: captions with 7 to 15 tags sent through the API are live with every tag linked.
ADVISED_HASHTAGS = 5

# The media spec beyond ``MediaRules`` (Meta's IG User Media reference, read
# 2026-11-21), checked before publish by ``publish_media_meta`` and at delivery.
#: A feed photo (a post, a carousel item): 4:5 portrait to 1.91:1 landscape.
FEED_ASPECT_MIN = 4 / 5
FEED_ASPECT_MAX = 1.91
#: A reel's video 0.01:1 to 10:1, a story's 0.1:1 to 10:1 (9:16 recommended).
REEL_ASPECT_MIN, STORY_ASPECT_MIN, VIDEO_ASPECT_MAX = 0.01, 0.1, 10.0
CAROUSEL_MIN_ITEMS = 2
VIDEO_MIMES = frozenset({"video/mp4", "video/quicktime"})
MIN_VIDEO_SECONDS = 3
STORY_MAX_VIDEO_SECONDS = 60
STORY_MAX_VIDEO_BYTES = 100 * MB
# No width or frame-rate limit: the reference says at most 1920 px and 23-60 fps, but Instagram takes wider
# and slower or faster videos and fits them itself (unpublished Reel and Story containers
# of 2784 to 7680 px and 10 to 240 fps all answered FINISHED). Our refusal only stopped files it accepts.
#: Rounding slack on a ratio (a 1080x1350 photo is exactly 4:5).
_ASPECT_SLACK = 0.01

#: The permission a later part (a comment) needs, by way in.
_COMMENT_SCOPES = {"instagram_login": "instagram_business_manage_comments",
                   "facebook_login": "instagram_manage_comments",
                   "unified_login": "instagram_manage_comments"}
#: Deleting media: graph.facebook.com's ways only (Meta's IG Media reference).
_DELETE_SCOPE = "instagram_manage_contents"
#: The settings that mean something on a reel alone: dropped when the post type moves off it.
_REEL_ONLY = ("trial_reel", "thumbnail_media_id", "video_cover_timestamp_ms")


def aspect_ok(size: tuple[int, int], low: float, high: float) -> bool:
    """Whether ``(width, height)`` is inside ``low``..``high`` (width / height)."""
    width, height = size
    if not width or not height:
        return True
    ratio = width / height
    return low - _ASPECT_SLACK <= ratio <= high + _ASPECT_SLACK


class InstagramProvider(NetworkProvider):
    platform = "instagram"
    app_settings = ("instagram_app_id", "instagram_app_secret", "meta_app_id", "meta_app_secret", "instagram_config_id")
    caption_optional_with_media = True
    # Its media links are oe=-signed Meta CDN URLs (~4-5 days): every archive refresh rewrites them.
    archive_media_expires = True
    label = "Instagram"
    order = 45
    multi_image = "swipe"
    caption_hashtags = True
    # Part 2+ (and the first comment) go out as comments under the post.
    thread_mode = "comment"
    # The composer previews its media on top, the caption under it.
    preview_layout = "media_first"
    # Counted as Studio has always counted it (characters, ``post_length``'s default).
    text = TextRules(counting="code_points", limit=2200, max_hashtags=MAX_HASHTAGS)
    # 1 item is a post (or a reel / story), 2-20 a carousel. The full image and
    # video spec (aspect ratios, codecs) lives with its checks in S3's preflight.
    media = MediaRules(
        max_items_per_part=20, max_images=20, max_videos=20, max_gifs=0,
        mix_images_and_video=True,
        # What a user may attach: Meta takes JPEG only, S3 converts PNG and WebP at delivery.
        image_mimes=frozenset({"image/jpeg", "image/png", "image/webp"}),
        max_image_bytes=8 * MB, max_video_bytes=300 * MB, max_video_seconds=15 * 60,
        alt_text_max=1000,  # ``alt_text`` on an image container
    )
    # Comments as parts, the first comment and answers need the comments permission,
    # delete needs Facebook Login (``capability_state``); Instagram edits no caption
    # through the API (``edit_published``).
    capabilities = Capabilities(
        thread="available", first_comment="available", delete="available", alt_text="available",
        # The channel refresh reads posts, counts and comments; comments are answered.
        replies="available", archive="available", analytics="available",
    )
    settings_model = InstagramSettings
    handle_pattern = r"(?!\.)(?!.*\.\.)(?!.*\.$)[A-Za-z0-9._]{1,30}"
    web_hosts = frozenset({"instagram.com", "www.instagram.com"})
    # ``scontent-<pop>.cdninstagram.com`` and ``*.fbcdn.net``: the pop varies, a wildcard.
    media_origins = ("https://*.cdninstagram.com", "https://*.fbcdn.net")
    # ``/p/<code>/`` and ``/reel/<code>/`` name no author.
    post_author_path = None
    writing_notes = (f"Hashtags, if any: at most {ADVISED_HASHTAGS} per caption, Instagram's own limit. "
                     f"Up to {MAX_HASHTAGS} still publish when the creator asks for more.",)

    def auth_variants(self) -> dict[str, bool]:
        """Instagram Login by its own app, or, on a Meta app too new to have one, Unified Login by its
        configuration (``meta_oauth.instagram_login_way``). The Facebook way asks a permission list, which such
        a new app refuses ("Invalid Scopes"): it is offered beside an Instagram Login app alone."""
        from app.services.connectors.meta_oauth import instagram_login_way

        own_login = bool(settings.instagram_app_id and settings.instagram_app_secret)
        return {"instagram_login": instagram_login_way() is not None,
                "facebook_login": own_login and bool(settings.meta_app_id and settings.meta_app_secret)}

    def post_types(self) -> tuple[PostType, ...]:
        m = self.media
        feed = (FEED_ASPECT_MIN, FEED_ASPECT_MAX)
        return (
            PostType(id="post", label="Post", media_required=True, media_kinds=("image", "video"), max_items=1,
                     image_aspect=feed),
            PostType(id="carousel", label="Carousel", media_required=True, media_kinds=("image", "video"),
                     max_items=m.max_items_per_part, min_items=CAROUSEL_MIN_ITEMS, image_aspect=feed),
            PostType(id="reel", label="Reel", media_required=True, media_kinds=("video",), max_items=1,
                     frame="vertical"),
            PostType(id="story", label="Story", media_required=True, media_kinds=("image", "video"), max_items=1,
                     caption=False, comments=False, frame="vertical", max_video_bytes=STORY_MAX_VIDEO_BYTES,
                     max_video_seconds=STORY_MAX_VIDEO_SECONDS),
        )

    def stale_settings(self, update):
        """A change away from Reel ends the trial and the cover stored with it; a trial
        the same change names is refused instead (``InstagramSettings``)."""
        if "post_type" in update and update["post_type"] != "reel":
            return frozenset(k for k in _REEL_ONLY if k not in update)
        return frozenset()

    def auto_post_type(self, item_count: int) -> str:
        """Unchosen, the media decides: 2+ items in part 1 are a carousel (what
        ``list_accounts`` / ``get_platform_rules`` tell an AI app), else a post."""
        return "carousel" if item_count >= CAROUSEL_MIN_ITEMS else super().auto_post_type(item_count)

    def part_media_issues(self, items, suffix, *, field, max_items=None):
        from app.services.publish_media_meta import collect_instagram_media_issues

        return collect_instagram_media_issues(items, suffix, field=field)

    def post_media_issues(self, post, connection, destination_media):
        from app.services.publish_media_meta import collect_instagram_post_issues

        return collect_instagram_post_issues(post, connection, destination_media)

    def media_rule_line(self) -> str:
        return (f"Instagram: at least one image or video; up to {self.media.max_items_per_part} "
                "in a carousel; a reel is one video.")

    def capability_state(self, account: Any, name: str) -> CapState:
        state = super().capability_state(account, name)
        if account is None or state != "available":
            return state
        from app.services.connectors.instagram_graph import auth_variant, granted

        variant = auth_variant(account)
        if variant is None:  # a stand-in with no row: the platform's state
            return state
        if name in ("thread", "first_comment", "replies") and _COMMENT_SCOPES[variant] not in granted(account):
            return "needs_reconnect"
        if name == "delete":
            if variant == "instagram_login":
                return "unsupported"  # graph.instagram.com deletes no media
            if _DELETE_SCOPE not in granted(account):
                return "needs_reconnect"
            return account_delete_state(state, account)
        return state

    async def publish_part(self, db: Any, req: PartRequest) -> dict:
        # Imported at call time: tests and the e2e stubs patch the facade by string.
        from app.services.connectors import publish_to_instagram

        if req.is_first and req.reply_to:
            # An answer to a received comment: a reply under that comment.
            return await publish_to_instagram(
                **req.common(db), reply_to_id=req.reply_to, answers_comment=True,
                **req.prepare_kwargs(),
            )
        extra: dict = {}
        if req.is_first:
            settings = self.delivery_settings(db, req)
            # Unchosen (no ``post_type`` stored or frozen) stays None: the send
            # resolves it by its media (``effective_post_type``).
            chosen = settings.post_type if "post_type" in settings.model_fields_set else None
            extra = {"post_type": chosen, "collaborators": list(settings.collaborators),
                     "share_to_feed": settings.share_to_feed, "trial_reel": settings.trial_reel,
                     "cover_media_id": settings.thumbnail_media_id,
                     "cover_frame_ms": settings.video_cover_timestamp_ms}
        return await publish_to_instagram(
            **req.common(db),
            reply_to_id=None if req.is_first else req.reply_to,
            **req.media_kwargs(),
            **extra,
            **req.prepare_kwargs(),
        )

    async def delete_post(self, db: Any, account: Any, platform_post_id: str, *, is_first: bool = False) -> str:
        # Imported at call time: tests patch the connector by string.
        from app.services.connectors.instagram_delete import delete_from_instagram

        return await delete_from_instagram(db, account, platform_post_id, is_first=is_first)


PROVIDER = InstagramProvider()
