"""What the frontend and API clients read about the networks.

``networks_catalog`` is the body of ``GET /api/networks`` and of
``back/contracts/networks.json``: every provider's rules as plain data.
``connection_facts`` is one account's view of them, computed once here so the
X tier logic (280 free / 25,000 Premium) never has a frontend copy.
"""

from __future__ import annotations

from dataclasses import fields
from typing import Any

from app.services.cloud_accounts import channels_page, offered
from app.services.networks.base import Capabilities, NetworkProvider, account_tier
from app.services.networks.capability_copy import capabilities_copy
from app.services.networks.registry import (
    PROVIDERS, auth_variants_here, connects_on_cloud, describe, network_available, platforms,
)
from app.services.post_length import is_x_known_free, is_x_premium, mastodon_url_chars


def writing_only_limits(user: Any = None) -> dict[str, int]:
    """The networks Studio writes for that ``user`` may not connect or publish
    to — each preview network not open to them (``network_available``) — and
    their text limit. No user: every preview network."""
    return {name: PROVIDERS[name].text.limit for name in platforms()
            if PROVIDERS[name].preview_writing and not network_available(user, name)}


#: What a user without preview access writes for only (Instagram, Facebook
#: until Meta approves them): the agents and MCP, which act for no one user.
WRITING_ONLY_LIMITS: dict[str, int] = writing_only_limits()

CAPABILITY_NAMES: tuple[str, ...] = tuple(f.name for f in fields(Capabilities))


def networks_catalog(user: Any = None) -> dict[str, Any]:
    """Every network's text, media, capability and settings rules, and the
    words of each capability and its refusal. A preview network only for a
    ``user`` it is open to (``network_available``): with no user — the frozen
    contract — the public ones alone."""
    return {
        # In the providers' own order (X, Threads, Bluesky, then the rest).
        "networks": [
            {**describe(name), "auto_post_types": auto_post_types(PROVIDERS[name]),
             **_where_it_connects(user, name)}
            for name in sorted(PROVIDERS, key=lambda n: (PROVIDERS[n].order, n))
            if network_available(user, name)
        ],
        "writing_only_limits": writing_only_limits(user),
        # How each capability and its refusal read (en, uk): one table for the
        # composer, the server, MCP and Studio (``capability_copy``).
        "capabilities_copy": capabilities_copy(),
        **({"cloud_offer": offer} if (offer := cloud_offer(user)) else {}),
    }


def _where_it_connects(user: Any, name: str) -> dict[str, Any]:
    """``connect_page``: Postory Cloud's page, for what a linked copy has no app for. ``auth_variants``: the
    ways that work here, when some of the network's do not — the others go to ``connect_page``, or nowhere."""
    if connects_on_cloud(user, name):
        return {"connect_page": channels_page()}
    here = auth_variants_here(PROVIDERS[name])
    if len(here) == len(PROVIDERS[name].auth_variants()):
        return {}
    return {"auth_variants": here, **({"connect_page": channels_page()} if name in offered(user) else {})}


def cloud_offer(user: Any) -> dict[str, Any] | None:
    """The networks ``user`` could connect by linking this copy to Postory Cloud (``cloud_link.offer``)."""
    from app.services.cloud_link.offer import for_user

    return for_user(user)


def auto_post_types(provider: NetworkProvider) -> list[dict[str, Any]]:
    """What an unchosen post type falls to, as steps by part 1's attachment
    count: read off the provider's own ``effective_post_type`` for every count
    a part can carry, so the composer follows the send's rule with no copy of it."""
    top = max([provider.media.max_items_per_part, *(t.max_items for t in provider.post_types())])
    steps: list[dict[str, Any]] = []
    for count in range(top + 1):
        kind = provider.effective_post_type(None, count)
        if not steps or steps[-1]["post_type"] != kind:
            steps.append({"min_items": count, "post_type": kind})
    return steps


def text_tier(provider: NetworkProvider, account: Any) -> str | None:
    """``premium`` / ``free`` / ``unknown`` for a network with a paid tier, else None.

    ``unknown`` is an account whose subscription is not read yet: written for
    at the base limit, refused only past the premium one (``TextRules``).
    """
    if provider.text.premium_limit is None:
        return None
    verified_type, subscription_type = account_tier(account)
    if is_x_premium(verified_type, subscription_type):
        return "premium"
    if is_x_known_free(verified_type, subscription_type):
        return "free"
    return "unknown"


def connection_facts(account: Any) -> dict[str, Any]:
    """Per-account overrides for the connector response. Unknown networks use its null defaults."""
    provider = PROVIDERS.get(getattr(account, "platform", None) or "")
    if provider is None:
        return {}
    text_limits = {
        "limit": provider.text.advise_limit(account),
        "publish_limit": provider.text.publish_limit(account),
        "tier": text_tier(provider, account),
    }
    if provider.text.counting == "mastodon_weighted":
        text_limits["url_chars"] = mastodon_url_chars(account)
    states = {name: provider.capability_state(account, name) for name in CAPABILITY_NAMES}
    return {"text_limits": text_limits, "capability_states": states, "media_item_limit": provider.media_item_limit(account)}


def delivery_post_type(platform: str | None, resolved_parts: Any, post: Any, connection_id: Any) -> str | None:
    """The kind of post a delivery sends where its network has several
    (``post_types``: Instagram's post, carousel, reel, story; Facebook's post,
    reel): the one its send froze (``resolved_parts[0]``'s ``network_settings``
    — an approved row, or the record a sent row keeps), else the post's stored
    setting for the account, else what part 1's media make it
    (``effective_post_type``: an unchosen Instagram post of 2+ items is a
    carousel). None for a network with one kind of post or off the registry."""
    provider = PROVIDERS.get(platform or "")
    if provider is None or "post_type" not in provider.setting_keys():
        return None
    kinds = [t.id for t in provider.post_types()]
    if len(kinds) < 2:
        return None
    snapshot = (resolved_parts or [{}])[0]
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    entry = (getattr(post, "per_connection_settings", None) or {}).get(str(connection_id)) or {}
    value = (snapshot.get("network_settings") or {}).get("post_type") or entry.get("post_type")
    if value in kinds:
        return value
    ids = {str(i) for i in snapshot.get("media_ids") or []}
    if snapshot and (len(ids) != 1 or platform != "tiktok"):
        return provider.effective_post_type(None, len(ids))
    uploaded = [m for m in (getattr(post, "media", None) or []) if getattr(m, "status", None) == "uploaded"
                and (not snapshot or str(getattr(m, "id", None)) in ids)]
    kind = getattr(uploaded[0], "media_type", None) if uploaded else None
    return provider.effective_post_type(None, len(ids) if snapshot else len(uploaded), kind)
