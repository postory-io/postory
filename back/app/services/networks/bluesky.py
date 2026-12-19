"""Bluesky: graphemes, 300 per post; up to 4 images or 1 video (300 MB, 10 minutes), never mixed."""

from __future__ import annotations

from typing import Any

from app.services.networks.base import (
    Capabilities,
    CapState,
    MediaRules,
    NetworkProvider,
    PartRequest,
    TextRules,
)
from app.services.networks.deletion import account_delete_state
from app.services.networks.settings_models import BlueskySettings


class BlueskyProvider(NetworkProvider):
    platform = "bluesky"
    archive_prune_by_date = True
    label = "Bluesky"
    order = 30
    multi_image = "wide_grid"
    thread_mode = "thread"
    formatting = "unicode"
    text = TextRules(counting="graphemes", limit=300)
    media = MediaRules(
        max_items_per_part=4, max_images=4, max_videos=1, max_gifs=0,
        mix_images_and_video=False,
        # The lexicon's ``app.bsky.embed.video`` maxSize (300,000,000 bytes, ISO
        # MB) and the official app's VIDEO_MAX_DURATION_MS (10 minutes), read
        # 2026-11-22: atproto lexicons/app/bsky/embed/video.json, social-app
        # src/lib/constants.ts. Images stay 4 (publish downsizes each to 1 MB).
        max_video_bytes=300_000_000, max_video_seconds=10 * 60,
        alt_text_max=2000,  # each image's ``alt`` (the Bluesky app's cap)
    )
    capabilities = Capabilities(
        thread="available", reply_control="available", delete="available", alt_text="available",
        mention_search="available",
        first_comment="available", part_delay="available", finisher="available",
        replies="available", archive="available", analytics="available",
        auto_plug_reply="available", auto_plug_repost="available",
    )
    settings_model = BlueskySettings
    # A domain: labels of 1-63 letters, digits and inner hyphens, the last one
    # starting with a letter, 253 characters at most.
    handle_pattern = (
        r"(?=.{1,253}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+"
        r"[A-Za-z](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    )
    handle_lowercase = True
    web_hosts = frozenset({"bsky.app"})
    media_origins = ("https://cdn.bsky.app", "https://video.cdn.bsky.app")  # images; a video's poster
    post_views = False  # Bluesky shows no view counts
    post_author_path = r"^/profile/(?!did:)([^/]+)/post/[^/]+"

    def post_url(self, post_id: str) -> str | None:
        """An AT-URI (``at://<did>/app.bsky.feed.post/<rkey>``) opens on bsky.app."""
        parts = str(post_id or "").split("/")
        if not str(post_id or "").startswith("at://") or len(parts) < 5:
            return None
        return f"https://bsky.app/profile/{parts[2]}/post/{parts[-1]}"

    def capability_state(self, account: Any, name: str) -> CapState:
        state = super().capability_state(account, name)
        return account_delete_state(state, account) if name == "delete" else state

    def part_media_issues(self, items, suffix, *, field, max_items=None):
        from app.services.publish_media_networks import _collect_bluesky_media_issues

        return _collect_bluesky_media_issues(items, suffix, field=field)

    def media_rule_line(self) -> str:
        m = self.media
        return f"Bluesky: up to {m.max_images} images or {m.max_videos} video per part."

    async def publish_part(self, db: Any, req: PartRequest) -> dict:
        # Imported at call time: tests and the e2e stubs patch the facade by string.
        from app.services.bluesky_connector import publish_to_bluesky

        # Reply and quote gates ride on the first part only (the threadgate
        # further only on a root: ``bluesky_gates``); parts 2..N carry none.
        settings = self.delivery_settings(db, req) if req.is_first else self.settings_model()
        extra = {} if settings == self.settings_model() else {"gates": settings.model_dump()}
        return await publish_to_bluesky(
            **req.common(db), reply_to=req.reply_to, **req.media_kwargs(),
            **extra, **req.prepare_kwargs(),
        )


    async def delete_post(self, db: Any, account: Any, platform_post_id: str, *, is_first: bool = False) -> str:
        # Imported at call time: tests patch the connector by string.
        from app.services.bluesky.delete import delete_from_bluesky

        return await delete_from_bluesky(db, account, platform_post_id, with_gates=is_first)

    async def repost(self, db: Any, account: Any, platform_post_id: str, *, cid: str | None = None) -> str | None:
        # Imported at call time: tests patch the call by string.
        from app.services.plugs.bluesky_api import repost

        return await repost(db, account, platform_post_id, cid)

    async def search_mentions(
        self, db: Any, account: Any, query: str, limit: int, *, exact_lookup: bool = True,
    ) -> list:
        """Bluesky's own typeahead on the public AppView (free, no auth)."""
        from app.services.networks import mentions

        return await mentions.bluesky_typeahead(query, limit)


PROVIDER = BlueskyProvider()
