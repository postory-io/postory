"""Replay image job results into a stopped turn before its closing event is saved."""
import logging
from typing import Any
from uuid import UUID

logger = logging.getLogger(__name__)

async def _rescue_image(user_id: UUID, state: dict, delta: dict[str, Any], closing: dict | None = None) -> Any:
    """A stopped or failed image turn whose node logged no card: its card (and, when
    the image was made, its chat number and its post) joins ``delta``; the result, or
    None. Best effort: the closing line still goes out without it.

    ``closing`` (the rescue's ``reason``, ``failure`` and ``language``, and the post it
    was for: ``target_post_id``) goes on a card whose image is still drawing: the
    session's GET words this message anew once it is made or failed
    (``sessions/image_offers``), never "still being drawn" after it came — nor silent on
    why it is not on its post once that post is gone."""
    from app.agents.shared.constants import (
        ACTION_CARDS_LOG_KEY, GENERATE_IMAGE_INTENT, TURN_IMAGE_KEY, TURN_INTENT_KEY,
    )
    from app.services.images import chat_turn
    from app.services.loop_safe_locks import run_off_loop

    turn = state.get(TURN_IMAGE_KEY)
    if state.get(TURN_INTENT_KEY) != GENERATE_IMAGE_INTENT or not isinstance(turn, dict) or not turn.get("generation_id"):
        return None
    if str(turn["generation_id"]) in chat_turn.logged_generation_ids(state.get(ACTION_CARDS_LOG_KEY)):
        return None
    try:
        view = {**state, **({"posts": delta["posts"]} if "posts" in delta else {})}
        finished = await run_off_loop(chat_turn.rescue, str(user_id), view, turn)
    except Exception:
        logger.error("[RUNNER] Image turn rescue failed generation=%s", turn.get("generation_id"), exc_info=True)
        return None
    if finished is None:
        return None
    from app.agents.graph.pipeline.image_run import apply_finished

    if closing and finished.card.get("reason_code") == chat_turn.STOPPED:
        target = turn.get("target") or {}
        # The post it was for: the GET says "post gone" once that post leaves the board.
        finished.card["closing"] = {
            **closing, "target_post_id": target.get("post_id") if target.get("kind") == "post" else None,
        }
    applied = dict(view)
    apply_finished(applied, finished)
    for key in ("chat_photos", "posts", ACTION_CARDS_LOG_KEY):
        if applied.get(key) is not view.get(key):
            delta[key] = applied[key]
    return finished


async def _rescue_draws(user_id: UUID, state: dict, delta: dict[str, Any], closing: dict) -> str | None:
    """The images a stopped or failed turn's branch was drawing (``TURN_DRAWS_KEY``,
    ``graph/pipeline/image_draw``) whose card it never logged: each card (and, made
    already, its chat number and its post) joins ``delta`` with the rescue's ``closing``,
    which the GET words anew as they come (``sessions/image_offers``); the message
    (``image_draw.closing_message``), None with no card. Best effort, each on its own."""
    from app.agents.graph.pipeline.image_draw import closing_message
    from app.agents.graph.pipeline.image_run import apply_finished
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY, TURN_DRAWS_KEY
    from app.agents.graph.schedule_finalize import log_cards
    from app.services.images import chat_turn
    from app.services.loop_safe_locks import run_off_loop

    draws = [d for d in state.get(TURN_DRAWS_KEY) or [] if isinstance(d, dict) and d.get("generation_id")]
    logged = chat_turn.logged_generation_ids(state.get(ACTION_CARDS_LOG_KEY))
    view = {**state, **{k: delta[k] for k in ("posts", "chat_photos") if k in delta}}
    cards = []
    for turn in draws:
        if str(turn["generation_id"]) in logged:
            continue
        try:
            finished = await run_off_loop(chat_turn.rescue, str(user_id), view, turn)
        except Exception:
            logger.error("[RUNNER] Image draw rescue failed generation=%s", turn.get("generation_id"), exc_info=True)
            continue
        if finished is None:
            continue
        finished.card["closing"] = closing
        apply_finished(view, finished, log=False)
        cards.append(finished.card)
    if not cards:
        return None
    log_cards(view, cards)
    for key in ("chat_photos", "posts", ACTION_CARDS_LOG_KEY):
        if view.get(key) is not state.get(key):
            delta[key] = view[key]
    return closing_message(closing, cards)


