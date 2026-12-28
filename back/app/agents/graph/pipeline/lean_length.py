"""A new post's length: the user's number holds as a hard limit, a network's maximum is a
maximum, never a target, and the 500 ceiling is only for a post whose network or X tier is unknown. Our ceiling
(``char_limit_is_default``) and what the network delivers (``NormalizedPlan.delivery_limit``) are two things: a paid
X account has no ceiling and no target, only X's 25,000, which no saved post may pass.
"""

from __future__ import annotations

from typing import Any, Optional

from app.agents.graph.pipeline.schemas import NormalizedPlan, PostPlan, WriterOutput
from app.agents.shared.networks import canonical_platform, network_name, provider_of
from app.agents.tools.post_limits import (
    LENGTH_BY_EYE, check_char_violation, counting_note, effective_char_target, platform_caps,
    turn_account_platform, x_account_limit,
)
from app.agents.generation_turn import turn_char_limit
from app.services.post_formats import PostFormatCard

#: A network's maximum up to this keeps the writers' "aim for 20 under it": drafts miss it by a few characters.
#: Above it that line reads as a target.
ROOM_CAP = 500


def keeps_room(limit: Optional[int], network: bool) -> bool:
    """Whether a writer is told to aim 20 under ``limit``: the user's number, or a tight network maximum."""
    return limit is None or not network or limit <= ROOM_CAP


def is_network_limit(limit: Optional[int], *numbers: Any) -> bool:
    """``limit`` is the network's, none of ``numbers`` (the user's, the chat's Length, the post format's)."""
    return limit is not None and limit not in {int(n) for n in numbers if n is not None}


def _network_cap(state: Any, content_platform: Optional[str], post: Optional[dict]) -> Optional[tuple[int, str]]:
    """``(characters, network name)`` of the lowest maximum a post there may have; a preview network's too, which
    Studio only writes for (no provider for this user, so ``platform_caps`` has none)."""
    from app.services.networks.catalog import WRITING_ONLY_LIMITS

    caps = list(platform_caps(state, content_platform, post))
    for platform in {canonical_platform(turn_account_platform(state, post)), canonical_platform(content_platform)}:
        if platform in WRITING_ONLY_LIMITS and provider_of(platform) is None:
            caps.append((WRITING_ONLY_LIMITS[platform], network_name(platform)))
    return min(caps) if caps else None


def _paid_x_limit(state: Any, post: Optional[dict]) -> Optional[int]:
    """X's long-post maximum when the post goes to an X account known to be paid, else None."""
    from app.services.networks.registry import get_provider

    premium = get_provider("x").text.premium_limit
    return premium if premium and x_account_limit(state, post) == premium else None


def _shared_cap(state: Any, content_platform: Optional[str]) -> Optional[tuple[int, str]]:
    """``(characters, network name)`` of the shortest network one shared text goes to beside ``content_platform``
    (the turn's other networks, ``TURN_ALSO_KEY``), or None with no other network. X counts at its free limit unless
    the account taken there is known to be paid (one text for X, Threads and Bluesky is written to fit
    them all, never a LinkedIn-length text split into a five-part Bluesky thread)."""
    from app.agents.tools.post_limits import TURN_ALSO_KEY, TURN_DESTINATION_ACCOUNT_KEY

    also = [canonical_platform(p) for p in state.get(TURN_ALSO_KEY) or []]
    others = [p for p in dict.fromkeys(also) if p and p != canonical_platform(content_platform)]
    if not others:
        return None
    pick = state.get(TURN_DESTINATION_ACCOUNT_KEY) or {}
    limits = {p.get("platform"): p.get("text_limit") for p in pick.get("also") or [] if isinstance(p, dict)}
    caps = []
    for platform in others:
        provider = provider_of(platform)
        if provider is None:
            continue
        if provider.text.premium_limit is not None and (limits.get(platform) or 0) > provider.text.limit:
            continue  # a paid X account: no ceiling of ours
        caps.append((provider.text.limit, provider.network_name))
    return min(caps) if caps else None


