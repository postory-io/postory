"""Discord: a message in a channel of the user's server, posted by Postory's bot.

One connection per server (``services/discord_servers/connect.py``); the channel
is each post's setting with no default (``DiscordSettings.channel_id``), picked
from the channels the bot may post in. No review stands before a bot: an
unverified app serves up to 100 servers, more needs Discord's app verification
(the owner's identity through Stripe, then a person's look).

The numbers (docs.discord.com/developers, read 2026-12-20): ``content`` up to
2000 characters; up to 10 files, 20 MiB each and 25 MiB a request; a file's
``description`` (alt text) up to 1024. A thread is a reply chain.
"""

from __future__ import annotations

from typing import Any

from app.services.networks.base import (
    MB,
    Capabilities,
    CapState,
    MediaRules,
    NetworkProvider,
    PartRequest,
    TextRules,
)
from app.services.networks.deletion import account_delete_state
from app.services.networks.settings_models import DiscordSettings, NetworkSettings

#: The post's channel: one of the server's own (``DiscordSettings.channel_id``).
CHANNEL_FIELD = "channel_id"


class DiscordProvider(NetworkProvider):
    platform = "discord"
    app_settings = ("discord_client_id", "discord_client_secret", "discord_bot_token")
    label = "Discord"
    brand = "Discord"
    order = 105
    thread_mode = "thread"
    formatting = "unicode"
    caption_optional_with_media = True
    text = TextRules(counting="code_points", limit=2000)
    media = MediaRules(
        max_items_per_part=10, max_images=10, max_videos=10, max_gifs=10, mix_images_and_video=True,
        max_image_bytes=20 * MB, max_gif_bytes=20 * MB, max_video_bytes=20 * MB, alt_text_max=1024,
    )
    capabilities = Capabilities(
        thread="available", first_comment="available", part_delay="available", finisher="available",
        delete="available", alt_text="available", edit_published="available",
    )
    settings_model = DiscordSettings
    # A server has no @handle: it shows by its name.
    handle_prefix = ""
    web_hosts = frozenset({"discord.com"})
    media_origins = ("https://cdn.discordapp.com",)
    post_views = False

    def capability_state(self, account: Any, name: str) -> CapState:
        state = super().capability_state(account, name)
        if name in ("delete", "edit_published"):
            return account_delete_state(state, account)
        return state

    def part_media_issues(self, items, suffix, *, field, max_items=None):
        from app.services.discord_servers.rules import collect_discord_media_issues

        return collect_discord_media_issues(items, field=field)

    def post_media_issues(self, post, connection, destination_media):
        from app.services.publish_media_pinterest import missing_choice_issues

        return super().post_media_issues(post, connection, destination_media) + missing_choice_issues(
            self, post, connection)

    def media_rule_line(self) -> str:
        return "Discord: up to 10 images, GIFs and videos per message, 20 MB each and 24 MB together."

    async def publish_part(self, db: Any, req: PartRequest) -> dict:
        from app.services.discord_servers.publish import publish_to_discord

        settings = self.delivery_settings(db, req)
        return await publish_to_discord(
            db, user_id=req.user_id, connection_id=req.connection_id, text=req.text,
            post_id=req.post_id if req.is_first else None, delivery_post_id=req.post_id,
            reply_to=req.reply_to, **req.media_kwargs(), channel_id=settings.channel_id,
            silent=settings.silent, disable_link_preview=settings.disable_link_preview,
            **req.prepare_kwargs(),
        )

    async def delete_post(self, db: Any, account: Any, platform_post_id: str, *, is_first: bool = False) -> str:
        from app.services.discord_servers.publish import delete_from_discord

        return await delete_from_discord(db, account, platform_post_id)

    async def edit_post(
        self, db: Any, account: Any, platform_post_id: str, text: str, *, settings: NetworkSettings | None = None,
    ) -> None:
        from app.services.discord_servers.publish import edit_on_discord

        await edit_on_discord(db, account, platform_post_id, text)

    async def account_choices(self, db: Any, account: Any, field: str) -> list[dict]:
        if field != CHANNEL_FIELD:
            return await super().account_choices(db, account, field)
        from app.services.discord_servers.connect import list_channels

        return await list_channels(db, account)


PROVIDER = DiscordProvider()
