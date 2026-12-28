"""The network registry: one provider per network, looked up by platform name.

``get_provider`` is the one lookup; a platform without a provider raises
``UnsupportedPlatform`` (a ``ValueError``, what ``publish_part`` always raised).

A provider with ``release = "preview"`` is in the registry before its platform
approves the app: ``network_available`` is the one answer to
who may see and use it (admins and app reviewers), and every entry point asks
it — ``GET /api/networks``, the connect routes (``require_network_available``),
delivery (``publish/delivery.py``), MCP and REST v1 (``get_connect_link``,
``mcp/accounts._one_of``). With no user, a list holds the public networks only.

Code reached by a user's request without that user in hand — the MCP operations,
the Studio agent's network view — reads who it acts for from ``acting_user``:
the caller of an MCP or REST v1 call (``mcp/guard.run_guarded``), the user of a
Studio turn (``agent_runner.run_agent``). Unset — a tool's description, a prompt,
a module constant — it is no one: public networks only.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict
from typing import Any, Iterator

from app.config import settings
from app.services.cloud_accounts import ON_CLOUD, channels_page, offered
from app.services.coded_http_error import CodedHTTPException
from app.services.networks import bluesky, facebook, instagram, linkedin, threads, tiktok, x
from app.services.networks import pinterest
from app.services.networks import mastodon
from app.services.networks import google_business
from app.services.networks import snapchat
from app.services.networks import telegram
from app.services.networks import discord
from app.services.networks import youtube
from app.services.networks.base import NetworkProvider, UnsupportedPlatform

PROVIDERS: dict[str, NetworkProvider] = {
    p.platform: p
    for p in (
        x.PROVIDER, threads.PROVIDER, bluesky.PROVIDER, linkedin.PROVIDER,
        instagram.PROVIDER, facebook.PROVIDER, tiktok.PROVIDER,
        pinterest.PROVIDER,
        mastodon.PROVIDER,
        google_business.PROVIDER,
        snapchat.PROVIDER,
        telegram.PROVIDER,
        discord.PROVIDER,
        youtube.PROVIDER,
    )
}


def get_provider(platform: str | None) -> NetworkProvider:
    provider = PROVIDERS.get(platform or "")
    if provider is None:
        raise UnsupportedPlatform(f"Unsupported publish platform: {platform}")
    return provider


#: The refusal of a preview network to a user it is not open to (fields: ``platform``).
NETWORK_NOT_AVAILABLE = "network_not_available"


def preview_access(user: Any) -> bool:
    """Whether ``user`` sees the networks in preview: an admin or an app reviewer."""
    return user is not None and bool(
        getattr(user, "is_admin", False) or getattr(user, "is_app_reviewer", False)
    )


def open_to_everyone(provider: NetworkProvider) -> bool:
    """Whether every user may use the network. An installation that brings its own network apps
    offers exactly those whose keys it holds: a preview waits for the approval of ours."""
    if settings.own_network_apps:
        if provider.auth_variants():
            return bool(auth_variants_here(provider))
        return all(getattr(settings, name) for name in provider.app_settings)
    return provider.release == "public"


def auth_variants_here(provider: NetworkProvider) -> list[str]:
    """The ways to sign in to a network with several that work here: every one, or, where the
    installation brings its own network apps, those it holds the keys of. Empty for a network with one way."""
    return [way for way, set_up in provider.auth_variants().items() if set_up or not settings.own_network_apps]


def network_available(user: Any, platform: str | None) -> bool:
    """Whether ``user`` may see and use ``platform``: one open to everyone, or a
    preview one for an admin or app reviewer. An installation with its own network apps
    also has those of the Postory Cloud account ``user`` linked. False off the registry."""
    provider = PROVIDERS.get(platform or "")
    if provider is None or open_to_everyone(provider):
        return provider is not None
    return platform in offered(user) if settings.own_network_apps else preview_access(user)


def connects_on_cloud(user: Any, platform: str) -> bool:
    """Whether ``user`` connects ``platform`` on Postory Cloud, this installation having no app of its own for it."""
    return not open_to_everyone(PROVIDERS[platform]) and platform in offered(user)


def require_network_available(user: Any, platform: str | None) -> None:
    """Refuse 403 ``network_not_available`` unless ``network_available``."""
    if not network_available(user, platform):
        raise CodedHTTPException(
            403,
            detail="This network is not available to this account yet.",
            code=NETWORK_NOT_AVAILABLE,
            fields={"platform": platform},
        )


def require_connects_here(user: Any, platform: str) -> None:
    """Refuse 409 a connect flow this installation has no network app for."""
    if connects_on_cloud(user, platform):
        raise CodedHTTPException(
            409, f"{PROVIDERS[platform].network_name} is connected on Postory Cloud: {channels_page()}.",
            code=ON_CLOUD, fields={"platform": platform},
        )


#: Who the running call or turn acts for (``acting_for``); None: no one.
_ACTING: ContextVar[Any] = ContextVar("networks_acting_user", default=None)


def act_for(user: Any) -> None:
    """``user`` (anything ``preview_access`` reads: a ``User``, an ``McpCaller``)
    is who the rest of this request acts for — its own context, as ``identity.begin``."""
    _ACTING.set(user)


@contextmanager
def acting_for(user: Any) -> Iterator[None]:
    """``act_for`` for the length of the block."""
    token = _ACTING.set(user)
    try:
        yield
    finally:
        _ACTING.reset(token)


def acting_user() -> Any:
    """Who this call or turn acts for (``act_for``), else None."""
    return _ACTING.get()


def require_publishing_enabled(platform: str) -> None:
    """A paused provider accepts no new automatic deliveries. Existing worker jobs keep their contract."""
    provider = PROVIDERS.get(platform)
    if provider is not None and provider.paused:
        raise CodedHTTPException(
            409, f"Publishing to {provider.network_name} is paused.",
            code="network_paused", fields={"platform": platform},
        )


def publish_platforms(user: Any = None) -> list[str]:
    """Platforms a new post may target, in order (paused networks excluded); a preview
    network only for a ``user`` it is open to (no user: public ones only)."""
    return [name for name in platforms() if not PROVIDERS[name].paused and network_available(user, name)]


def platforms() -> tuple[str, ...]:
    """Every network the registry has, in the providers' own order."""
    return tuple(sorted(PROVIDERS, key=lambda name: (PROVIDERS[name].order, name)))