def lean_lengths(
    state: Any, plan: PostPlan, content_platform: Optional[str], card: Optional[PostFormatCard],
    post: Optional[dict], base: tuple[Optional[int], Optional[str], bool],
) -> dict[str, Any]:
    """``NormalizedPlan``'s length fields; ``base``: ``planner._char_limit``'s answer."""
    limit, desc, is_default = base
    cap, paid = _network_cap(state, content_platform, post), _paid_x_limit(state, post)
    if cap and (limit is None or is_default or limit > cap[0]):
        limit, desc, is_default = cap[0], f"{cap[1]} platform limit ({cap[0]} chars)", False
    elif paid and (is_default or (limit is not None and limit > paid)):
        limit, desc, is_default = None, None, False  # no ceiling of ours, no number to aim at
    delivery = cap[0] if cap else paid
    shared = None if (plan.per_network or plan.user_char_limit is not None or plan.user_char_target is not None
                      or plan.is_thread or plan.slides) else _shared_cap(state, content_platform)
    if shared and (limit is None or is_default or limit > shared[0]):
        limit, desc, is_default = shared[0], (f"{shared[1]} limit ({shared[0]} chars): one text for every network of "
                                              "this post, so it fits the shortest"), False
    return {
        "char_limit": limit, "char_limit_desc": desc, "char_limit_is_default": is_default,
        "char_target": effective_char_target(
            plan.user_char_target, delivery if limit is None else limit, is_default),
        "delivery_limit": delivery,
        "char_limit_is_network": is_network_limit(
            limit, plan.user_char_limit, turn_char_limit(state), card.max_chars if card else None) and not is_default,
    }


def enforced_limit(norm: NormalizedPlan) -> tuple[Optional[int], Optional[str]]:
    """``(characters, description)`` each attempt is checked against: the post's limit, else what its network delivers."""
    if norm.char_limit is not None or norm.delivery_limit is None:
        return norm.char_limit, norm.char_limit_desc
    return norm.delivery_limit, f"{network_name(norm.content_platform)} platform limit ({norm.delivery_limit} chars)"


def over_delivery(norm: NormalizedPlan, texts: list[str]) -> bool:
    """A post or part is longer than its network delivers: never saved, whatever check gave up on it."""
    limit = norm.delivery_limit
    return limit is not None and any(check_char_violation(t, limit, norm.content_platform) for t in texts)


def saved_texts_over(norm: NormalizedPlan, out: Optional[WriterOutput]) -> bool:
    from app.agents.graph.pipeline.post_runs import _saved_output  # post_runs imports this module

    if out is None or norm.delivery_limit is None:
        return False
    content, parts = _saved_output(norm, out)
    return over_delivery(norm, parts or [content])


def length_section(norm: NormalizedPlan) -> str:
    """The create brief's length section where the user named no approximate length and no number of theirs is the
    limit ("" for none): the network's maximum, our ceiling, or no length at all."""
    per = "part" if norm.is_thread else "post"
    if norm.char_limit is None:
        return ("" if norm.delivery_limit is None else
                f"## Length\n{network_name(norm.content_platform)} takes long posts from this account: no length is "
                "set, the content decides it.")
    if norm.char_limit_is_default:
        return (f"## Character limit\nHARD CEILING: this {per} must not exceed {norm.char_limit} characters, a "
                "maximum, never a target: the content decides the length.")
    room = (f" Aim for under {max(norm.char_limit - 20, 1)} to be safe: content over the limit is rejected."
            if keeps_room(norm.char_limit, True) else " Content over it is rejected.")
    return (f"## Character limit\nThe {per} must be at most {norm.char_limit} characters ({norm.char_limit_desc}): a "
            "maximum, never a target, the content decides the length. "
            f"{LENGTH_BY_EYE}{counting_note(norm.content_platform)}{room}")
