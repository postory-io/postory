"""Which kind of post each network takes when nothing is attached.

A post's media is shared by all its accounts (``PostMedia`` has no account), so a request for "posts for all my
socials" is split by what each network needs, read from the registry's post types, never from words:

* ``text`` — a post type that needs no media (X, Threads, Bluesky, LinkedIn, Facebook, Mastodon, Telegram, …);
* ``video`` — every post type requires a video (YouTube): no text post is written for it;
* ``picture`` — the rest (Instagram, TikTok's photo post, Pinterest, Snapchat): media is required, images taken.

The chat agent sees each network's group with its media line (``prompt.media_limits_line``) and the batch check
refuses a create that puts a text network beside a picture one, or a video-only one, with no media planned
(``agent_v2/validate.py``).
"""

from __future__ import annotations

from typing import Iterable, Optional

TEXT, PICTURE, VIDEO = "text", "picture", "video"


def group_of(platform: Optional[str]) -> Optional[str]:
    """``TEXT``, ``PICTURE`` or ``VIDEO`` for a network, or None for one with no provider here."""
    from app.agents.shared.networks import canonical_platform, provider_of

    provider = provider_of(canonical_platform(platform))
    if provider is None:
        return None
    types = provider.post_types()
    if any(not t.media_required for t in types):
        return TEXT
    if all(t.required_kind == "video" or tuple(t.media_kinds) == ("video",) for t in types):
        return VIDEO
    return PICTURE


def is_pin(platform: Optional[str]) -> bool:
    """A picture network whose every post carries a title (Pinterest's Pin): one image, its own post."""
    from app.agents.shared.networks import canonical_platform, provider_of

    provider = provider_of(canonical_platform(platform))
    return provider is not None and all(t.title_field for t in provider.post_types())


def by_group(platforms: Iterable[Optional[str]]) -> dict[str, list[str]]:
    """The distinct networks of ``platforms`` by group, in their order (networks with no provider left out)."""
    from app.agents.shared.networks import canonical_platform

    out: dict[str, list[str]] = {}
    for platform in dict.fromkeys(canonical_platform(p) for p in platforms if p):
        group = group_of(platform)
        if group and platform:
            out.setdefault(group, []).append(platform)
    return out


__all__ = ["PICTURE", "TEXT", "VIDEO", "by_group", "group_of", "is_pin"]
