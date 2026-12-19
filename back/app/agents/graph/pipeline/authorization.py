"""Deterministic authorization for destructive actions on a session's posts.

Every branch that can destroy a user's work resolves the request with an LLM
planner, and every planner reads material the user did not write: extracted page
content, web-search results, and the bodies of the posts themselves (which may be
pasted text). A plan is therefore a *suggestion*, never an authorization — text
that arrives inside the payload must not be able to spend the user's work.

The checks, none of which injected content can influence:

* :func:`wipe_authorized` — an unbounded wipe runs only on a click: the Recreate
  button (``intent="recreate"``) or the archive offer's button (``intent="archive_posts"``
  with its offer's id, ``archive_offer.archive_confirmed_node``). No text authorizes it
  not the user's typed words either, which may be a pasted draft. A
  typed "replace them all" gets the turn without the wipe plus the offer
  (:func:`offer_archive`), whose click is the second turn. Every other typed archive
  is an offer too, and nothing ever deletes a post forever: that is the
  user's own act in their Archive.
* :func:`scope_to_selection` — a bare command with a post selected means THAT
  post, so a plan that fans out across the board is narrowed back to the
  selection unless the planner quotes this turn's words naming other targets.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Iterable, Literal, Optional, TypeVar

from app.agents.shared.selection import stored_ids
from app.agents.shared.turn_quotes import quoted_this_turn
from app.agents.shared.constants import (
    RECREATE_INTENT,
    TURN_INTENT_KEY,
)

logger = logging.getLogger(__name__)

# The router's read of the current command (``RouteDecision.asks_to_replace_all``),
# kept by ``route_mapper``: whether the user asked to replace or remove EVERY post.
# It only decides whether the offer button shows; it never archives anything.
ASKS_TO_REPLACE_ALL_KEY = "_asks_to_replace_all"


def button_intent(state: Any) -> Optional[str]:
    """What a button sent this turn ("recreate", "archive_posts", …), else None."""
    return state.get(TURN_INTENT_KEY) or None


def wipe_authorized(state: Any) -> bool:
    """True only for the Recreate button with no post selected.

    ``archive_first="all"`` / ``archive_all`` are chosen by a planner that reads
    untrusted content, and the user's own message may be pasted text, so neither
    can authorize a wipe. With a post selected, Recreate means that post; with
    several, never the board (the send refuses that turn: ``sessions.chat``).
    """
    return button_intent(state) == RECREATE_INTENT and not stored_ids(state)


def offer_archive(state: Any, post_ids: Iterable[str], kind: Literal["create", "manage"]) -> int:
    """Offer the archive of the board posts ``post_ids`` when the user asked in words to replace
    or remove every post (``archive_offer.make_offer``).

    Returns how many posts the offer covers (0 = no offer: the router read no
    replace-all request, or nothing was on the board).
    """
    from app.agents.graph.pipeline.archive_offer import board_entry, make_offer

    wanted = [str(i) for i in post_ids if i]
    if not wanted or not state.get(ASKS_TO_REPLACE_ALL_KEY):
        return 0
    board = {str(p.get("id")): p for p in state.get("posts") or [] if isinstance(p, dict)}
    return make_offer(state, [board_entry(state, board[i]) for i in wanted if i in board], kind)


T = TypeVar("T")


def scope_to_selection(
    state: Any,
    operations: list[T],
    post_id_of: Callable[[T], Optional[str]],
    *,
    branch: str,
    target_quote: Optional[str] = None,
) -> list[T]:
    """Narrow a multi-post plan to the selected posts when the user named no other.

    With a post selected, "remove it" / "make it shorter" means that post; with
    several selected, those posts (``agents/shared/selection``). A
    planner handed the whole board sometimes answered by touching all of them —
    the single most destructive way to misread a two-word command. If the user
    did name other targets ("both", "all", "the second"), the planner quotes those
    words (``target_quote``) and, when the quote is this turn's, the plan is left
    alone. A missing quote narrows: the safe direction (the user repeats).
    """
    selected = set(stored_ids(state))
    if not selected or len(operations) < 2:
        return operations
    if quoted_this_turn(state, target_quote):
        return operations
    if not any(post_id_of(op) in selected for op in operations):
        return operations
    scoped = [op for op in operations if post_id_of(op) in selected]
    if len(scoped) < len(operations):
        logger.warning(
            "[GRAPH:%s] selection %s active and no other target named — dropped %d op(s) "
            "on other posts",
            branch, sorted(selected), len(operations) - len(scoped),
        )
    return scoped


def keep_a_writing_plan(state: Any, plan: Any) -> None:
    """A plan with count=0 and count_explicit is a pure remove; one that is plainly a
    writing plan never is, and gets its count back.

    Local runs: an only-add on the selected post ("add the GitHub link for each
    plugin", ``adds_details``) and "write one post about it" (count_quote this
    turn's words, nothing archived) both came back count=0, count_explicit=true —
    the first archived the user's post and wrote nothing, the second replied
    "nothing to remove". Read from fields only: the planner's flag, its quote of
    this turn's words, its archive_first.
    """
    from app.agents.shared.turn_quotes import quote_numbers, time_words_this_turn, words_in_order_this_turn

    if not (plan.count_explicit and plan.count == 0):
        return
    named = plan.archive_first == "none" and bool(plan.count_quote) and any(
        check(state, plan.count_quote, brief_ok=True, asked_ok=True)
        for check in (words_in_order_this_turn, time_words_this_turn))  # another form of a word too
    if plan.adds_details or named:
        numbers = quote_numbers(plan.count_quote) if named else set()
        plan.count = min(numbers) if numbers else 1
        logger.info(f"[GRAPH] normalize_plan: count=0 on a writing plan -> {plan.count}")
