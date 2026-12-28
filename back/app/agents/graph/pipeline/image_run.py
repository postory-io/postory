"""The chat composer's Generate image: an image turn.

``posts_entry_node`` routes a ``generate_image`` turn here — no router, no planner, no
model but the image's. ``dispatch_turn`` already asked for the generation (its refusals
were the send's HTTP error) and left it in ``TURN_IMAGE_KEY``. This node shows the
``draw_image`` chip, runs it on a worker thread (``images.chat_turn.run``: up to ~3 min
for GPT Image; a Stop cancels the node, never the thread, so a paid image still
lands), then writes what came of it (``chat_turn.finish``):

* the chat photo the image became, in the registry with the next number, marked
  ``generated`` with its ``prompt`` — the agent's note of it; no vision read;
* the target post's ``db_post_id`` / ``media_rev`` when the copy went on it;
* one ``image`` card (``ActionCard``), bound to this reply by ``log_cards``.

The reply is one fixed English line, from the card's codes. The turn is
a no-op for chat credits: the image ledger alone charges it.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any, Optional

from google.adk.agents.context import Context
from google.adk.events import Event

from app.agents.graph.pipeline.usage_state import mark_noop
from app.agents.graph.progress import progress_event
from app.agents.shared.constants import TURN_IMAGE_KEY
from app.agents.shared.turn_skills import IMAGE_KINDS, image_guidance, record_used
from app.services import ai_down
from app.services.chat_attachments import registry

logger = logging.getLogger(__name__)

IMAGE_RUN_ROUTE = "IMAGE_RUN"

_WHY_NOT_PLACED = {
    "post_full": "Post {post} already has as many images as it takes, so the image stays here.",
    "media_mix": "Post {post} has media that must go alone, so the image stays here.",
    "post_unavailable": "Not attached — the post couldn't take it right now. The image stays here.",
    "post_gone": "That post is no longer here, so the image stays in this chat.",
}
# The reply is the failure's one line — the card under it only offers Try again.
_WHY_FAILED = {
    "refused_by_provider": "the model refused this request",
    # Our account at the provider, not the prompt: trying again now fails the same.
    "provider_unavailable": ai_down.WHY_NO_IMAGE,
    "timeout": "it took too long",
    "no_image": "the model returned no image — try again or pick another model",
    "reference_unavailable": "a photo it was to use is gone",
    "reference_not_image": "only images can be used as photos for the model, not videos",
    "too_many_references": "this model takes fewer photos — remove one and try again",
    "post_unavailable": "the post can't take more media right now",
    "image_target_unavailable": "that post is no longer in this chat",
    "cancelled": "it was stopped",
}
#: An image still drawing when its turn was stopped: it lands, and is charged.
STILL_DRAWING = ("The image already drawing will finish and is charged when it lands — it will show up in this "
                 "chat and your media library.")
STILL_DRAWING_FREE = ("The image already drawing will finish on your subscription — it will show up in this chat and "
                      "your media library.")


#: One post of several an image did not go on.
_MISSED = {
    "post_full": "Post {post} can't take more, so it isn't on it.",
    "media_mix": "Post {post} has media that must go alone, so it isn't on it.",
    "post_gone": "One of those posts is no longer here.",
}


def _posts(numbers: list[int]) -> str:
    return f"Post{'s' if len(numbers) > 1 else ''} {', '.join(str(n) for n in numbers)}"


def _several(placed: list[dict], missed: list[dict]) -> list[str]:
    """What came of one image on several posts: where it took an earlier one's place, where it was added, the new
    drafts copying a post that went out, and each post it did not go on."""
    from app.services.chat_attachments.new_draft import made_line

    here = [p for p in placed if not p.get("closed") and p.get("number")]
    replaced = list(dict.fromkeys(p["number"] for p in here if p.get("replaced_media_id")))
    added = list(dict.fromkeys(p["number"] for p in here if not p.get("replaced_media_id")))
    lines = [f"It took the earlier image's place on {_posts(replaced).lower()}."] if replaced else []
    lines += [f"Added it to {_posts(added).lower()}."] if added else []
    lines += [made_line(p.get("copied_from"), p.get("number"), p["closed"], p.get("network") or "its network", "this image")
              for p in placed if p.get("closed")]
    for miss in missed:
        line = _MISSED.get(miss.get("reason")) or "Post {post} couldn't take it right now."
        lines.append(line.format(post=miss.get("number") or ""))
    return list(dict.fromkeys(lines))


def failed_line(code: Optional[str], count: int = 1, model: Optional[str] = None) -> str:
    """The line of ``count`` images of ``model`` that failed with ``code``. One a local subscription could not draw
    says its own line — log in, its limit, start the service — as the chat's text turns do."""
    from app.services.llm.local_ai import media_failure_line, told_media_failure

    head = "The image couldn't be made" if count == 1 else f"{count} images couldn't be made"
    subscription = media_failure_line(code, model)
    if subscription:
        told_media_failure(code, model)
        return f"{head}. {subscription}"
    why = _WHY_FAILED.get(code or "")
    return f"{head}{f': {why}' if why else ''}."


