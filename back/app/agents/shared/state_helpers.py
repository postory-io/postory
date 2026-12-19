"""State display helpers shared across the graph engine's agents and nodes."""

import zoneinfo
from datetime import datetime, timezone
from typing import Any, Optional

from app.agents.generation_turn import turn_char_limit, turn_languages
from app.services.post_formats import PostFormatCard, chat_format


def _chat_now(state: Any = None) -> tuple[datetime, str]:
    """Now in the user's chat timezone (``_timezone``; UTC when unknown) and its name."""
    tz_name = state.get("_timezone") if state else None
    if tz_name:
        try:
            return datetime.now(zoneinfo.ZoneInfo(tz_name)), tz_name
        except (KeyError, ValueError, zoneinfo.ZoneInfoNotFoundError):
            pass
    return datetime.now(timezone.utc), "UTC"


def format_local_datetime_for_agent(state: Any = None) -> str:
    """Now for an agent's instructions, with its weekday: "Sun 2026-11-22 14:05 (Europe/Kyiv)" —
    the user's chat timezone, else UTC. A planner without the weekday mis-dated "Tuesday"."""
    now, name = _chat_now(state)
    return now.strftime("%a %Y-%m-%d %H:%M") + f" ({name})"


#: How many coming days a planner sees named with their weekday.
NEXT_DATES = 14


def next_dates_line(state: Any = None) -> str:
    """"NEXT DAYS: Mon 2026-11-23, Tue 2026-11-24, …" — the coming :data:`NEXT_DATES` dates with
    their weekdays, so a schedule or create planner turns "next Friday" into a date by reading,
    never by counting."""
    from datetime import timedelta

    today = _chat_now(state)[0].date()
    days = ", ".join((today + timedelta(days=n)).strftime("%a %Y-%m-%d") for n in range(1, NEXT_DATES + 1))
    return f"NEXT DAYS: {days}"


def get_config_list(state: Any, key: str) -> str:
    """Extract a display value from a state config list field.

    Handles backward compat: if value is a single dict (old sessions),
    treats it as a single-item list.
    """
    val = turn_languages(state) if key == "language" else state.get(key)
    if not val:
        return "not set"
    # Backward compat: single dict -> treat as one-item list
    if isinstance(val, dict):
        return val.get("name", "not set")
    if not isinstance(val, list):
        return "not set"
    names = [item.get("name", "???") for item in val if isinstance(item, dict)]
    return ", ".join(names) if names else "not set"


def get_post_type_display(state: Any) -> str:
    """The name of the chat's post format; "not set" without one, or with a removed one."""
    card = chat_format(state)
    return card.name if card else "not set"


def is_thread_post_type(state: Any) -> bool:
    """True when the chat's post format is a multi-part one."""
    card = chat_format(state)
    return bool(card and card.is_thread)


def _get_social_connection_field(state: Any, field: str) -> Any:
    """Get a field from _social_connection_data if available."""
    sc_data = state.get("_social_connection_data")
    if sc_data and isinstance(sc_data, dict):
        return sc_data.get(field)
    return None


def _get_bio_display(state: Any) -> str:
    """Get creator bio from social connection data for root agent context."""
    bio = _get_social_connection_field(state, "bio")
    if bio and isinstance(bio, str):
        return f"<user-provided-bio>\n{bio}\n</user-provided-bio>"
    return "not set"


def _get_niches_topics_display(state: Any) -> str:
    """Get niches & topics from social connection data for root agent context."""
    niches = _get_social_connection_field(state, "enriched_bio")
    if niches and isinstance(niches, str):
        return f"<user-provided-profile>\n{niches}\n</user-provided-profile>"
    return "not set"


def _get_char_limit_display(state: Any) -> str:
    """The config's char limit for a writer's config section, or "" when none is set."""
    limit = turn_char_limit(state)
    return f"up to {limit} characters" if limit else ""


