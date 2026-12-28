"""Telegram: the user's channels and groups, posted to by Postory's bot.

No user session: the user adds Postory's bot to a channel or group as an admin
(``services/telegram_channels/connect.py``), and the bot posts there. In a
channel a bot's post shows as the channel itself, as the owner's own would; in
a group it shows as the bot. One connection per chat: ``platform_user_id`` is
the chat id, the "handle" its public @username when it has one. No platform
review exists for a bot, so the network is public.

The numbers (Bot API, read 2026-11-24, core.telegram.org/bots/api): a text
message 1-4096 characters (counted here in UTF-16 units, as Telegram counts
entity offsets — never more than it takes); a caption 0-1024, so a longer text
with media goes out as its own message after the media; an album
(``sendMediaGroup``) 2-10 photos and videos; a GIF is an animation, alone; an
audio file is ``sendAudio`` (MP3 or M4A only, alone — ``sendVoice`` plays only
OGG Opus, and an OGG may hold Vorbis); a bot uploads photos up to 10 MB and
other files up to 50 MB.

A thread is a reply chain (``reply_parameters``). Formatting: the text goes out
plain (no ``parse_mode``), so the editor's Unicode-styled letters show as written.
What a bot cannot do, and so Postory does not: read a chat's history or a
post's views (no archive, no stats), set alt text.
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
from app.services.networks.settings_models import NetworkSettings, TelegramSettings

#: A caption's ceiling under media (``sendPhoto`` ``caption``: 0-1024).
CAPTION_LIMIT = 1024
#: What ``sendAudio`` takes: MP3 and M4A, under every name an upload gives them.
AUDIO_MIMES = frozenset({"audio/mpeg", "audio/mp3", "audio/mp4", "audio/x-m4a", "audio/m4a"})


class TelegramProvider(NetworkProvider):
    platform = "telegram"
    app_settings = ("postory_telegram_bot_token",)
    label = "Telegram"
    brand = "Telegram"
    order = 100
    thread_mode = "thread"
    formatting = "unicode"
    caption_optional_with_media = True
    text = TextRules(counting="utf16", limit=4096)
    media = MediaRules(
        max_items_per_part=10, max_images=10, max_videos=10, max_gifs=1, mix_images_and_video=True,
        max_image_bytes=10 * MB, max_gif_bytes=50 * MB, max_video_bytes=50 * MB,
        max_audios=1, max_audio_bytes=50 * MB, audio_mimes=AUDIO_MIMES,
    )
    capabilities = Capabilities(
        thread="available", first_comment="available", part_delay="available", finisher="available",
        delete="available", edit_published="available",
    )
    settings_model = TelegramSettings
    # A public chat's @username (5-32 letters, digits, underscores); a private
    # chat has none and shows its title.
    handle_pattern = r"[A-Za-z][A-Za-z0-9_]{3,31}"
    web_hosts = frozenset({"t.me", "telegram.me"})
    # A bot sees no view counts.
    post_views = False

    def capability_state(self, account: Any, name: str) -> CapState:
        state = super().capability_state(account, name)
        if name in ("delete", "edit_published"):
            return account_delete_state(state, account)
        return state

    def part_media_issues(self, items, suffix, *, field, max_items=None):
        from app.services.telegram_channels.rules import collect_telegram_media_issues

        return collect_telegram_media_issues(items, field=field)

    def media_rule_line(self) -> str:
        return "Telegram: up to 10 photos and videos per post, or one GIF or one MP3 or M4A audio file alone."

    async def publish_part(self, db: Any, req: PartRequest) -> dict:
        # Imported at call time: tests patch the connector by string.
        from app.services.telegram_channels.publish import publish_to_telegram

        settings = self.delivery_settings(db, req)
        return await publish_to_telegram(
            db, user_id=req.user_id, connection_id=req.connection_id, text=req.text,
            post_id=req.post_id if req.is_first else None, delivery_post_id=req.post_id,
            reply_to=req.reply_to, **req.media_kwargs(),
            silent=settings.silent, disable_link_preview=settings.disable_link_preview,
            protect_content=settings.protect_content,
            # The cover is part 1's first video's alone; the other settings ride every part.
            cover_media_id=settings.thumbnail_media_id if req.is_first else None,
            **req.prepare_kwargs(),
        )

    async def delete_post(self, db: Any, account: Any, platform_post_id: str, *, is_first: bool = False) -> str:
        from app.services.telegram_channels.publish import delete_from_telegram

        return await delete_from_telegram(db, account, platform_post_id)

    async def edit_post(
        self, db: Any, account: Any, platform_post_id: str, text: str, *, settings: NetworkSettings | None = None,
    ) -> None:
        from app.services.telegram_channels.publish import edit_on_telegram

        await edit_on_telegram(
            db, account, platform_post_id, text, disable_link_preview=bool(settings and settings.disable_link_preview),
        )


PROVIDER = TelegramProvider()
