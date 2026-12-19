"""A thread part's character cap and length, as the platform capping it counts.

Split out of ``post_core.py`` (the 500-line cap) and re-exported there. One
answer for every reader of a part's cap: the thread planner's context, the
thread apply node's checks and ``apply_thread_edit_core``'s validation.
"""

from typing import Any, Optional


def thread_part_cap(state: Any, post_id: Optional[str] = None) -> tuple[Optional[int], Optional[str]]:
    """(per-part character cap, the platform it is) for a thread post; (None, None) uncapped.

    Each threading network's limit (X 280 / Threads 500 / Bluesky 300, the registry's),
    from the turn's destination, the selected account and the post's saved platform —
    the lowest wins. X's 280 binds unless
    the selected account is a Premium X one, which publishes long parts (the same
    rule as ``post_limits.platform_caps``).
    """
    from app.services.networks.registry import get_provider

    from app.agents.shared.networks import can_thread, canonical_platform
    from app.agents.tools.post_limits import content_platform_for_turn, post_server_limit, turn_account_platform

    post = _thread_target(state, post_id)
    platform = content_platform_for_turn(state, post)
    # The account the thread goes to: its own when not the chat's main one.
    account_platform = turn_account_platform(state, post)
    names = {
        canonical_platform(name) for name in (platform, account_platform)
        if name and can_thread(name)
    }
    if premium_x_account(state, post):
        names.discard("x")
    if not names:
        return None, None
    caps = {name: post_server_limit(state, post, name) or get_provider(name).text.limit for name in names}
    name = min(caps, key=caps.__getitem__)
    return caps[name], name


def thread_part_limit(state: Any, post_id: Optional[str] = None) -> Optional[int]:
    """Per-part character limit for the session's platform (see ``thread_part_cap``)."""
    return thread_part_cap(state, post_id)[0]


def premium_x_account(state: Any, post: Optional[dict[str, Any]] = None) -> bool:
    """The account the post goes to is a Premium X one: X's 280 per part does not bind it."""
    from app.agents.tools.post_limits import counting_platform, is_free_x_account, turn_account_platform

    return (counting_platform(turn_account_platform(state, post)) == "x"
            and not is_free_x_account(state, post))


def thread_counting_platform(state: Any, post_id: Optional[str]) -> Optional[str]:
    """Whose counting rule measures a part: the platform capping it, else the post's."""
    from app.agents.tools.post_limits import content_platform_for_turn, counting_platform

    return thread_part_cap(state, post_id)[1] or counting_platform(
        content_platform_for_turn(state, _thread_target(state, post_id)))


def thread_part_length(state: Any, post_id: Optional[str], text: str) -> int:
    """A part's length as ``thread_counting_platform`` counts it (X weighs a link 23,
    an emoji 2); plain characters where no platform is known."""
    from app.services.post_length import post_length

    return post_length(thread_counting_platform(state, post_id), (text or "").rstrip())


def _thread_target(state: Any, post_id: Optional[str]) -> Optional[dict[str, Any]]:
    posts = list(state.get("posts") or [])
    target_id = post_id or state.get("selected_post_id")
    selected = next((p for p in posts if p.get("id") == target_id), None)
    if selected is None and target_id is None and len(posts) == 1:
        selected = posts[0]
    return selected
