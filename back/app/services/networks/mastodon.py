"""Mastodon: any server the user names.

No central app review: Postory registers itself on each server through the
API (``services/mastodon/apps.py``), so the network is public from the start.

Text: as Mastodon's own counter (``StatusLengthValidator``,
``post_length.mastodon_length``): graphemes, a link 23, ``@user@server`` as
``@user``, the content warning on top; 500 by default — each server sets its own (``configuration.statuses.max_characters``,
read at connect): an account's limit is its server's (``InstanceTextRules``).
Media: up to 4 images (16 MB), or one video (99 MB), GIF or audio file (99 MB,
every format Postory uploads) alone — Mastodon's defaults (``MediaAttachment``
IMAGE_LIMIT / VIDEO_LIMIT; docs.joinmastodon.org/user/posting: "Only one audio
file can be attached, per post"); a server's own attachment count is judged at
schedule (``services/mastodon/rules.py``).
A thread is a reply chain; every part carries the post's visibility and
content warning (``MastodonSettings``). Delete is ``DELETE /api/v1/statuses/:id``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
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
from app.services.networks.settings_models import MastodonSettings


def instance_number(account: Any, name: str) -> int | None:
    """A limit the account's server named at connect (``platform_auth_meta``: ``max_characters``,
    ``characters_reserved_per_url``), or None when it is not known (no account, a stand-in, a server that named none)."""
    if account is None:
        return None
    raw = account.get("platform_auth_meta") if isinstance(account, Mapping) else getattr(
        account, "platform_auth_meta", None)
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    value = raw.get(name) if isinstance(raw, Mapping) else None
    return value if isinstance(value, int) and value > 0 else None


@dataclass(frozen=True)
class InstanceTextRules(TextRules):
    """``limit`` until the account's server says its own."""

    def advise_limit(self, account: Any = None) -> int:
        return instance_number(account, "max_characters") or self.limit

    def publish_limit(self, account: Any = None) -> int:
        return instance_number(account, "max_characters") or self.limit


class MastodonProvider(NetworkProvider):
    platform = "mastodon"
    label = "Mastodon"
    brand = "Mastodon"
    order = 90
    multi_image = "wide_grid"
    thread_mode = "thread"
    formatting = "unicode"
    caption_optional_with_media = True
    text = InstanceTextRules(counting="mastodon_weighted", limit=500)
    media = MediaRules(
        max_items_per_part=4, max_images=4, max_videos=1, max_gifs=1,
        mix_images_and_video=False,
        max_image_bytes=16 * MB, max_gif_bytes=16 * MB, max_video_bytes=99 * MB,
        alt_text_max=1500,  # ``description`` (MediaAttachment::MAX_DESCRIPTION_LENGTH)
        max_audios=1, max_audio_bytes=99 * MB,
    )
    capabilities = Capabilities(
        thread="available", first_comment="available", part_delay="available", finisher="available",
        delete="available", alt_text="available",
    )
    settings_model = MastodonSettings
    # ``user@server``: the username, then the server's DNS name.
    handle_pattern = (
        r"[A-Za-z0-9_]+(?:[A-Za-z0-9_.-]*[A-Za-z0-9_])?@"
        r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z0-9-]{2,63}"
    )
    # Posts live on every server; the largest one's pages and media are named.
    web_hosts = frozenset({"mastodon.social"})
    media_origins = ("https://files.mastodon.social",)
    post_views = False  # Mastodon shows no view counts
    post_author_path = r"^/@([^/]+)/\d+"

    def capability_state(self, account: Any, name: str) -> CapState:
        state = super().capability_state(account, name)
        return account_delete_state(state, account) if name == "delete" else state

    def text_issues(self, post, connection, parts):
        """Every part carries the content warning, and the server counts it with the text."""
        from app.services.post_delivery_validation import Issue
        from app.services.post_length import grapheme_length, post_length

        settings = (getattr(post, "per_connection_settings", None) or {}).get(str(connection.id)) or {}
        warning = grapheme_length(settings.get("spoiler_text") or "")
        if not warning:
            return super().text_issues(post, connection, parts)
        limit = self.text.publish_limit(connection)
        return [Issue(f"parts[{index}].text", "text_too_long",
                      f"Your Mastodon server takes up to {limit} characters a post, its content warning included.",
                      fields={"platform": self.platform, "limit": limit})
                for index, part in enumerate(parts)
                if post_length(self.platform, part, connection) + warning > limit]

    def length_issue(self, field, limit, where):
        from app.services.post_delivery_validation import Issue

        return Issue(field, "text_too_long", f"Your Mastodon server takes up to {limit} characters a post.",
                     fields={"platform": self.platform, "limit": limit})

    def media_item_limit(self, connection):
        from app.services.mastodon.rules import media_cap

        return media_cap(connection)

    def part_media_issues(self, items, suffix, *, field, max_items=None):
        from app.services.mastodon.rules import collect_mastodon_media_issues

        return collect_mastodon_media_issues(items, field=field, max_items=max_items)

    def media_rule_line(self) -> str:
        m = self.media
        return f"Mastodon: up to {m.max_images} images, or one video, GIF or audio file, per part."

    async def publish_part(self, db: Any, req: PartRequest) -> dict:
        # Imported at call time: tests patch the connector by string.
        from app.services.mastodon.publish import publish_to_mastodon

        settings = self.delivery_settings(db, req)
        return await publish_to_mastodon(
            db, user_id=req.user_id, connection_id=req.connection_id, text=req.text,
            post_id=req.post_id if req.is_first else None, delivery_post_id=req.post_id,
            reply_to=req.reply_to, **req.media_kwargs(),
            visibility=settings.visibility, spoiler_text=settings.spoiler_text,
            # The cover is part 1's first video's alone; the other settings ride every part.
            cover_media_id=settings.thumbnail_media_id if req.is_first else None,
            **req.prepare_kwargs(),
        )

    async def delete_post(self, db: Any, account: Any, platform_post_id: str, *, is_first: bool = False) -> str:
        from app.services.mastodon.publish import delete_from_mastodon

        return await delete_from_mastodon(db, account, platform_post_id)


PROVIDER = MastodonProvider()
