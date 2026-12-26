"""How many new posts the user's credits pay for.

A newcomer with 20 credits asked for a month of posts: the agent planned 10, the writers refused 59 credits, the
next ask for 3 was refused too, and they left with no post though the first message could pay for two. So the agent
is told how many fit before it plans (:func:`posts_line`, in ``prompt.credits_block``), and a batch planned past the
balance comes back once with the number that fits (:func:`over_credits_errors`): those are written now, and the reply
says the price of the rest.

Not cut here: a batch of which no post fits (the writers' own refusal says the price and is free when nothing was read,
``turn_credits``; the agent is told to read nothing first), a single post, and an app's ``generate_post`` request (its count is the app's, its refusal a
code it reads).
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from app.agents.generation_turn import TURN_KEY
from app.agents.graph.agent_v2.actions import MAX_POSTS, CreateAction
from app.agents.graph.agent_v2.validate import OVER_CREDITS_CODE, error
from app.plans import CREDIT_COST_LINK, CREDIT_COST_PHOTO_READ, CREDIT_COST_WEB_SEARCH, turn_total
from app.services import turn_credits

logger = logging.getLogger(__name__)


def _more_link(state: Any, cost: Optional[float] = None, balance: Optional[float] = None) -> str:
    """How they pay for the rest: credits, or the plan itself in a trial, which can buy none."""
    from app.agents.shared.constants import TURN_TRIAL_LEFT_KEY

    return turn_credits.plan_link() if state.get(TURN_TRIAL_LEFT_KEY) else turn_credits.buy_link(cost, balance)


def _post_price(state: Any, model: Optional[str] = None) -> tuple[float, float]:
    """``(a message that writes one post, each post)`` on ``model``, else the one the chat runs on; nothing on a
    local subscription."""
    from app.agents.slug_compat import base_model_slug
    from app.services.chat_prices import post_credits
    from app.services.llm.local_ai_contracts import PROVIDER_OF

    model = model or base_model_slug(state)
    if model in PROVIDER_OF:
        return 0.0, 0.0
    return turn_total({"model": model, "posts": 1}), post_credits(model)


def posts_line(state: Any, left: int) -> str:
    """The agent's own count for its plan: how many new posts ``left`` credits pay for, said only while that is
    fewer than one call writes; "" when they pay for all or when an app set the request. None (with 6
    credits the agent offered to write the post from pasted text, 12 credits): it offers no such way round, and reads
    nothing for a post that will be refused."""
    first, post = _post_price(state)
    fits = int(left // post) if post else MAX_POSTS
    if fits >= MAX_POSTS or state.get(TURN_KEY):
        return ""
    if fits < 1:
        return (
            f"They pay for no new post: one costs {first:g} with its message, from their words, a "
            "photo or a link alike, so never offer to write one another way. Asked for one, `create` it at once, with "
            "no look at a photo, link read or search before it: its refusal says the price and is free. "
        )
    return (
        f"They pay for {fits} new post{'s' if fits > 1 else ''} at most: {post:g} each, "
        f"and before them {CREDIT_COST_PHOTO_READ:g} a photo you look at, "
        f"{CREDIT_COST_LINK:g} a link or {CREDIT_COST_WEB_SEARCH:g} a web search. Asked for more posts than fit: write "
        "the first ones that fit now, never none, and say in `message` how many of how many you write, that their "
        f"credits pay for these, and about what the rest cost (each later message: {first:g} with one "
        f"post, {post:g} each more, {MAX_POSTS} at most), with "
        f"{_more_link(state)}. "
    )


def _posts(action: CreateAction) -> int:
    """The new posts ``action`` writes; a format writes none."""
    if action.source == "format":
        return 0
    return 1 if action.combine else max(action.count, len(action.replaces))


def _writers(state: Any, creates: list[CreateAction]) -> list[tuple[Optional[str], bool]]:
    """``(its model, whether the user chose it)`` of each new post the batch writes, in its order: the one its
    action names, else the chat's."""
    from app.agents.graph.agent_v2.named_settings import text_model
    from app.agents.slug_compat import base_model_slug, picked_model_slug

    own = base_model_slug(state)
    chat = (own, own is not None and own == picked_model_slug(state))
    named = [text_model(action.model) if action.model.strip() else None for action in creates]
    return [(slug, True) if slug else chat for slug, action in zip(named, creates) for _ in range(_posts(action))]


