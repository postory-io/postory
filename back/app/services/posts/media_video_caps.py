"""A draft's video byte cap and its refusal — split out of ``media_from_url``
(its 500-line cap); every media path reads them here: the
URL tool, the upload card, the library attach and ``/api/v1/media``.

The cap is each network's provider's (``registry.attachment_limits``), the
smallest of a draft's accounts' (``media_url_rules.rule_targets``); a download
runs under the plan's cap when that one binds.
"""

from __future__ import annotations

from typing import Optional

from app.models.user import User
from app.services import plan_limits
from app.services.networks import registry
from app.services.networks.base import size_label


def _video_limit(platform) -> int:
    """The platform's video byte cap — the smallest of a draft's accounts'
    (``rule_targets``): its provider's, capped by the upload's
    (``registry.attachment_limits``), the number the composer and preflight
    hold it to. A draft with no account (or off the registry) is held to X's,
    as it always was. Read at call time (tests patch a provider's media)."""
    if not isinstance(platform, str):
        return min(_video_limit(target.platform) for target in platform)
    provider = registry.PROVIDERS.get(platform) or registry.PROVIDERS["x"]
    return registry.attachment_limits(provider)["max_video_bytes"]


def _audio_limit(platform) -> int:
    """The byte cap an audio download runs under: the smallest of the draft's
    accounts' that take audio (``registry.attachment_limits``), else the upload's
    own (``media_types.MAX_AUDIO_SIZE``) — a network without audio refuses the
    file by its rule at the sniff, before any body is read."""
    from app.services.media_types import MAX_AUDIO_SIZE

    targets = [platform] if isinstance(platform, str) else [target.platform for target in platform]
    caps = [
        registry.attachment_limits(registry.PROVIDERS[name])["max_audio_bytes"]
        for name in targets if name in registry.PROVIDERS
    ]
    return min([cap for cap in caps if cap] or [MAX_AUDIO_SIZE])


def _too_large_for(exc, platform):
    """A video over some accounts' caps, on a draft with several, names each
    of them (``accounts_refusing``, as the media rules do). Returns ``exc``.
    The file itself is too large, so its hint is a new file's
    (``media_url_rules.multi_hint``)."""
    if isinstance(platform, str) or len(platform) == 1 or getattr(exc, "kind", "video") != "video":
        return exc
    from app.mcp.accounts import platform_name
    from app.services.posts.media_url_rules import multi_hint

    refusing = [
        {"label": target.label, "platform": target.platform, "code": "video_too_large",
         "message": f"{platform_name(target.platform)} takes videos up to {size_label(_video_limit(target.platform))}"}
        for target in platform if _video_limit(target.platform) < exc.seen
    ]
    if refusing:
        exc.fields.update(accounts_refusing=refusing, **multi_hint(True))
    return exc


def _video_caps(user: User, platform="x") -> tuple[int, Optional[int]]:
    """``(cap, plan_cap)`` — the byte cap a video download runs under, and the
    plan's own cap when it is the binding one (so an overrun is the plan's
    structured limit, as on the web), else None."""
    limit = _video_limit(platform)
    plan_cap = (
        plan_limits.video_size_limit(user)
        if plan_limits.enforcement_active(user)
        else None
    )
    if plan_cap is not None and plan_cap < limit:
        return plan_cap, plan_cap
    return limit, None