#: A sheet's offer after its line (the card's Save as character / location button does it, ``save_as``).
SAVE_SHEET_LINES = {
    "character": "Save it as a character to call it by @name in later images and videos?",
    "location": "Save it as a location to call it by @name in later images and videos?",
}


def character_videos_line(card: dict) -> str:
    """Which model makes the videos of a character Seedance refuses as a real person (``model_facts.seedance_takes``)."""
    from app.services.videos.models import model_for

    if not card.get("not_for_seedance"):
        return ""
    return (f"If it's a realistic person, make their videos with {model_for('avatar').label}: Seedance takes only people "
            "Seedream drew from words.")


def reply_line(card: dict, *, post_number: Optional[int] = None) -> str:
    """The turn's one line, from the card's structured fields (English); a character sheet drawn adds
    the offer to save it as an element."""
    line = _reply_line(card, post_number=post_number)
    done = (card.get("generation") or {}).get("status") == "succeeded"
    offer = SAVE_SHEET_LINES.get(card.get("save_as") or "")
    return " ".join(part for part in (line, character_videos_line(card), offer) if part) if done else line


def _reply_line(card: dict, *, post_number: Optional[int] = None) -> str:
    generation = card.get("generation") or {}
    status = generation.get("status")
    if status in ("queued", "running"):
        from app.services.llm.local_ai import provider_of_image

        # On a local subscription nothing is charged when it lands.
        return STILL_DRAWING_FREE if provider_of_image(card.get("model")) else STILL_DRAWING
    if status != "succeeded":
        return failed_line(generation.get("error_code"), model=card.get("model"))
    n = card.get("photo_n")
    head = f"Here's your image — photo {n}." if n else "Here's your image."
    placed = card.get("placed")
    if card.get("placed_on") or (placed and card.get("missed_on")):
        return " ".join([head, *_several(card.get("placed_on") or [placed], card.get("missed_on") or [])])
    if placed and placed.get("closed"):
        from app.services.chat_attachments.new_draft import made_line

        return f"{head} {made_line(placed.get('copied_from'), placed.get('number'), placed['closed'], placed.get('network') or 'its network', 'this image')}"
    if placed:
        number, part = placed.get("number"), placed.get("part")
        # A thread names the part it went on (``chat_turn.thread_part``, from its parts count).
        where = (f"post {number}" if number else "the post") + (
            (" (first part)" if part == 1 else f" (part {part})") if part else "")
        if placed.get("replaced_media_id"):
            return f"{head} It took the earlier image's place on {where}."
        return f"{head} Added it to {where}."
    reason = card.get("reason_code")
    if reason in _WHY_NOT_PLACED:
        return f"{head} {_WHY_NOT_PLACED[reason].format(post=post_number or '')}".replace("  ", " ")
    if reason == "no_target" and n and card.get("version_on"):
        numbers = card["version_on"]
        keep = "keeps the one it has" if len(numbers) == 1 else "keep theirs"
        return f"Here's the new version — photo {n}. {_posts(numbers)} {keep} until you replace it."
    if reason == "stopped":
        return f"{head} The turn stopped before it went on a post — it's in this chat and your media library."
    return f"{head} It's in this chat and your media library."