def build_creator_config_display(state: Any, card: Optional[PostFormatCard] = None) -> str:
    """The config section for a writer (post-relevant fields only): each field the session sets, "" for none.
    An unset field is left out: a Home chat sets none, and the angle slots shape each post.
    ``card``: the post format this post is written in (``NormalizedPlan.post_format``) — the user's pick, so
    above the angle code deals and the guidelines' own list rule."""
    languages = get_config_list(state, "language")
    limit = _get_char_limit_display(state)
    lines = [
        *([f"Languages: {languages}"] if languages != "not set" else []),
        *([f"Post format: {card.name}. {card.instruction} The user picked this format: where it and your "
           "assigned angle, the mode rules or the guidelines differ on a post's shape, length or list markers, "
           "this format wins."] if card else []),
        *([f"Char limit: {limit}"] if limit else []),
    ]
    return "\n".join(lines)


def is_assistant_mode(state: Any) -> bool:
    """Check if the current session is in the consultant-only Assistant mode."""
    mode = state.get("mode")
    slug = mode.get("slug") if isinstance(mode, dict) else None
    name = mode.get("name", "").lower() if isinstance(mode, dict) else ""
    return slug == "assistant" or name == "assistant"


def is_assistant_surface(state: Any) -> bool:
    """True when this session is a legacy Account Assistant chat.

    That product left Postory: such a chat is still readable but takes no
    new turn (``routes/sessions_chat.send_message_route``). ``surface`` is the
    authority (written at session creation); the mode check is a back-compat
    fallback for sessions created before the surface split.
    """
    return state.get("surface") == "assistant" or is_assistant_mode(state)


# Posts-domain operating mode. Set at session creation (``studio_source``): "agent" by the
# Studio input, the others by the old Studio cards, feeds, MCP and Customize; the graph
# routes on it. ``None`` = a session created before the Studio cards existed — those
# chats were built on the full consultant, so they keep it (same as "assist").
STUDIO_SOURCES = ("idea", "link", "draft", "assist", "agent")
# The chats whose conversation goes to the full consultant (web / KB / post history,
# hand-off to the writer): the Studio input's, the Post assistant card's and legacy ones.
CONSULTANT_SOURCES = ("assist", "agent", None)


# A feed item's own title, summary and link (``services/feeds/studio.py`` writes them
# when it starts the item's session): the turn's source when the article itself
# cannot be read — a private address, a paywall, a bot block.
FEED_ITEM_KEY = "_feed_item"


def is_feed_item_turn(state: Any) -> bool:
    """The turn that writes a feed item's post: nobody typed its message, which carries a stranger's title and
    summary, so no reading of it may choose anything but one post (``route_mapper``, ``close_feed_item_plan``).
    A later message in that chat is the user's own."""
    return bool(state.get(FEED_ITEM_KEY)) and not state.get(AGENT_V2_TURN_KEY) and not state.get("posts")


def feed_item_source(state: Any, url: str) -> Optional[str]:
    """The feed item's own words as a source for ``url`` (its link), or None when the
    session is no feed item's, the link is another, or the item holds no text."""
    item = state.get(FEED_ITEM_KEY)
    if not isinstance(item, dict) or not url or item.get("url") != url:
        return None
    title = (item.get("title") or "").strip()
    summary = (item.get("summary") or "").strip()
    if not title and not summary:
        return None
    lines = ["A feed item. Its article could not be opened: write only from this title and summary."]
    if title:
        lines.append(f"Title: {title}")
    if summary:
        lines.append(f"\n{summary}")
    return "\n".join(lines)


#: The sources whose FIRST turn is their card's generation in today's graph (a feed item,
#: Customize; never a ``generate_post`` request's, always v2) and every later turn agent v2's — the one agent of the
#: Home chat (``agent_runner.agent_v2_turn``).
CARD_SOURCES = ("idea", "link", "draft")

#: Whether agent v2 serves this turn, written by the runner with the turn's user event whenever it
#: changes (``agent_runner``). A v2 turn runs in the agent mode whatever source the chat began
#: from: every gate below reads "agent" then (research, the consultant arm's reply tools), as the
#: Home chat's do — the one place a card chat's state differs from a Home chat's for them.
AGENT_V2_TURN_KEY = "_agent_v2_turn"


