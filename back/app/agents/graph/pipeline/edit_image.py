"""An edit turn that asks for an image for a post on the board.

"Generate an image for this post" is no text edit: the edit planner plans no op and
sets ``media_request="generate"`` (with ``image_prompt``, ``referenced_position`` when
the user named a post by its place, ``image_photos`` when the image starts from chat
photos, ``image_example_photos`` when it follows chat photos as an example of style and
format, ``image_replace_index`` when it takes the place of one of the post's media; with
none and no ``image_add``, a chat photo it starts from whose copy is on the post is the
image it replaces; the image it replaces is its base unless ``image_fresh``).
"Rewrite post 2 and refresh its image" plans the text op as well
(``edit_plan_resolution``). Code picks the post — the one named, else the user's chosen
place (``image_defaults.target``), else the selected one, else the only one, else the
one post the last create turn wrote, else the chat — builds what to draw with the one
card builder (``image_offer_card.build_card``) and queues it for ``edit_draw``
(``image_draw``), which draws it in this turn and puts what came of it where:
data:`image_draw.DRAW_SLOT` stands in the reply. An image-only reply is
an answer, not an edit: ``edit_finalize`` marks it a no-op, so no chat credits; the image
ledger charges the image (every choice here reads ids and plan fields, never
the message's words).
"""

from __future__ import annotations

import re
from typing import Any, Optional

from app.agents.graph.pipeline import post_media
from app.agents.graph.pipeline.edit_planner_recovery import position_not_found, referenced_post_id
from app.agents.graph.pipeline.image_offer_card import (
    as_examples, base_on_post, board, build_card, capped, chat_photo_refs, default_post, room_on,
    with_replaced_base, without_copies,
)

NO_PROMPT = "Describe the picture you want, and I'll make it."


def asked_by_user(state: Any, plan: Any) -> Any:
    """``plan`` with its image ask dropped when the turn's skills, not the user's words,
    asked for it: a draw costs credits, and a skill only shapes an image (as a
    create turn's ``create_place.image_asked``) — ``image_quote`` must be this turn's words."""
    from app.agents.graph.pipeline.create_place import image_asked

    if getattr(plan, "media_request", "none") != "generate" or image_asked(state, {"image_quote": plan.image_quote}):
        return plan
    return plan.model_copy(update={"media_request": "none"})


def wants_image(plan: Any) -> bool:
    """The planner read an image ask for a board post and planned no text edit."""
    return getattr(plan, "media_request", "none") == "generate" and not plan.operations


def image_target(state: Any, plan: Any, *, generated: bool = True) -> Optional[dict]:
    """The board post the turn means, or None for the chat: the one named, else the
    selected one, else — for an image the turn draws (``generated``) — the composer's
    Where (``image_defaults.target``), else the only post or the last turn's one. A chat
    photo put on a post never follows Where."""
    from app.agents.graph.pipeline.image_offer_card import chosen_defaults

    by_id = {str(p["id"]): p for p in board(state)}
    named, _ = referenced_post_id(state, plan)
    if named and str(named) in by_id:
        return by_id[str(named)]
    selected = by_id.get(str(state.get("selected_post_id") or ""))
    if selected is not None:
        return selected
    chosen = chosen_defaults(state).get("target") if generated else None
    if chosen is not None:
        return by_id.get(str(chosen.get("post_id"))) if chosen["kind"] == "post" else None
    return default_post(state)


#: A post's links and hashtags, left out of a picture drawn from its words.
_NOT_PICTURE = re.compile(r"https?://\S+|www\.\S+|#\w+")


def fallback_prompt(post: Optional[dict]) -> str:
    """A picture for the post when the plan gave none: the post's words with its links and
    hashtags left out (the image model would draw them as text)."""
    words = " ".join(_NOT_PICTURE.sub(" ", str((post or {}).get("post") or "")).split())
    return f"An image for a social media post on this subject: {words}" if words else ""


def image_card(state: Any, plan: Any) -> tuple[Optional[dict], list[str]]:
    """``(card or None, the lines it owes)`` for an edit plan's image ask."""
    post = image_target(state, plan)
    refs, lines = chat_photo_refs(state, list(getattr(plan, "image_photos", None) or []))
    # Photos it follows as an example of style and format: never the base it replaces.
    examples, more = chat_photo_refs(state, list(getattr(plan, "image_example_photos", None) or []))
    lines += more
    replace_id = None
    index = getattr(plan, "image_replace_index", None)
    if post is not None and index:
        item = post_media.media_of(state, post["id"], index)
        if item is not None:
            replace_id = item["id"]
        elif post_media.stashed(state).get(str(post["id"])):
            lines.append("That post has no such image, so the new one goes beside its media.")
    if post is not None and replace_id is None and not getattr(plan, "image_add", False):
        # An edit of an image on the post — a chat photo whose copy it holds — takes that copy's place.
        hit = base_on_post(state, refs, [post])
        replace_id = hit[1] if hit is not None else None
    # Room on the post before a paid draw: a one-image network's image is replaced, a full post refused.
    room_replace, room_line, refused = room_on(state, post, replace_id)
    if refused:
        return None, [*lines, room_line]
    lines += [room_line] if room_line else []
    if replace_id is not None and not getattr(plan, "image_fresh", False):
        # A change of the image it replaces starts from that image ("make post 2's image darker").
        refs = with_replaced_base(state, refs, post, replace_id)
    refs, more = capped(without_copies(state, [*refs, *as_examples(examples)]))
    lines += more
    from app.agents.graph.pipeline.create_place import planned_aspect
    from app.agents.graph.pipeline.image_language import planned_language
    from app.agents.graph.pipeline.image_planner import MODEL_IDS
    from app.agents.shared.turn_quotes import exact_span_this_turn

    # The user's own prompt, sent as is when they ask: a span of their message, character for character.
    own = exact_span_this_turn(state, getattr(plan, "image_prompt_verbatim", ""))
    prompt = own or plan.image_prompt or fallback_prompt(post)
    # Its shape: the user's kept setting, else the plan's (the words, else the turn's image skills).
    aspect = planned_aspect(state, getattr(plan, "image_aspect", None))
    card = build_card(prompt, post, refs, replace_media_id=room_replace, aspect=aspect, state=state,
                      model=MODEL_IDS.get(getattr(plan, "image_model", None) or ""), verbatim=bool(own),
                      prompt_language=planned_language(state))
    words = {k: " ".join(str(getattr(plan, f"image_slide_{f}", "") or "").split())
             for k, f in (("headline", "headline"), ("body", "line"), ("scene", "scene"))}
    if card is not None and room_replace is not None and any(words.values()):
        # A carousel slide redrawn with new words: its alt takes them (``image_draw.as_slide_redo``).
        card["slide_words"] = {k: v for k, v in words.items() if v}
    return card, lines


def edit_image_offer(state: Any, plan: Any) -> str:
    """Queue the image the turn means for ``edit_draw``; the reply's English line, with
    :data:`image_draw.DRAW_SLOT` where what came of it goes."""
    from app.agents.graph.pipeline.image_draw import DRAW_SLOT, queue

    not_found = position_not_found(state, plan)
    if not_found:
        return not_found
    card, lines = image_card(state, plan)
    if card is None:
        return " ".join([*lines, NO_PROMPT])
    queue(state, [card])
    return " ".join([DRAW_SLOT, *lines])


__all__ = [
    "asked_by_user", "edit_image_offer", "fallback_prompt", "image_card", "image_target", "wants_image",
]
