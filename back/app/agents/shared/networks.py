"""The network registry as the agents read it.

Every network fact an agent uses — which networks there are, their order and
names, aliases, who threads — comes from ``services/networks`` through here, read
at call time, so a new network needs only its registry entry. A network in
preview (``release``, TikTok and Google Business Profile until
their platforms approve them) is a provider only in a turn of an admin or app reviewer (the turn's
``registry.acting_user``, set by ``agent_runner.run_agent``); for anyone else, and
outside a turn, it is writing-only — Studio writes for it
(``catalog.WRITING_ONLY_LIMITS``) but finds no provider for it.
"""

from __future__ import annotations

from typing import Optional

from app.services.networks.base import NetworkProvider
from app.services.networks.catalog import WRITING_ONLY_LIMITS
from app.services.networks.registry import PROVIDERS, acting_user, network_available


def _open(provider: Optional[NetworkProvider]) -> Optional[NetworkProvider]:
    """``provider`` unless it is in preview and this turn's user may not use it
    (writing-only for them)."""
    if provider is None or not network_available(acting_user(), provider.platform):
        return None
    return provider


def providers(*, publishing: bool = False) -> list[NetworkProvider]:
    """Every provider open to this turn's user in the registry's order (X, Threads, Bluesky, then the
    rest); ``publishing``: paused networks left out."""
    ordered = sorted(PROVIDERS.values(), key=lambda p: (p.order, p.platform))
    return [p for p in ordered if _open(p) and not (publishing and p.paused)]


def platforms() -> tuple[str, ...]:
    """Every provider's platform name, in the registry's order."""
    return tuple(p.platform for p in providers())


def destination_platforms() -> tuple[str, ...]:
    """Every network a post may be written for: the providers, then the writing-only ones."""
    names = platforms()
    return names + tuple(name for name in WRITING_ONLY_LIMITS if name not in names)


def every_platform() -> tuple[str, ...]:
    """Every registry provider's platform name, a preview one too, whoever asks, in the registry's order (no
    writing-only name). For a schema fixed at import (``route_decision.AccountPlatform``): outside a turn
    :func:`platforms` holds no preview network, so the router's ``account_platform`` dropped YouTube, TikTok,
    Pinterest and Google Business (the cause fixed for PostPlan). Who may use one is checked
    at call time (``route_decision.parse_account_platform``)."""
    return tuple(p.platform for p in sorted(PROVIDERS.values(), key=lambda p: (p.order, p.platform)))


def every_destination_platform() -> tuple[str, ...]:
    """Every network a post may ever be written for, whoever asks: every provider, a preview one too, then the
    writing-only ones. For a schema fixed at import (``pipeline/schemas.DestinationPlatform``): outside a turn
    :func:`destination_platforms` holds no preview network, so an admin's "on YouTube" was dropped there and the
    post went to the chat's default accounts. Who may write for one is checked at call
    time (``post_limits.validated_destination``)."""
    names = every_platform()
    return names + tuple(name for name in WRITING_ONLY_LIMITS if name not in names)


def canonical_platform(name: Optional[str]) -> Optional[str]:
    """``name`` as the registry spells it ("twitter" is "x", by the provider's
    aliases); an unknown name lower-cased; None for an empty one."""
    key = str(name or "").strip().casefold()
    if not key:
        return None
    if key in PROVIDERS:
        return key
    for provider in PROVIDERS.values():
        if key in provider.aliases:
            return provider.platform
    return key


def provider_of(name: Optional[str]) -> Optional[NetworkProvider]:
    """The provider of ``name`` (an alias too), or None (a preview network too)."""
    return _open(PROVIDERS.get(canonical_platform(name) or ""))


def network_name(platform: Optional[str], default: str = "This network") -> str:
    """The network's name in a sentence ("LinkedIn", "YouTube"): the registry's own for any
    network in it, a preview one too (the name is copy, not access); else title-cased."""
    provider = PROVIDERS.get(canonical_platform(platform) or "")
    if provider is not None:
        return provider.network_name
    return str(platform).strip().title() if platform else default


def account_handle(platform: Optional[str], username: Optional[str]) -> str:
    """An account as a reply names it: "@me" on a network of handles (its provider's ``handle_pattern``),
    the name as it is on one of names (LinkedIn: "Jane Doe", never "@Jane Doe"); "" for none."""
    name = str(username or "").strip().removeprefix("@")
    if not name:
        return ""
    provider = PROVIDERS.get(canonical_platform(platform) or "")
    return name if provider is not None and not provider.handle_pattern else f"@{name}"


def platform_names(platform: Optional[str]) -> tuple[str, ...]:
    """The names a user writes ``platform`` by: the registry's ``network_name`` ("Threads", "X") and
    the provider's ``aliases`` ("twitter"); () for a network not in the registry."""
    provider = PROVIDERS.get(canonical_platform(platform) or "")
    if provider is None:
        return ()
    return tuple(dict.fromkeys(n for n in (provider.network_name, *provider.aliases) if n))


def can_thread(platform: Optional[str]) -> bool:
    """Whether the network takes a thread (``threads_util.can_thread``, the registry's)."""
    from app.services.threads_util import can_thread as registry_can_thread

    return registry_can_thread(canonical_platform(platform))


def join_parts(parts: list[str]) -> str:
    """A thread's parts as one post: each part its own paragraph."""
    return "\n\n".join(part.strip() for part in parts if part and part.strip())