def _reads(state: Any, n: int, action: CreateAction) -> dict[str, dict]:
    """The priced reads ``action`` makes before its writers: its web search, a link not read yet."""
    from app.agents.graph.pipeline.context import link_read_pending

    out: dict[str, dict] = {}
    if action.web_search.strip():
        out[f"plan:search:{n}"] = {"part": "web_search"}
    if action.source == "link" and action.url.strip() and link_read_pending(state, action.url.strip()):
        out[f"plan:link:{n}"] = {"part": "links"}
    return out


def _fit(user_id: str, writers: list[tuple[Optional[str], bool]],
         reads: dict[str, dict]) -> Optional[tuple[int, float, float, float]]:
    """``(posts that fit, the turn's cost with them, with all, its balance)``; None when all fit or nothing limits them.
    The balance is the whole turn's, as a refusal names it: what the turn already owes is in it and in the cost."""
    from uuid import UUID

    from app.database import SessionLocal
    from app.models.user import User
    from app.services.plan_limits import enforcement_active
    from app.services.publish_credits import publish_credits_available

    def cost(posts: int) -> float:
        acts = turn_credits.on_subscription(reads)
        for i, (slug, picked) in enumerate(writers[:posts]):
            acts |= turn_credits.on_subscription(turn_credits.post_acts([f"plan:post:{i}"], slug), slug, picked)
        return turn_credits.cost_with(acts)

    with SessionLocal() as db:
        user = db.get(User, UUID(user_id))
        if user is None or not enforcement_active(user):
            return None
        balance = publish_credits_available(db, user) + turn_credits.owed_by(user_id)
    asked = len(writers)
    if cost(asked) <= balance + 1e-9:
        return None
    fits = next((n for n in range(asked - 1, 0, -1) if cost(n) <= balance + 1e-9), 0)
    return fits, cost(fits), cost(asked), balance


async def over_credits_errors(state: Any, actions: list) -> list[dict]:
    """``over_credits`` on the batch's first create when its posts cost more than the user has and some of them fit."""
    from app.services.loop_safe_locks import run_off_loop

    creates = [(n, a) for n, a in enumerate(actions, 1) if isinstance(a, CreateAction)]
    asked = sum(_posts(a) for _n, a in creates)
    if asked < 2 or state.get(TURN_KEY) or not state.get("_user_id"):
        return []
    reads = {key: act for n, a in creates for key, act in _reads(state, n, a).items()}
    try:
        writers = await run_off_loop(_writers, state, [a for _n, a in creates])
        found = await run_off_loop(_fit, str(state["_user_id"]), writers, reads)
    except Exception:  # noqa: BLE001 — the writers' own reservation still guards the balance
        logger.warning("[TOOL:apply_actions] the posts' price was not checked", exc_info=True)
        return []
    if found is None or not found[0]:
        return []
    fits, spent, cost, balance = found
    # The next message writes the rest, each post by its own model; its own price is the chat's model's.
    first, post = _post_price(state)
    rest = first - post + sum(_post_price(state, slug)[1] for slug, _picked in writers[fits:])
    after = balance - spent  # what is left once these are written
    logger.info("[TOOL:apply_actions] %d posts cost %g of %g: %d fit", asked, cost, balance, fits)
    return [error(creates[0][0], "count", OVER_CREDITS_CODE, asked=asked, fits=fits, cost=cost, balance=round(balance, 2),
                  rest=asked - fits, rest_cost=rest, buy=_more_link(state, rest, after))]


__all__ = ["over_credits_errors", "posts_line"]
