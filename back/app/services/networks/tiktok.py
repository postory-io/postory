"""TikTok's Content Posting and Display APIs.

Public since 2026-12-22, when TikTok approved the app (App Review) after its Direct Post
audit: an audited app posts to any audience the creator's account allows."""
from app.config import settings
from app.services.networks.base import GB, MB, Capabilities, MediaRules, NetworkProvider, PostType, TextRules
from app.services.networks.settings_models import TikTokSettings

#: The same guide's video spec: "Minimum of 23 FPS", "Maximum of 60 FPS";
#: "Minimum of 360 pixels for both height and width", "Maximum of 4096 pixels"
#: (read 2026-11-22). TikTok refuses a breach only at publish
#: (``frame_rate_check_failed``), so preflight judges it before scheduling.
MIN_FRAME_RATE, MAX_FRAME_RATE = 23, 60
MIN_VIDEO_SIDE, MAX_VIDEO_SIDE = 360, 4096
#: The same guide's photo spec: JPEG or WebP, at most 1080p (short side, long side). Any
#: other photo a user attaches is converted as TikTok pulls it (``routes/tiktok_media``).
PHOTO_MIMES = frozenset({"image/jpeg", "image/webp"})
MAX_PHOTO_SIDES = (1080, 1920)


#: Who can view a post, in TikTok's own words, for a list of an account's choices.
PRIVACY_LABELS = {"PUBLIC_TO_EVERYONE": "Everyone", "MUTUAL_FOLLOW_FRIENDS": "Friends",
                  "FOLLOWER_OF_CREATOR": "Followers", "SELF_ONLY": "Only you"}


def privacy_choices(creator) -> list[dict]:
    """``creator_info``'s audiences this account may pick, as an account choice's options."""
    allowed = creator.get("privacy_level_options") or []
    return [{"value": value, "label": label, "detail": None} for value, label in PRIVACY_LABELS.items() if value in allowed]


class TikTokProvider(NetworkProvider):
    platform = "tiktok"
    caption_optional_with_media = True
    archive_media_expires = True
    archive_prune_by_date = True
    label = "TikTok"
    order = 60
    multi_image = "swipe"
    caption_hashtags = True
    #: A pulled transfer TikTok processes after init: polled every 30 s across runs.
    async_delivery = True
    preview_layout = "media_first"
    text = TextRules(counting="utf16", limit=2200)
    media = MediaRules(max_items_per_part=35, max_images=35, max_videos=1, max_gifs=0,
                       mix_images_and_video=False, image_mimes=frozenset({"image/jpeg", "image/png", "image/webp"}),
                       # Media transfer guide: 4 GB, "max duration 10 minutes" (developers.tiktok.com/
                       # doc/content-posting-api-media-transfer-guide, read 2026-11-22); a creator's own
                       # lower cap is read at post time (creator_info).
                       max_image_bytes=20 * MB, max_video_bytes=4 * GB, max_video_seconds=10 * 60)
    #: No repeat: TikTok treats the same post sent again as spam (``spam_risk``), and one refusal
    #: would pause the whole series for the other accounts too.
    capabilities = Capabilities(archive="available", analytics="available", repeat="unsupported")
    settings_model = TikTokSettings
    web_hosts = frozenset({"www.tiktok.com", "tiktok.com"})
    handle_pattern = r"[A-Za-z0-9._]{1,24}"
    post_author_path = r"^/@([^/]+)/(?:video|photo)/"
    media_origins = ("https://*.tiktokcdn.com", "https://*.tiktokcdn-us.com", "https://*.tiktokcdn-eu.com")

    @property
    def app_settings(self) -> tuple[str, ...]:
        mode = "tiktok_sandbox" if settings.tiktok_use_sandbox else "tiktok"
        return (f"{mode}_client_key", f"{mode}_client_secret")

    def capability_state(self, account, name):
        if account is not None and name in {"analytics", "archive"}:
            scopes = set((getattr(account, "granted_scopes", None) or "").split())
            required = {"video.list"} if name == "archive" else {"video.list", "user.info.stats"}
            if not scopes.intersection(required):
                return "needs_reconnect"
        return super().capability_state(account, name)

    def post_types(self):
        return (PostType("video", "Video", True, ("video",), 1, min_items=1, comments=False, frame="vertical"),
                PostType("photo", "Photo", True, ("image",), self.media.max_images, min_items=1, comments=False))

    def auto_post_type(self, item_count):
        return "photo" if item_count > 1 else "video"

    def part_media_issues(self, items, suffix, *, field, max_items=None):
        from app.services.publish_media_networks import collect_tiktok_media_issues

        return collect_tiktok_media_issues(items, field=field)

    def post_media_issues(self, post, connection, destination_media):
        from app.services.publish_media_networks import collect_tiktok_post_issues

        return collect_tiktok_post_issues(post, connection, destination_media)

    def media_rule_line(self):
        return f"TikTok: one video, or 1–{self.media.max_images} JPEG, PNG or WebP photos."

    def rearm_checkpoint(self, checkpoint):
        """A retry of a transfer TikTok failed, or whose start got no answer (its owner was
        told to look on TikTok first), starts a new one; any other is followed on."""
        return None if checkpoint.get("phase") in {"failed", "starting"} else checkpoint

    async def account_choices(self, db, account, field):
        """Who can view a post, as this account allows it now (``creator_info``)."""
        from app.services.connectors.tiktok import creator_info

        if field != "privacy_level":
            return await super().account_choices(db, account, field)
        return privacy_choices(await creator_info(db, account))

    async def publish_part(self, db, req):
        from app.services.publish.tiktok_delivery import publish_part

        return await publish_part(db, req, self.delivery_settings(db, req))


PROVIDER = TikTokProvider()
