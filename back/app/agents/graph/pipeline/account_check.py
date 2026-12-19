"""ACCOUNT_CHECK branch: "look at this account", not "write about it".

Users paste a bare handle, or ask in any language whether their account is
restricted. Without this route the request landed in CREATE and came back as
three posts *about* the handle (in one production session, three posts mocking
the user's own username). Postory checks no account.

This node answers deterministically: it says so, names where such checks are done when this edition has such a
place (``edition_text.account_checker``), and offers what Postory has instead (Analytics). No LLM call.
"""

from __future__ import annotations

import logging
from typing import Any

from google.adk.agents.context import Context
from google.adk.events import Event

from app.agents.graph.pipeline.usage_state import mark_noop
from app.agents.graph.reply_language import is_ukrainian
from app.agents.shared.creator_profile import looks_like_bare_handle
from app.agents.shared.networks import canonical_platform, provider_of
from app.edition_text import account_checker

logger = logging.getLogger(__name__)

ACCOUNT_CHECK_NODE = "account_check"

# The platform of the account the user asked to check, when they named it: the
# router's ``RouteDecision.account_platform``, kept by ``route_mapper``.
ACCOUNT_PLATFORM_KEY = "_account_platform"

def _platform_alias(value: str) -> str:
    """The registry's name of a platform ("twitter" is "x"), "" when unset."""
    return canonical_platform(value) or ""


def _no_analytics(platform: str) -> str:
    """The network's name when Postory reads no stats back from it (its registry
    ``analytics`` capability is not available), else ""."""
    provider = provider_of(platform)
    if provider is None or provider.capability_state(None, "analytics") == "available":
        return ""
    return provider.network_name


_COPY = {
    "en": {
        "intro_handle": (
            "Looks like you want me to check **@{handle}**. I'm Postory's agent: I "
            "create, schedule and publish posts. Postory does not check accounts"
            "{elsewhere}.{can_do}"
        ),
        "intro": (
            "I'm Postory's agent: I create, schedule and publish posts. Postory does "
            "not check accounts{elsewhere}.{can_do}"
        ),
        "elsewhere": " — **[{name}]({url})** does",
        "can_do": " What Postory can do:",
        # A negative line reads as its own paragraph, never under "What Postory can do:".
        "no_analytics": "\nPostory publishes to {network} but reads no stats back from it, so there are no {network} analytics here.",
        "analytics": (
            "- **[Analytics](/analytics)** — view your posts and engagement.\n"
        ),
        # The chat's selected one, as uk says: the user may have more connected.
        "connected": "\nThe account selected in this chat is **@{handle}**.",
        "outro": "\nAnd if you'd rather I wrote something instead, just tell me the topic.",
    },
    "uk": {
        "intro_handle": (
            "Ви хочете перевірити **@{handle}**. Я агент Postory: створюю, планую й "
            "публікую пости. Postory не перевіряє акаунти"
            "{elsewhere}.{can_do}"
        ),
        "intro": (
            "Я агент Postory: створюю, планую й публікую пости. Postory не перевіряє "
            "акаунти{elsewhere}.{can_do}"
        ),
        "elsewhere": " — це робить **[{name}]({url})**",
        "can_do": " Що є в Postory:",
        "no_analytics": "\nPostory публікує в {network}, але не отримує звідти статистики, тож аналітики {network} тут немає.",
        "analytics": (
            "- **[Аналітика](/analytics)** — переглядайте свої пости та взаємодії.\n"
        ),
        "connected": "\nВибраний акаунт — **@{handle}**.",
        "outro": "\nЯкщо потрібен пост, напишіть тему — допоможу його скласти.",
    },
}


def build_account_check_reply(state: Any) -> str:
    """What we can actually check, and where. Platform-aware, never invented."""
    handle = state.get("social_connection_username")
    message = state.get("_turn_message") or ""
    named_platform = state.get(ACCOUNT_PLATFORM_KEY) or ""
    connected_platform = _platform_alias(state.get("social_connection_platform") or "")
    platform = _platform_alias(named_platform) or connected_platform
    asked_handle = message.strip().lstrip("@").split("@")[0] if looks_like_bare_handle(message) else ""
    # The pinned uk copy when the turn's reply is Ukrainian (the router's
    # reply_language); every other language gets the English copy.
    copy = _COPY["uk" if is_ukrainian(state) else "en"]

    checker = account_checker()
    elsewhere = copy["elsewhere"].format(name=checker[0], url=checker[1]) if checker else ""
    # Analytics covers the networks whose registry ``analytics`` is available; the
    # rest (LinkedIn) publish only: no "What Postory can do:" over that line.
    no_analytics = _no_analytics(platform)
    can_do = "" if no_analytics else copy["can_do"]
    lines: list[str] = []
    if asked_handle:
        lines.append(copy["intro_handle"].format(handle=asked_handle, elsewhere=elsewhere, can_do=can_do))
    else:
        lines.append(copy["intro"].format(elsewhere=elsewhere, can_do=can_do))
    lines.append(copy["no_analytics"].format(network=no_analytics) if no_analytics else copy["analytics"])

    if handle and (not named_platform or platform == connected_platform):
        lines.append(copy["connected"].format(handle=handle))
    lines.append(copy["outro"])
    return "\n".join(lines)


def account_check_node(ctx: Context, node_input: Any):
    """Answer an account-inspection request with the real tools. No generation."""
    message = ctx.state.get("_turn_message") or ""
    logger.info("[GRAPH:account_check] answering account-check intent: %s", message[:120])
    # Deterministic reply, no model call — never charge a generation for it.
    mark_noop(ctx.state)
    return Event(message=build_account_check_reply(ctx.state))
