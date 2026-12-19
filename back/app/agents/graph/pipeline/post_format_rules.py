"""The chat's post format on the posts this turn writes: which card governs a post, its
limit, and "one post, not a thread" over the Thread format. The cards: ``services/post_formats``."""

from __future__ import annotations

from typing import Any, Optional, Sequence

from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.shared.turn_quotes import words_in_order_this_turn
from app.agents.tools.post_limits import fitting_format
from app.services.post_formats import PostFormatCard, chat_format


def single_post_asked(state: Any, plan: PostPlan) -> bool:
    """The user asked this turn for one post instead of a thread: the planner's field under its quote."""
    return bool(plan.single_post and words_in_order_this_turn(state, plan.single_post_quote, asked_ok=True))


def governing_format(
    state: Any, plan: PostPlan, *, is_thread: bool, named_length: bool, keep_wording: bool = False,
    carousel: bool = False, adds_to_post: bool = False, edited: Sequence[Any] = (), platform: Optional[str] = None,
) -> tuple[Optional[PostFormatCard], Optional[PostFormatCard]]:
    """``(the card the writer follows, the card whose limit holds the post)``.

    None for either: the user's own text formatted, kept word for word or written back toward, a carousel, a
    Thread format on a single post, a one-post format on a thread. ``edited``: the current parts of each post
    this turn only changes (a correction, added details): its limit holds only those that already fit it, and a
    post one of them does not fit keeps its own shape. ``adds_to_post``: the post's words stay, so only the limit
    it already keeps. ``named_length``: a number in this turn's message wins over the card's.
    """
    card = chat_format(state)
    if (card is None or keep_wording or carousel or plan.sub_mode == "FORMAT" or plan.closer_to_original
            or (card.is_thread and not is_thread) or (card.max_chars is not None and is_thread)):
        return None, None
    if card.max_chars is not None and not all(fitting_format(state, parts, platform) for parts in edited):
        return None, None
    limit = card if card.max_chars is not None and not named_length else None
    return (None if adds_to_post else card), limit


def version_format(
    state: Any, texts: Sequence[Any], platform: Optional[str] = None,
) -> tuple[Optional[PostFormatCard], Optional[int]]:
    """``build_versions``' ``(card, format_limit)`` for a post this turn changed or copied (``texts``: its parts
    now, and before the change): a limit only where every one of them keeps it; a list stays a list."""
    card = chat_format(state)
    if card is None or card.is_thread:
        return None, None
    if card.max_chars is None:
        return card, None
    fits = bool(texts) and all(fitting_format(state, parts, platform) for parts in texts)
    return (card, card.max_chars) if fits else (None, None)
