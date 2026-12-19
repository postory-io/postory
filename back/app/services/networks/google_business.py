"""Google Business Profile: local posts to a business location.

One connection per location the user picks after Google's consent (one
grant, several rows, as Meta's Pages): ``platform_user_id`` is the location's
resource name (``locations/{id}``), its account (``accounts/{id}``) is kept
in ``platform_auth_meta``. Its "handle" is the location's title.

In preview (``release``) until Google grants the Business Profile APIs
(every call answers quota 0 until then) and verifies ``business.manage``:
admins and app reviewers only.

A local post is an update (``STANDARD``), an event or an offer: text up to
1,500 characters, one photo, a button on an update or an event
(``GoogleBusinessSettings``). The v4 ``localPosts`` calls:
``connectors/google_business.py``.

What it does not do, and why:

- No video: the v4 ``MediaItem`` says "In this version, only photos are supported".
- No archive and no analytics: a local post carries no counts (the shared
  archive needs views, likes, replies and reposts, and invents none), and the
  Performance API reports a location's day totals (views, calls, website
  clicks), which are neither a post's numbers nor a follower count.
- No later parts and no first comment: a local post has no comments.
"""

from __future__ import annotations

from typing import Any

from app.services.networks.base import (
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
from app.services.networks.settings_models import GoogleBusinessSettings

#: Business Profile photo guidelines (support.google.com/business/answer/6103862,
#: read 2026-11-24): "JPG or PNG", "Between 10 KB and 5 MB", minimum "250 px
#: tall, 250 px wide"; the v4 MediaItem: "a file size of at least 10240 bytes".
MIN_PHOTO_BYTES = 10240
MIN_PHOTO_SIDE = 250


class GoogleBusinessProvider(NetworkProvider):
    platform = "google_business"
    app_settings = ("google_business_client_id", "google_business_client_secret")
    label = "Google Business Profile"
    release = "preview"
    #: Studio writes for it only once Google opens it to all (no writing-only entry).
    preview_writing = False
    order = 80
    text = TextRules(counting="code_points", limit=1500)
    media = MediaRules(
        max_items_per_part=1, max_images=1, max_videos=0, max_gifs=0, mix_images_and_video=False,
        image_mimes=frozenset({"image/jpeg", "image/png"}), max_image_bytes=5 * MB,
    )
    capabilities = Capabilities(delete="available")
    settings_model = GoogleBusinessSettings
    handle_prefix = ""  # the "handle" is the location's title
    # A local post's ``searchUrl`` (its page in Google Search).
    web_hosts = frozenset({"local.google.com"})
    post_views = False

    def post_types(self) -> tuple[PostType, ...]:
        return tuple(
            PostType(id=kind, label=label, media_required=False, media_kinds=("image",), max_items=1, comments=False)
            for kind, label in (("update", "Update"), ("event", "Event"), ("offer", "Offer"))
        )

    def part_media_issues(self, items, suffix, *, field, max_items=None):
        from app.services.publish_media_gbp import collect_google_business_media_issues

        return collect_google_business_media_issues(items, field=field)

    def post_media_issues(self, post, connection, destination_media):
        from app.services.publish_media_gbp import collect_google_business_post_issues

        return collect_google_business_post_issues(post, connection, destination_media)

    def media_rule_line(self) -> str:
        return "Google Business Profile: one JPEG or PNG photo per post, no video."

    def capability_state(self, account: Any, name: str) -> CapState:
        state = super().capability_state(account, name)
        if name == "delete":
            return account_delete_state(state, account)
        return state

    async def publish_part(self, db: Any, req: PartRequest) -> dict:
        # Imported at call time: tests patch the connector by string.
        from app.services.connectors.google_business import publish_local_post

        return await publish_local_post(db, req, self.delivery_settings(db, req))

    async def delete_post(self, db: Any, account: Any, platform_post_id: str, *, is_first: bool = False) -> str:
        from app.services.connectors.google_business import delete_local_post

        return await delete_local_post(db, account, platform_post_id)


PROVIDER = GoogleBusinessProvider()
