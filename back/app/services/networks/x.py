"""X: weighted counting, 280 per part (25,000 on Premium), up to 20 images or 1 GIF or 1 video."""

from __future__ import annotations

import re
from typing import Any

from app.services.networks.base import (
    MB,
    Capabilities,
    CapState,
    MediaRules,
    NetworkProvider,
    PartRequest,
    TextRules,
    account_tier,
    duration_label,
)
from app.services.networks.deletion import account_delete_state
from app.services.networks.settings_models import XSettings


#: The longest video X takes in a post, by the account's subscription (docs.x.com
#: media introduction, read 2026-12-13). X names the size too, 512 MB or 16 GB with
#: Premium: every account is held to 512 MB, what one publish run can carry
#: (``x_connector_media.VIDEO_SEGMENT_BYTES``).
FREE_VIDEO_SECONDS = 20 * 60
PREMIUM_VIDEO_SECONDS = 6 * 3600


class XProvider(NetworkProvider):
    platform = "x"
    app_settings = ("x_client_id", "x_client_secret")
    label = "X"
    order = 10
    multi_image = "wide_grid"
    thread_mode = "thread"
    formatting = "unicode"
    text =TextRules(counting="x_weighted", limit=280, premium_limit=25000)
    # publish_media_preflight.collect_x_media_issues enforces these (its copy
    # spells the numbers; tests/unit/services/networks/test_registry.py holds them equal).
    media = MediaRules(
        max_items_per_part=20, max_images=20, max_videos=1, max_gifs=1,  # docs.x.com Create Post, read 2026-12-13
        mix_images_and_video=False, max_image_bytes=5 * MB, max_gif_bytes=15 * MB, max_video_bytes=512 * MB,
        alt_text_max=1000,  # POST /2/media/metadata; images and GIFs
    )
    capabilities = Capabilities(
        thread="available", community="available", reply_control="available", delete="available",
        alt_text="available",
        mention_search="available",
        # The delivery plan (``post_plan``): waits between parts, the finisher
        # and the first comment go out as replies in the chain.
        first_comment="available", part_delay="available", finisher="available",
        # Its replies are walked and answered, its posts read back with their numbers.
        replies="available", archive="available", analytics="available",
        # Auto-plug: likes read and reply/repost with the user token (``services/plugs``).
        auto_plug_reply="available", auto_plug_repost="available",
    )
    settings_model = XSettings
    aliases = ("twitter", "x-premium", "x_premium")
    handle_pattern = r"[A-Za-z0-9_]{1,15}"
    web_hosts = frozenset({
        "x.com", "www.x.com", "mobile.x.com", "twitter.com", "www.twitter.com", "mobile.twitter.com",
    })
    media_origins = ("https://pbs.twimg.com",)  # every stored X media URL and avatar
    # Root URLs are allowed; publish_credits prices their higher delivery cost.
    link_in_first_part = True
    # POST /2/tweets takes ``media`` with no ``text``: an image-only post.
    caption_optional_with_media = True
    writing_notes = ("One cashtag per part.",)
    post_author_path = r"^/(?!i/)([^/]+)/status(?:es)?/[^/]+"

    def post_url(self, post_id: str) -> str | None:
        """Any status id opens on x.com."""
        return f"https://x.com/i/web/status/{post_id}" if post_id else None

    def capability_state(self, account: Any, name: str) -> CapState:
        state = super().capability_state(account, name)
        if name != "delete":
            return state
        # A legacy OAuth 1.0a connection can do nothing until it reconnects.
        if state == "available" and account is not None and hasattr(account, "auth_version"):
            from app.services.x_connector_auth import x_requires_reauth

            if x_requires_reauth(account):
                return "needs_reconnect"
        return account_delete_state(state, account)

    def length_issue(self, field, limit, where):
        if limit != self.text.limit:
            return super().length_issue(field, limit, where)
        from fastapi import HTTPException
        from app.services.post_delivery_validation import issue_from_http

        return issue_from_http(field, "text_too_long", HTTPException(
            status_code=400, detail=f"X text exceeds {limit} characters in {where}: only X Premium accounts post "
                                    "longer text (reconnect the account if it has Premium now)",
        ))

    def part_text_issues(self, part, index, limit, account=None):
        from fastapi import HTTPException
        from app.services.post_delivery_validation import _where, issue_from_http

        issues = super().part_text_issues(part, index, limit, account)
        if len(re.findall(r"(?<!\w)\$[A-Za-z][A-Za-z0-9_]*", part)) > 1:
            issues.append(issue_from_http(f"parts[{index}].text", "too_many_cashtags", HTTPException(
                status_code=400, detail=f"X allows one cashtag per part ({_where(index, part)})",
            )))
        return issues

    def part_media_issues(self, items, suffix, *, field, max_items=None):
        from app.services.publish_media_preflight import collect_x_media_issues

        return collect_x_media_issues(items, suffix, field=field)

    def post_media_issues(self, post, connection, destination_media):
        """The account's own video length: an unread subscription is held to
        Premium's, as its text is (``TextRules.publish_limit``)."""
        from app.services.post_delivery_validation import Issue
        from app.services.post_length import is_x_known_free

        issues = super().post_media_issues(post, connection, destination_media)
        free = is_x_known_free(*account_tier(connection))
        limit = FREE_VIDEO_SECONDS if free else PREMIUM_VIDEO_SECONDS
        for index, items in enumerate(destination_media):
            if any(item.media_type == "video" and (getattr(item, "duration_seconds", None) or 0) > limit
                   for item in items):
                message = f"X accepts videos up to {duration_label(limit)}"
                if free:
                    message += (f" from an account without X Premium ({duration_label(PREMIUM_VIDEO_SECONDS)} with it: "
                                "reconnect the account if it has Premium now)")
                issues.append(Issue(f"media.parts[{index}]", "video_too_long", f"{message}.",
                                    fields={"platform": self.platform, "max_seconds": limit}))
        return issues

    def media_rule_line(self) -> str:
        m = self.media
        return (f"X: up to {m.max_images} images, or {m.max_gifs} GIF, "
                f"or {m.max_videos} video per part.")

    async def publish_part(self, db: Any, req: PartRequest) -> dict:
        # Imported at call time: tests and the e2e stubs patch the facade by string.
        from app.services.x_connector import publish_to_x

        # Who may reply: the root tweet only (a chained part or a reply to
        # someone else's post keeps X's default).
        reply_settings = self.delivery_settings(db, req).reply_settings if req.is_root else "everyone"
        extra = {} if reply_settings == "everyone" else {"reply_settings": reply_settings}
        return await publish_to_x(
            **req.common(db),
            community_id=req.settings.get("community_id") if req.is_first else None,
            share_with_followers=req.settings.get("share_with_followers", True) if req.is_first else True,
            reply_to=req.reply_to,
            **req.media_kwargs(),
            before_send=req.before_send,
            **extra,
            **req.prepare_kwargs(),
        )


    async def delete_post(self, db: Any, account: Any, platform_post_id: str, *, is_first: bool = False) -> str:
        # Imported at call time: tests patch the connector by string.
        from app.services.x_connector_delete import delete_from_x

        return await delete_from_x(db, account, platform_post_id)

    async def repost(self, db: Any, account: Any, platform_post_id: str, *, cid: str | None = None) -> str | None:
        # Imported at call time: tests patch the call by string.
        from app.services.plugs.x_api import repost

        return await repost(db, account, platform_post_id)

    async def search_mentions(
        self, db: Any, account: Any, query: str, limit: int, *, exact_lookup: bool = True,
    ) -> list:
        """The account's archive first (free), then the exact handle when the
        archive does not hold it (one cached lookup; ``exact_lookup`` False
        skips it — the composer asks for it only once the user paused on a
        whole handle). X has no prefix search."""
        from app.services.loop_safe_locks import run_off_loop
        from app.services.networks import mentions

        local = await run_off_loop(mentions.archive_candidates, db, account, query, limit)
        # No transaction stays open across the lookup (nothing is pending).
        await run_off_loop(db.commit)
        if not exact_lookup or any(c.handle.lower() == query.lower() for c in local):
            return local
        exact = await mentions.x_exact_handle(account, query)
        return ([exact] + local)[:limit] if exact else local


PROVIDER = XProvider()
