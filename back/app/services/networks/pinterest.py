"""Pinterest: a Pin on a board the user picks.

Public since 2026-12-08, when Pinterest granted the app Standard access.
One kind of post, the Pin: 1-5 images (2+ is a
carousel Pin) or one video, never text alone. Its text is the Pin's description
(500 characters); the board (no default), title and destination link are its
settings (``PinterestSettings``), and a video Pin's cover: a library picture
(``thumbnail_media_id``) or a frame (``video_cover_timestamp_ms``). No parts and
no first comment.

The numbers (read 2026-11-24): ``POST /v5/pins`` — description, ``alt_text``
≤ 500, ``title`` ≤ 100, ``link`` ≤ 2048, ``multiple_image_urls`` 2-5 items
(the v5 OpenAPI, pinterest/api-description); Pinterest's Pin specs — images up
to 20 MB, videos MP4/MOV/M4V up to 2 GB and 4 s to 15 min
(help.pinterest.com/article/review-pin-specs). The API calls:
``connectors/pinterest.py`` and ``pinterest_publish.py``.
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
from app.services.networks.settings_models import PinterestSettings

#: Pinterest's shortest video Pin.
MIN_VIDEO_SECONDS = 4
#: A carousel Pin's fewest images (``multiple_image_urls``).
CAROUSEL_MIN_ITEMS = 2
#: The Pin's board: one of the account's own boards (``PinterestSettings.board_id``).
BOARD_FIELD = "board_id"


class PinterestProvider(NetworkProvider):
    platform = "pinterest"
    app_settings = ("pinterest_client_id", "pinterest_client_secret")
    label = "Pinterest"
    brand = "Pinterest"
    order = 70
    multi_image = "swipe"
    preview_layout = "media_first"
    caption_optional_with_media = True
    text = TextRules(counting="code_points", limit=500)
    media = MediaRules(
        max_items_per_part=5, max_images=5, max_videos=1, max_gifs=0, mix_images_and_video=False,
        image_mimes=frozenset({"image/jpeg", "image/png", "image/webp"}),
        max_image_bytes=20 * MB, max_video_bytes=2 * GB, max_video_seconds=15 * 60, alt_text_max=500,
        # A video Pin's cover: the v5 spec names JPEG and PNG for a cover (``cover_image_content_type``) and no
        # type for ``cover_image_url``, so a WebP is not sent there on a guess.
        cover_mimes=frozenset({"image/jpeg", "image/png"}),
    )
    # The channel refresh reads the account's Pins with their numbers (GET /pins
    # with pin_metrics) and its follower count (GET /user_account).
    capabilities = Capabilities(delete="available", alt_text="available", archive="available",
                                analytics="available")
    settings_model = PinterestSettings
    handle_pattern = r"[A-Za-z0-9_]{3,30}"
    web_hosts = frozenset({"pinterest.com", "www.pinterest.com", "pin.it"})
    media_origins = ("https://i.pinimg.com",)
    post_views = True

    def post_url(self, post_id: str) -> str | None:
        return f"https://www.pinterest.com/pin/{post_id}/" if post_id and post_id.isdigit() else None

    def post_types(self) -> tuple[PostType, ...]:
        m = self.media
        return (PostType(id="pin", label="Pin", media_required=True, media_kinds=("image", "video"),
                         max_items=m.max_items_per_part, min_items=1, comments=False, title_field="title"),)

    def part_media_issues(self, items, suffix, *, field, max_items=None):
        from app.services.publish_media_pinterest import collect_pinterest_media_issues

        return collect_pinterest_media_issues(items, field=field)

    def post_media_issues(self, post, connection, destination_media):
        from app.services.publish_media_pinterest import collect_pinterest_post_issues

        return collect_pinterest_post_issues(post, connection, destination_media)

    def media_rule_line(self) -> str:
        return f"Pinterest: 1–{self.media.max_images} images or one video per Pin, not mixed."

    def capability_state(self, account: Any, name: str) -> CapState:
        state = super().capability_state(account, name)
        if name == "delete":
            return account_delete_state(state, account)
        return state

    async def publish_part(self, db: Any, req: PartRequest) -> dict:
        from app.services.connectors.pinterest_publish import publish_to_pinterest

        settings = self.delivery_settings(db, req)
        return await publish_to_pinterest(
            db=db, user_id=req.user_id, text=req.text, connection_id=req.connection_id,
            post_id=req.post_id if req.is_first else None,
            board_id=settings.board_id, title=settings.title, link=settings.link,
            cover_media_id=settings.thumbnail_media_id, cover_frame_ms=settings.video_cover_timestamp_ms,
            **req.media_kwargs(),
            **req.prepare_kwargs(),
        )

    async def delete_post(self, db: Any, account: Any, platform_post_id: str, *, is_first: bool = False) -> str:
        from app.services.connectors.pinterest_publish import delete_from_pinterest

        return await delete_from_pinterest(db, account, platform_post_id)

    # The board (``board_id``) is picked from the account's own boards, and one can be made.
    def creatable_choice(self, field: str) -> bool:
        return field == BOARD_FIELD

    async def account_choices(self, db: Any, account: Any, field: str) -> list[dict]:
        if field != BOARD_FIELD:
            return await super().account_choices(db, account, field)
        from app.services.connectors.pinterest import list_boards

        return await list_boards(db, account)

    async def create_account_choice(self, db: Any, account: Any, field: str, label: str) -> dict:
        """A new public board (``POST /v5/boards``), the web composer's own call."""
        if field != BOARD_FIELD:
            return await super().create_account_choice(db, account, field, label)
        from app.services.connectors.pinterest import create_board

        return await create_board(db, account, label)


PROVIDER = PinterestProvider()