def get_studio_source(state: Any) -> Optional[str]:
    """The posts domain's operating mode this turn: "agent" on a v2 turn (``AGENT_V2_TURN_KEY``),
    else the source the chat was created with. The chat's own source (its label, the runner's
    gate): ``state["studio_source"]``."""
    if state.get(AGENT_V2_TURN_KEY):
        return "agent"
    src = state.get("studio_source")
    return src if isinstance(src, str) and src else None


def is_assist_source(state: Any) -> bool:
    """A Studio input chat, Post assistant mode or a legacy pre-Studio session:
    conversational CONSULT turns go to the full consultant with web / KB / post-history
    tools and it may hand off to the writer on its own. idea / link / draft are pure
    generation."""
    return get_studio_source(state) in CONSULTANT_SOURCES


def is_agent_source(state: Any) -> bool:
    """A chat started from the Studio input (one agent, no mode picked)."""
    return get_studio_source(state) == "agent"


def allows_research(state: Any) -> bool:
    """Whether this session may touch the web at all (consultant tool AND the CREATE
    planner's ``web_search_query``). Same gate as ``is_assist_source``."""
    return is_assist_source(state)


def platform_label(platform: Any) -> str:
    """The network's name with its best-known other name ("X (Twitter)"): the
    registry's name and its provider's first plain-word alias."""
    from app.agents.shared.networks import provider_of

    provider = provider_of(str(platform))
    if provider is None:
        return str(platform)
    name = provider.network_name
    alias = next((a for a in provider.aliases if a.isalpha() and a.casefold() != name.casefold()), None)
    return f"{name} ({alias.title()})" if alias else name


def selected_account_label(platform: Any, username: Any) -> str:
    """Only the selected account's platform and handle, with no inferred profile facts."""
    label = platform_label(platform) if platform else "unknown platform"
    handle = str(username).lstrip("@") if username else ""
    return f"{label} (@{handle})" if handle else label


#: Where the user connects an account and where they pick the chat's ones — the
#: front's names (nav "Channels" at /settings/channels; the composer's "Write for"
#: button, ``AccountStackPicker``).
CHANNELS_PAGE = "the Channels page (/settings/channels)"
CHANNELS_LINK = "[Channels](/settings/channels)"
CHAT_PICKER = 'the "Write for" button at the bottom left of the chat input box'


def build_connected_accounts_line(state: Any) -> str:
    """Every account the user has connected, the chat's marked.

    Asked "which accounts do I have connected?", the agent knew only the chat's main
    one and said it could not confirm any other while four were connected.
    """
    from app.agents.shared.connected_accounts import connected_accounts, connected_known
    from app.services.sessions.accounts import chat_account_ids

    accounts = connected_accounts(state)
    if not accounts and not connected_known(state):
        return ""  # the list could not be read: claim nothing either way
    if not accounts:
        return f"Connected accounts: none — the user connects one on {CHANNELS_PAGE}."
    chat = chat_account_ids(state)
    listed = []
    for account in accounts:
        label = selected_account_label(account.get("platform"), account.get("username"))
        if account.get("id") in chat:
            label += " — main account of this chat" if account.get("id") == chat[0] else " — in this chat"
        listed.append(label)
    return (
        f"Connected accounts ({len(accounts)}, every one the user has on Channels): {'; '.join(listed)}. "
        f"The chat's accounts are chosen with {CHAT_PICKER}; more connect on {CHANNELS_PAGE}."
    )


def build_selected_account_line(state: Any) -> str:
    """Factual account identity for every conversation surface: the chat's main
    account, then every connected one."""
    connected = build_connected_accounts_line(state)
    connected = f"\n{connected}" if connected else ""
    if not state.get("social_connection_id"):
        return f"Selected account: none selected in this chat.{connected}"
    account = selected_account_label(
        state.get("social_connection_platform"), state.get("social_connection_username")
    )
    return (
        f"Selected account: {account}. Of this account you know only its platform and handle "
        "and the bio/niches above; of the other connected accounts only their platform and "
        "handle. Where those say 'not set', tell the user you can't see a bio or profile "
        f"description.{connected}"
    )


# Re-export preference helpers for backward compatibility
from app.agents.shared.preference_helpers import (  # noqa: F401
    build_assistant_preferences_display,
    build_writer_preferences_display,
)
