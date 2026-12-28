"""LinkedIn Personal: personal profiles only.

What LinkedIn's API lets Postory do: create one post
of 3,000 characters with up to 20 images or one video, edit Postory's own copy,
and delete the post. Nothing about comments: no first comment, no thread parts,
no replies, no comment delete (``capabilities`` says so, and every surface
reads it there).

Postory reads nothing back from LinkedIn (no archive, analytics, import or
voice): the connect completes at once (``linkedin_connector.connect_linkedin``).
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
from app.services.networks.settings_models import LinkedInSettings


class LinkedInProvider(NetworkProvider):
    platform = "linkedin"
    app_settings = ("linkedin_client_id", "linkedin_client_secret")
    label = "LinkedIn Personal"
    order = 40
    # One post (``publish_part`` sends the first part only); LinkedIn shows
    # Unicode-styled letters as written.
    formatting = "unicode"
    # LinkedIn counts its 3,000 on the rendered text, not the escaped little-text
    # ``commentary``: a 3,000-char post of reserved characters (5,956 escaped) went
    # out whole (``linkedin_little_text``).
    text = TextRules(counting="utf16", limit=3000)
    # Up to 20 images (2+ go out as the Posts API's ``content.multiImage``: "minimum
    # of 2 images and maximum of 20 images", "Only supports images", multiimage-post-api
    # ?view=li-lms-2026-11, read 2026-11-26) or one video (``content.media``), never
    # mixed. A GIF counts as an image there (max_gifs 0 keeps it in ``max_images``).
    media = MediaRules(
        max_items_per_part=20, max_images=20, max_videos=1, max_gifs=0, mix_images_and_video=False,
        image_mimes=frozenset({"image/jpeg", "image/png", "image/gif"}),  # the Images API's
        # The Videos API: "Length: three seconds to 30 minutes. File size: between
        # 75kb and 500MB. MP4" (learn.microsoft.com/en-us/linkedin/marketing/
        # community-management/shares/videos-api, read 2026-11-22).
        max_video_bytes=500 * MB, max_video_seconds=30 * 60,
        alt_text_max=4086,  # each image's ``altText`` (MultiImage schema's "Maximum length")
    )
    capabilities = Capabilities(
        delete="available",
        # Each image's ``altText`` (``linkedin_connector.linkedin_post_content``).
        alt_text="available",
        # The API has no comments: none of these exists on LinkedIn.
        first_comment="unsupported", finisher="unsupported", part_delay="unsupported",
        reply_control="unsupported", replies="unsupported",
        # Postory reads nothing back from LinkedIn.
        archive="unsupported", analytics="unsupported",
    )
    settings_model = LinkedInSettings
    brand = "LinkedIn"
    # A version adapted from a short X or Bluesky post is written up to it (the picker's
    # "fitted to each network"): the same words read thin in a LinkedIn feed.
    writing_notes = (
        "LinkedIn takes a fuller post than X or Bluesky in short "
        "paragraphs and a professional register, its idea developed with the reasoning or example "
        "the post implies, never new facts.",
    )

    handle_prefix = ""  # the "handle" is the member's name (OIDC ``name``)
    web_hosts = frozenset({"www.linkedin.com", "linkedin.com"})  # publish's feed/update/<urn> link
    media_origins = ("https://media.licdn.com",)  # the member's picture (OIDC ``picture``)

    def capability_state(self, account: Any, name: str) -> CapState:
        state = super().capability_state(account, name)
        return account_delete_state(state, account) if name == "delete" else state

    def part_media_issues(self, items, suffix, *, field, max_items=None):
        from app.services.publish_media_networks import collect_linkedin_media_issues

        return collect_linkedin_media_issues(items, field=field)

    def post_media_issues(self, post, connection, destination_media):
        return self.part_media_issues(destination_media[0], "", field="media") if destination_media else []

    def media_rule_line(self) -> str:
        return f"LinkedIn: up to {self.media.max_images} images or one video per post, not mixed."

    async def publish_part(self, db: Any, req: PartRequest) -> dict:
        # Imported at call time: tests and the e2e stubs patch the facade by string.
        from app.services.linkedin_connector import publish_to_linkedin

        # The video's cover (``LinkedInSettings.thumbnail_media_id``): the first part's alone.
        cover = self.delivery_settings(db, req).thumbnail_media_id if req.is_first else None
        return await publish_to_linkedin(
            **req.common(db), **req.media_kwargs(), **req.prepare_kwargs(), cover_media_id=cover,
        )

    async def delete_post(self, db: Any, account: Any, platform_post_id: str, *, is_first: bool = False) -> str:
        # Imported at call time: tests patch the connector by string.
        from app.services.linkedin_delete import delete_from_linkedin

        return await delete_from_linkedin(db, account, platform_post_id)


PROVIDER = LinkedInProvider()
