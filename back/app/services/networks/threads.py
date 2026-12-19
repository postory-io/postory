"""Threads: characters, 500 per post and at most 5 links; up to 20 items per part."""

from __future__ import annotations

from typing import Any

from sqlalchemy import inspect as sa_inspect

from app.services.networks.base import (
    GB,
    MB,
    CapState,
    Capabilities,
    MediaRules,
    NetworkProvider,
    PartRequest,
    TextRules,
)
from app.services.networks.deletion import account_delete_state
from app.services.networks.settings_models import ThreadsSettings

#: Capabilities sent as replies: Meta takes them only with threads_manage_replies.
_REPLY_CAPABILITIES = frozenset({"thread", "part_delay", "finisher", "first_comment", "auto_plug_reply"})


def _owner_has_preview_access(account: Any) -> bool:
    """Whether a connection's owner is a Postory admin or app reviewer
    (``registry.preview_access``), read through the connection's own session
    (the identity map holds the request's user). A stand-in that is no
    session-bound row (a state dict, a namespace, a detached row) reads as
    neither: the platform-wide state holds."""
    state = sa_inspect(account, raiseerr=False)
    session = getattr(state, "session", None)
    user_id = getattr(account, "user_id", None)
    if session is None or user_id is None:
        return False
    from app.models.user import User
    from app.services.networks.registry import preview_access

    return preview_access(session.get(User, user_id))


class ThreadsProvider(NetworkProvider):
    platform = "threads"
    app_settings = ("threads_app_id", "threads_app_secret")
    archive_media_expires = True
    archive_prune_by_date = True
    label = "Threads"
    order = 20
    multi_image = "swipe"
    thread_mode = "thread"
    formatting = "unicode"
    # Meta refuses a post with more than five links since 2025-12-22.
    text = TextRules(counting="code_points", limit=500, max_links=5)
    # One item is an image or video post, 2-20 a carousel. No width or
    # frame-rate limit: Meta's spec names them, but Threads takes 2784-7680 px
    # and 10-240 fps (unpublished containers).
    media = MediaRules(
        max_items_per_part=20, max_images=20, max_videos=20, max_gifs=0,
        mix_images_and_video=True,
        image_mimes=frozenset({"image/jpeg", "image/png"}),
        max_image_bytes=8 * MB, max_video_bytes=1 * GB, max_video_seconds=300,
        alt_text_max=1000,  # ``alt_text`` on each image or video container
    )
    capabilities = Capabilities(
        thread="available", ghost="available", topic_tag="available", reply_control="available",
        alt_text="available",
        first_comment="available", part_delay="available", finisher="available",
        replies="available", archive="available", analytics="available",
        auto_plug_reply="available", auto_plug_repost="available",
        # Meta has not granted threads_delete yet (an admin's or app reviewer's
        # account may: ``capability_state``); no mention search on Threads yet.
        delete="not_available_yet", mention_search="not_available_yet",
    )
    settings_model = ThreadsSettings
    handle_pattern = r"(?!\.)(?!.*\.\.)(?!.*\.$)[A-Za-z0-9._]{1,30}"
    web_hosts = frozenset({"threads.com", "www.threads.com", "threads.net", "www.threads.net"})
    # ``scontent-<pop>.cdninstagram.com``, the pop varies: a wildcard.
    media_origins = ("https://*.cdninstagram.com",)
    post_author_path = r"^/@([^/]+)/post/[^/]+"

    def capability_state(self, account: Any, name: str) -> CapState:
        state = super().capability_state(account, name)
        # A thread's later parts, the finisher and the first comment are replies:
        # Meta takes them only with threads_manage_replies (``reply_permission``).
        if name in _REPLY_CAPABILITIES and state == "available" and getattr(account, "reply_permission", None) is False:
            return "needs_reconnect"
        if name == "delete" and account is not None:
            # Meta has not granted the app threads_delete yet: the platform-wide
            # state stays not_available_yet, except for an admin's
            # or app reviewer's account — Meta's reviewer tests
            # it through the reviewer account while threads_delete is in review;
            # only their connects ask for it (threads_oauth.threads_scopes).
            if state == "not_available_yet" and _owner_has_preview_access(account):
                state = "available"
            if state == "available":
                # Connected before the scope was asked: reconnect. The connect
                # writes the scopes it asked for (connectors/lifecycle.py).
                if "threads_delete" not in (getattr(account, "granted_scopes", None) or "").split():
                    return "needs_reconnect"
                return account_delete_state(state, account)
        return state

    def text_issues(self, post, connection, parts):
        from fastapi import HTTPException
        from app.services.post_delivery_validation import issue_from_http
        from app.services.post_variants import effective_connection_settings

        issues = super().text_issues(post, connection, parts)
        if len(parts) > 1 and effective_connection_settings(post, connection.id)["is_ghost"]:
            issues.append(issue_from_http("settings.is_ghost", "ghost_multipart", HTTPException(
                status_code=400, detail="Threads ghost posts cannot be multipart",
            )))
        return issues

    def part_media_issues(self, items, suffix, *, field, max_items=None):
        from app.services.publish_media_preflight import collect_threads_media_issues

        return collect_threads_media_issues(items, suffix, field=field)

    def post_media_issues(self, post, connection, destination_media):
        from fastapi import HTTPException
        from app.services.post_delivery_validation import issue_from_http
        from app.services.post_variants import effective_connection_settings

        if any(destination_media) and effective_connection_settings(post, connection.id)["is_ghost"]:
            return [issue_from_http("media", "ghost_text_only", HTTPException(
                status_code=400, detail="Threads ghost posts are text-only",
            ))]
        return super().post_media_issues(post, connection, destination_media)

    def media_rule_line(self) -> str:
        return (f"Threads: up to {self.media.max_items_per_part} items per part; "
                "images JPEG or PNG only.")

    async def publish_part(self, db: Any, req: PartRequest) -> dict:
        # Imported at call time: tests and the e2e stubs patch the facade by string.
        from app.services.connectors import publish_to_threads

        # Who may reply: the thread's root only.
        reply_control = self.delivery_settings(db, req).reply_control if req.is_root else "everyone"
        extra = {} if reply_control == "everyone" else {"reply_control": reply_control}
        return await publish_to_threads(
            **req.common(db),
            reply_to_id=req.reply_to,
            **req.media_kwargs(),
            is_ghost=bool(req.settings.get("is_ghost")) if req.is_first else False,
            **extra,
            **req.prepare_kwargs(),
        )

    async def delete_post(self, db: Any, account: Any, platform_post_id: str, *, is_first: bool = False) -> str:
        # Imported at call time: tests and the e2e stubs patch the connector by string.
        from app.services.connectors.threads_delete import delete_from_threads

        return await delete_from_threads(db, account, platform_post_id)

    async def repost(self, db: Any, account: Any, platform_post_id: str, *, cid: str | None = None) -> str | None:
        # Imported at call time: tests patch the call by string.
        from app.services.plugs.threads_api import repost

        return await repost(db, account, platform_post_id)


PROVIDER = ThreadsProvider()