def platforms_with(capability: str) -> tuple[str, ...]:
    """The networks where ``capability`` is available (platform-wide), in order:
    what a hard-coded list of networks used to say."""
    return tuple(name for name in platforms() if PROVIDERS[name].offers(capability))


def supports(platform: str | None, capability: str) -> bool:
    """Whether ``platform``'s network offers ``capability``; False off the registry."""
    provider = PROVIDERS.get(platform or "")
    return provider is not None and provider.offers(capability)


def limited_use(platform: str | None) -> bool:
    """Whether ``platform``'s data stays out of webhooks and publish caches
    (``NetworkProvider.limited_use``); False off the registry."""
    provider = PROVIDERS.get(platform or "")
    return provider is not None and provider.limited_use


def shareable_handle(platform: str | None, handle: str | None) -> str | None:
    """``handle`` for a copy Disconnect does not clear (a notification row, its
    Telegram mirror, a letter): None for a ``limited_use`` network (privacy §14k)."""
    return None if limited_use(platform) else handle


def own_account_words(platform: str | None) -> str | None:
    """"your YouTube channel" where a ``limited_use`` network's handle would go; None
    for any other network (its handle, or the caller's own fallback, stands)."""
    if not limited_use(platform):
        return None
    return f"your {PROVIDERS[platform].network_name} channel"


def attachment_limits(provider: NetworkProvider, max_items: int | None = None) -> dict[str, Any]:
    """Limits on the file a Postory user attaches, capped by both upload and destination."""
    from app.plans import get_plan
    from app.services.media import MAX_IMAGE_SIZE
    from app.services.media_types import MAX_AUDIO_SIZE

    rules = asdict(provider.media_for_limit(max_items))
    rules["max_image_bytes"] = min(MAX_IMAGE_SIZE, provider.media.max_image_bytes or MAX_IMAGE_SIZE)
    if provider.media.max_gif_bytes:
        rules["max_gif_bytes"] = min(MAX_IMAGE_SIZE, provider.media.max_gif_bytes)
    video_cap = get_plan(None).max_video_bytes
    if video_cap is not None:
        rules["max_video_bytes"] = min(video_cap, provider.media.max_video_bytes or video_cap)
    if rules["image_mimes"] is not None:
        rules["image_mimes"] = sorted(rules["image_mimes"])
    # Audio: the network's count, types and size, capped by the upload's (every plan's).
    rules["max_audio_bytes"] = (
        min(MAX_AUDIO_SIZE, provider.media.max_audio_bytes or MAX_AUDIO_SIZE) if rules["max_audios"] else None
    )
    if rules["audio_mimes"] is not None:
        rules["audio_mimes"] = sorted(rules["audio_mimes"])
    if rules["cover_mimes"] is not None:
        rules["cover_mimes"] = sorted(rules["cover_mimes"])
    return rules


def audio_platforms() -> tuple[str, ...]:
    """The networks that take audio files, in order (the copy of ``audio_not_supported``)."""
    return tuple(name for name in platforms() if PROVIDERS[name].media.max_audios > 0)


def describe(platform: str) -> dict[str, Any]:
    """The provider's rules as plain data."""
    p = get_provider(platform)
    media = attachment_limits(p)
    return {
        "platform": p.platform,
        "label": p.label,
        "name": p.network_name,
        "paused": p.paused,
        "release": "public" if open_to_everyone(p) else "preview",
        "order": p.order,
        "handle_prefix": p.handle_prefix,
        "thread_mode": p.thread_mode,
        "preview_layout": p.preview_layout,
        "first_comment": p.first_comment,
        "caption_optional_with_media": p.caption_optional_with_media,
        "post_types": [
            {**asdict(t), "media_kinds": list(t.media_kinds),
             "image_aspect": list(t.image_aspect) if t.image_aspect else None}
            for t in p.post_types()
        ],
        "formatting": p.formatting,
        "counting": p.text.counting,
        "limits": {"base": p.text.limit, "premium": p.text.premium_limit, "links": p.text.max_links,
                   "hashtags": p.text.max_hashtags},
        "media": media,
        "comment_media": asdict(p.comment_media) if p.comment_media else None,
        "capabilities": asdict(p.capabilities),
        "settings_schema": p.settings_schema(),
    }