def apply_finished(state: Any, finished: Any, *, log: bool = True) -> None:
    """Write a result into the chat state: the registry entry, the posts, and (``log``)
    its card; the in-turn drawer logs its cards together (``image_draw.run``)."""
    from app.agents.generation_facts import note_image
    from app.agents.graph.schedule_finalize import log_cards

    note_image(state, finished.card)
    if finished.entry is not None:
        state[registry.REGISTRY_KEY] = [*registry.registry(state), finished.entry]
    for post in finished.posts:
        post_id = str(post.get("id"))
        posts = list(state.get("posts") or [])
        known = any(isinstance(p, dict) and str(p.get("id")) == post_id for p in posts)
        if known:
            state["posts"] = [post if isinstance(p, dict) and str(p.get("id")) == post_id else p for p in posts]
        elif not isinstance(state.get(f"_pending_post:{post_id}"), dict):
            # A new draft made for a post that went out joins the board (``new_draft``). A post
            # this turn wrote is staged, merged after the run: it keeps its image through
            # ``image_draw._restage`` — appended here it was listed twice.
            state["posts"] = [*posts, post]
    if log:
        log_cards(state, [finished.card])


def _target_number(state: Any, turn: dict) -> Optional[int]:
    from app.agents.graph.pipeline.turn_headline import board_number

    target = turn.get("target") or {}
    if target.get("kind") != "post":
        return None
    posts = [p for p in state.get("posts") or [] if isinstance(p, dict)]
    return board_number(posts, target.get("post_id"))


async def image_run_node(ctx: Context, node_input: Any):
    """Draw the turn's image, put it in the chat (and on its post), log its card."""
    state = ctx.state
    # The image ledger charges the image; the turn bills no chat credits.
    mark_noop(state)
    state["_turn_intent"] = "IMAGE"
    from app.agents.graph.reply_language import localize_reply

    turn = state.get(TURN_IMAGE_KEY)
    user_id = state.get("_user_id")
    if not isinstance(turn, dict) or not turn.get("generation_id") or not user_id:
        logger.error("[GRAPH] image_run: an image turn with no generation", extra={"failure_kind": "ai_image_chat_turn"})
        yield Event(message=await localize_reply(state, "The image couldn't be made."))
        return
    from app.agents.graph.pipeline.image_draw import drawing_chip

    yield progress_event(drawing_chip([turn.get("aspect")]))
    card, number = await draw(state, turn)
    # A button's turn: the chat's language, as every agent turn's lines.
    yield Event(message=await localize_reply(state, reply_line(card, post_number=number)))


async def draw(state: Any, turn: dict) -> tuple[dict, Optional[int]]:
    """Draw the turn's generation, write what came of it into ``state`` and log its card:
    ``(the image card, the target post's number)``. The caller shows the ``draw_image``
    chip first."""
    from app.services.images import chat_turn

    # A Stop cancels this node, never the thread: ``gone`` tells it no finish of ours follows.
    gone, delivered = threading.Event(), threading.Event()
    tracking: dict = {}
    try:
        outcome = await asyncio.to_thread(
            chat_turn.run, turn["generation_id"], turn.get("source"), gone, image_guidance(state), delivered,
            chat_turn.stop_asked(state),
            tracking=tracking,
        )
    except asyncio.CancelledError:
        gone.set()
        # A Stop after the image model got the skills: the image still lands and is
        # charged, so they stay this turn's.
        if delivered.is_set():
            record_used(state, IMAGE_KINDS)
        raise
    if delivered.is_set():
        # The image model got the turn's skills: they are this reply's (its chip, last_used_at).
        record_used(state, IMAGE_KINDS)
    snapshot = state.to_dict() if hasattr(state, "to_dict") else dict(state)
    turn = {**turn, "tracking": tracking}
    state[TURN_IMAGE_KEY] = turn
    finished = await asyncio.to_thread(chat_turn.finish, str(state.get("_user_id")), snapshot, turn)
    number = _target_number(state, turn)
    apply_finished(state, finished)
    card = finished.card
    logger.info(
        "[GRAPH] image_run: generation %s %s (run %s), placed=%s reason=%s",
        turn["generation_id"], card["generation"]["status"], outcome, bool(card.get("placed")), card.get("reason_code"),
    )
    return card, number


__all__ = ["IMAGE_RUN_ROUTE", "apply_finished", "draw", "image_run_node", "reply_line"]
