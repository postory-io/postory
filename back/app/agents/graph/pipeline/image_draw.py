"""Images the user asked for, drawn in the turn.

The agent draws an image only on an explicit ask: the IMAGE branch ("create an
illustration", a photo sent with "make it warmer"), a create ask "with an image"
(``media_request="generate"``), an edit's image ask. Each branch builds what to draw
with the one card builder (``image_offer_card.build_card``: prompt, base photos, place,
the image it replaces, the user's model and shape from ``image_defaults``) and
:func:`queue` s it; nothing is offered for a later click any more.

* :func:`request` rewrites a prompt into its post's language when it came out in another
  (``image_language``; never a verbatim one), then asks for each image's row (``chat_turn.request``,
  the chat as its destination, a fresh key each): its price for its base photos, the hourly
  limit and the photos are checked per image, under the credits lock that holds out the rows asked before it. A refused one becomes an ``image`` card with no generation and the
  refusal as its ``reason_code`` (``credit_limit``: the front offers Buy credits);
  nothing charged. The rows asked are kept in ``TURN_DRAWS_KEY`` for the rescue.
* :func:`run` draws them at once on worker threads (``chat_turn.run``; a Stop cancels
  the node, never a thread, so a paid image still lands; the skills after each prompt, none after a verbatim one), then numbers, places and
  logs each in order as the image turn does (``chat_turn.finish``): its chat photo, its
  post (in the old image's place with a replace), its ``image`` card.
* :func:`draw_node` is the create and edit branches' step before their finalize: it
  draws what the branch queued and puts its lines in the summary's notes (in place of
  :data:`DRAW_SLOT` when the branch left one). The IMAGE branch calls :func:`request`
  and :func:`run` itself (``image_planner.image_offers_node``).

Each image is charged what it came to at the price the server gives, never more than its shown price
(``images.models.credits_for``); a failed draw 0.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from fastapi import HTTPException
from google.adk.events import Event

from app.agents.generation_turn import no_ai_images
from app.agents.graph.progress import progress_event
from app.agents.shared.constants import TURN_DRAW_QUEUE_KEY, TURN_DRAWS_KEY
from app.agents.shared.turn_skills import IMAGE_KINDS, image_guidance, record_used, with_post_words
from app.services.plan_limits import LimitExceeded
from app.edition_text import sold

logger = logging.getLogger(__name__)

#: Where in a branch's text the drawn images' lines go.
DRAW_SLOT = "[[IMAGES]]"
#: The images one message draws.
MAX_DRAWS = 4
NOTHING_CHARGED = sold("Nothing was charged.")


NO_AI_IMAGES_LINE = "AI images can't be made from this app, so none was drawn."


def left_out_line(asked: int) -> str:
    """The line for an ask past :data:`MAX_DRAWS` pictures, else ""."""
    left = asked - MAX_DRAWS
    if left <= 0:
        return ""
    return (f"You asked for {asked} images, and one message makes at most {MAX_DRAWS}, so {left} "
            f"{'was' if left == 1 else 'were'} left out — ask again for the other {left}.")
_PHOTO_GONE = ("reference_unavailable", "reference_not_image", "chat_photo_unavailable")


def queue(state: Any, cards: list[dict]) -> None:
    """Draw ``cards`` before this turn's reply (the create or edit branch's draw step)."""
    if cards:
        state[TURN_DRAW_QUEUE_KEY] = [*(state.get(TURN_DRAW_QUEUE_KEY) or []), *cards]


def _code(exc: Exception) -> Optional[str]:
    """A refused row's ``reason_code`` (its structured code, never its words), else None."""
    if isinstance(exc, LimitExceeded):
        # Past the request's own limit (``budget_exceeded``) no credits to buy would draw it.
        return {"budget_exceeded": "not_started", "trial_limit": "trial_limit"}.get(exc.code, "credit_limit")
    if not isinstance(exc, HTTPException):
        return None
    detail = exc.detail if isinstance(exc.detail, dict) else {}
    code = getattr(exc, "code", None) or detail.get("code")
    if code == "rate_limited":
        return "rate_limited"
    if code == "image_post_full":
        return "post_full"
    if code in _PHOTO_GONE:
        return "reference_unavailable"
    return "not_started"


#: The reply's line for images that could not start: the card under it says why (its
#: ``reason_code``: the credits short against the balance, the hour's limit, a photo gone) —
#: the reply never repeats it, nor a balance that this turn's own chat charge changes after.
REFUSED_ONE = "Couldn't draw the image — see below."


def refused_line(card: dict, exc: Optional[Exception] = None) -> str:
    """The reply's line for an image that could not start; its card says why."""
    return REFUSED_ONE


def _refused(card: Optional[dict]) -> bool:
    return bool(card) and not card.get("generation") and card.get("reason_code") in (
        "credit_limit", "trial_limit", "rate_limited", "reference_unavailable", "not_started", "post_full")


def _refused_card(card: dict, code: str) -> dict:
    target = card.get("target") or {"kind": "chat"}
    return {
        "kind": "image", "generation": None, "chat_photo_id": None, "photo_n": None,
        "prompt": card.get("prompt"), "model": card.get("model"), "aspect": card.get("aspect"),
        "resolution": card.get("resolution"), "references": list(card.get("references") or []), "price_credits": card.get("price_credits"),
        "target": target, "session_post_id": card.get("session_post_id"),
        "replace_media_id": card.get("replace_media_id"), "offer_id": None, "placed": None, "reason_code": code,
        "verbatim": bool(card.get("verbatim")),
    }


def _view(state: Any) -> dict:
    """The chat as the image service reads it: the board with this turn's new posts on
    it (``turn_headline.merged_board``), so an image for a post just written goes on it."""
    from app.agents.graph.pipeline.turn_headline import merged_board

    snapshot = state.to_dict() if hasattr(state, "to_dict") else dict(state)
    return {**snapshot, "posts": merged_board(state)}


def _restage(state: Any, post: Optional[dict]) -> None:
    """A post this turn staged (written or rewritten, merged after the run) keeps the
    shadow and media revision the image's placement gave it."""
    if not isinstance(post, dict):
        return
    for key in (f"_pending_post:{post.get('id')}", f"_pending_update:{post.get('id')}"):
        staged = state.get(key)
        if isinstance(staged, dict):
            state[key] = {**staged, **{k: post[k] for k in ("db_post_id", "media_rev") if k in post}}


def _post_words(state: Any, turn: dict) -> str:
    """The text of the post a draw goes on — this turn's rewrite of it when there is one, a
    thread's parts in order — for the skills that set words on the picture; "" for a chat image."""
    from app.agents.graph.pipeline.turn_headline import merged_board

    target = turn.get("target") or {}
    if target.get("kind") != "post" or not target.get("post_id"):
        return ""
    post_id = str(target["post_id"])
    view = state.to_dict() if hasattr(state, "to_dict") else dict(state)
    update = view.get(f"_pending_update:{post_id}")
    if isinstance(update, dict) and (update.get("parts") or update.get("content")):
        parts, text = update.get("parts"), update.get("content")
    else:
        post = next((p for p in merged_board(state) if str(p.get("id")) == post_id), None) or {}
        parts, text = post.get("parts"), post.get("post")
    if isinstance(parts, list) and any(isinstance(p, str) and p.strip() for p in parts):
        return "\n\n".join(p for p in parts if isinstance(p, str) and p.strip())
    return str(text or "")


def _image(card: dict):
    from app.schemas.session import ImageTurnRequest, ImageTurnTarget

    target = card.get("target") or {}
    return ImageTurnRequest(
        prompt=card["prompt"], model=card["model"], aspect=card["aspect"], resolution=card.get("resolution"),
        # A photo followed as an example keeps its role to the provider's text.
        references=[{"kind": r["kind"], "id": r["id"], **({"role": "example"} if r.get("role") == "example" else {})}
                    for r in card.get("references") or []],
        target=ImageTurnTarget(kind="post", post_id=target["session_post_id"]) if target.get("kind") == "post"
        else ImageTurnTarget(kind="chat"),
        replace_media_id=card.get("replace_media_id"), idempotency_key=uuid.uuid4(), source="composer_chat",
    )


def _ask(user_id: str, session_id: str, state: dict, image, part: int = 1,
         card: Optional[dict] = None, elements: bool = False) -> tuple[dict, Optional[list]]:
    """One row (its own DB session, on a worker thread): ``(turn state, the registry with
    its base photos numbered, or None)``; raises the request's coded refusal. ``card``: its
    further places and what it is a version of (``image_place``). ``elements``: an
    ``@slug`` the agent wrote in the prompt brings that element's words and images
    (``element_photos.for_image``), as the agent is told it does (``elements_index``)."""
    from app.database import SessionLocal
    from app.models.user import User
    from app.services.chat_attachments import registry
    from app.services.chat_attachments.binding import turn_photos_delta
    from app.services.images import chat_turn

    db = SessionLocal()
    try:
        user = db.get(User, uuid.UUID(str(user_id)))
        card = card or {}
        places, no_room = list(card.get("places") or []), list(card.get("no_room") or [])
        if len(places) > 1:
            places, full = chat_turn.places_with_room(db, user, state, image, places)
            no_room += full
        if places:
            first = places[0]
            part = int(first.get("part") or 1)
            image = image.model_copy(update={
                "target": image.target.model_copy(update={"kind": "post", "post_id": first["post_id"]}),
                "replace_media_id": uuid.UUID(first["replace_media_id"]) if first.get("replace_media_id") else None,
            })
        row, _created, bases = chat_turn.request(db, user, session_id, state, image, part=part, elements=elements)
        entries = turn_photos_delta(state, [], None, bases).get(registry.REGISTRY_KEY) if bases else None
        version = card.get("version_of")
        if version is None and card.get("version_media"):
            # The post's image is the chat photo its base was just made (``source_media_id``).
            seen = {**state, registry.REGISTRY_KEY: entries} if entries else state
            version = chat_turn.photo_of_media(db, user, seen, card["version_media"])
        return chat_turn.turn_state(row, image, part=part, version_of=version, also=places[1:],
                                    no_room=list(dict.fromkeys(no_room))), entries
    finally:
        db.close()


def sheet_kind(state: Any) -> str:
    """The Element category of the sheet this turn draws — "character" (Create character) or "location" (Create
    location; ``skill_defaults.SHEET_CATEGORIES``, fixed slugs no skill of the user's own can take) — else "": its
    card offers to save the picture as that element ("when it's ready, offer to save it to the
    references"; 12-09 for locations)."""
    from app.agents.shared.turn_skills import active_skills
    from app.services.skill_defaults import SHEET_CATEGORIES

    return next((SHEET_CATEGORIES[s["slug"]] for s in active_skills(state, IMAGE_KINDS)
                 if s.get("slug") in SHEET_CATEGORIES), "")


def _slide_of(state: Any, card: dict) -> Optional[dict]:
    """The carousel slide the image a redo replaces is (``carousel.slide_entry``; its own DB session)."""
    from app.agents.graph.pipeline.carousel import slide_entry
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        return slide_entry(db, state, uuid.UUID(str(state.get("_user_id"))), replace_media_id=card.get("replace_media_id"))
    finally:
        db.close()


def as_slide_redo(state: Any, entry: dict, card: dict) -> dict:
    """A redo of a carousel slide that changes its words or scene, drawn from words code puts in
    the prompt: an edit of the slide (its base, first) naming every word it carries,
    else the slide drawn anew as the deck drew it, a follower from the cover. Unchanged for a look."""
    from app.agents.graph.pipeline import carousel

    words = carousel.changed_words(card.get("slide_words"))
    if not words:
        return card
    from app.agents.graph.pipeline.image_offer_card import bases

    if bases(list(card.get("references") or [])):
        return {**card, "prompt": carousel.slide_edit_prompt(entry, words, card.get("prompt") or "")}
    merged = {**entry, **words}
    return {**card, "prompt": carousel.slide_redraw_prompt(merged) or card.get("prompt"),
            "references": [{"n": None, "url": None, **r} for r in carousel.slide_references(state, merged, [])]}


#: How many drawn images' alts a chat keeps (``IMAGE_ALTS_KEY``).
MAX_ALTS = 60


def remember_alt(state: Any, generation_id: Any, alt: str) -> None:
    """What the image ``generation_id`` draws shows, for the alt its copies start with."""
    from app.agents.shared.constants import IMAGE_ALTS_KEY

    alts = dict(state.get(IMAGE_ALTS_KEY) or {})
    alts[str(generation_id)] = alt
    state[IMAGE_ALTS_KEY] = dict(list(alts.items())[-MAX_ALTS:])


async def request(state: Any, cards: list[dict]) -> tuple[list[dict], list[tuple[int, dict, str]]]:
    """Ask for each image's row, in order: ``(the rows' turn states, the refused ones as
    (place, card, line))``. Writes ``TURN_DRAWS_KEY`` (the rescue's) and the base photos'
    numbers, and logs the refused cards at once (a Stop while the rest draw keeps them);
    the caller shows the ``draw_image`` chip before :func:`run`."""
    from app.agents.graph.pipeline.image_language import rewrite_cards
    from app.agents.graph.schedule_finalize import log_cards
    from app.services.chat_attachments.registry import REGISTRY_KEY

    asked: list[dict] = []
    refused: list[tuple[int, dict, str]] = []
    if no_ai_images(state):  # held at the draw itself; the batch's check refuses it first
        logger.info("[GRAPH:image] no AI images on this turn: %d not drawn", len(cards))
        return [], [(0, None, NO_AI_IMAGES_LINE)]
    # A prompt in another language than its post came out in is rewritten into the post's.
    cards = await rewrite_cards(state, list(cards[:MAX_DRAWS]))
    for place, card in enumerate(cards):
        slide = await asyncio.to_thread(_slide_of, state, card) if card.get("replace_media_id") else None
        if slide is not None:
            card = as_slide_redo(state, slide, card)
        try:
            turn, numbered = await asyncio.to_thread(
                _ask, str(state.get("_user_id")), str(state.get("_session_id")), _view(state), _image(card),
                int((card.get("target") or {}).get("part") or 1), card,
                # A carousel slide's quoted words are drawn as they stand, an @name among them too.
                slide is None)
        except Exception as exc:  # noqa: BLE001 - a coded refusal is the image's card; anything else propagates
            code = _code(exc)
            if code is None:
                raise
            shown = _refused_card(card, code)
            # Short of credits for this tier, with a cheaper one the balance covers: the card names it.
            shown["affordable_resolution"] = getattr(exc, "affordable_resolution", None)
            shown["affordable_price_credits"] = getattr(exc, "affordable_price_credits", None)
            # The hour's limit: when one frees (its 429's ``retry_after``), for the card to say.
            wait = (getattr(exc, "fields", None) or {}).get("retry_after") if code == "rate_limited" else None
            shown["retry_at"] = (datetime.now(timezone.utc) + timedelta(seconds=int(wait))).isoformat() if wait else None
            refused.append((place, shown, refused_line(shown, exc)))
            logger.info("[GRAPH:image] draw %d refused: %s", place + 1, code)
            continue
        if numbered:
            state[REGISTRY_KEY] = numbered
        if card.get("alt"):
            remember_alt(state, turn["generation_id"], card["alt"])
        if slide is not None:
            # A redo of a carousel slide stays that slide: its alt the words its prompt draws, read
            # when its image lands on the post (``attach.photo_alt``).
            from app.agents.graph.pipeline.carousel import changed_words, remember_slide

            remember_slide(state, turn["generation_id"], {**slide, **changed_words(card.get("slide_words"))})
        asked.append({**turn, "place": place, **({"verbatim": True} if card.get("verbatim") else {}),
                      **({"save_as": sheet} if (sheet := sheet_kind(state)) else {})})
    state[TURN_DRAWS_KEY] = [*(state.get(TURN_DRAWS_KEY) or []), *asked]
    log_cards(state, [card for _place, card, _line in refused])
    return asked, refused


async def run(state: Any, asked: list[dict], refused: list[tuple[int, dict, str]]) -> tuple[list[dict], list[str]]:
    """Draw the rows asked at once, then number, place and log each: ``(the drawn cards,
    English lines with the refused ones', in the order asked)``."""
    from app.agents.graph.pipeline.image_run import _target_number, apply_finished, reply_line
    from app.agents.graph.schedule_finalize import log_cards
    from app.services.images import chat_turn

    gone = [threading.Event() for _ in asked]
    stopped = chat_turn.stop_asked(state)
    delivered = [threading.Event() for _ in asked]
    guidance = image_guidance(state)
    try:
        outcomes = await asyncio.gather(*(
            asyncio.to_thread(
                chat_turn.run, turn["generation_id"], turn.get("source"), flag,
                "" if turn.get("verbatim") else with_post_words(guidance, _post_words(state, turn)), sent, stopped,
            )
            for turn, flag, sent in zip(asked, gone, delivered)
        ))
    except asyncio.CancelledError:
        for flag in gone:
            flag.set()
        # A Stop after the image model got the skills: the image still lands and is
        # charged, so they stay this turn's.
        if any(sent.is_set() for sent in delivered):
            record_used(state, IMAGE_KINDS)
        raise
    if any(sent.is_set() for sent in delivered):
        # The image model got the turn's skills (a create or edit's image too, whose writers
        # log only the text ones): they are this reply's — its chip and last_used_at.
        record_used(state, IMAGE_KINDS)
    # A refused one's card was logged when it was refused (request); here only its line.
    done: list[tuple[int, Optional[dict], str]] = list(refused)
    for turn, outcome in zip(asked, outcomes):
        view = _view(state)
        finished = await asyncio.to_thread(chat_turn.finish, str(state.get("_user_id")), view, turn)
        number = _target_number(view, turn)
        apply_finished(state, finished, log=False)
        for post in finished.posts:
            _restage(state, post)
        done.append((turn["place"], finished.card, reply_line(finished.card, post_number=number)))
        logger.info("[GRAPH:image] draw %s %s (run %s), placed=%s reason=%s", turn["generation_id"],
                    finished.card["generation"]["status"], outcome, bool(finished.card.get("placed")),
                    finished.card.get("reason_code"))
    done.sort(key=lambda item: item[0])
    cards = [card for _place, card, _line in done if card is not None and not _refused(card)]
    log_cards(state, cards)
    return cards, grouped_lines([(card, line) for _place, card, line in done])


def _same_place(card: Optional[dict]) -> Optional[tuple]:
    """Where a made image went, when it can be said with others: added to a post (no
    replace, no thread part) or kept in the chat; None for anything else."""
    if not card or (card.get("generation") or {}).get("status") != "succeeded" or not card.get("photo_n"):
        return None
    placed = card.get("placed")
    if card.get("placed_on") or card.get("missed_on") or card.get("version_on"):
        return None  # its own line: several posts, or the version the posts keep
    if placed:
        if placed.get("replaced_media_id") or placed.get("part") or not placed.get("number") or placed.get("closed"):
            return None
        return ("post", placed["number"])
    # Stopped before it was placed: it stays in the chat, as one with no target does.
    return ("chat",) if card.get("reason_code") in ("no_target", "stopped") else None


def _and(numbers: list[int]) -> str:
    words = [str(n) for n in numbers]
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


def grouped_lines(drawn: list[tuple[Optional[dict], str]]) -> list[str]:
    """One line per image, but images that went to the same place said once: "Here are
    your images — photos 3, 4 and 5, added to post 1." (in the order first drawn); the
    ones that could not start in one line where the first was."""
    refused = sum(1 for card, _line in drawn if _refused(card))
    groups: dict[tuple, list[int]] = {}
    for card, _line in drawn:
        key = _same_place(card)
        if key is not None:
            groups.setdefault(key, []).append(int(card["photo_n"]))
    lines: list[str] = []
    said: set = set()
    for card, line in drawn:
        if _refused(card):
            if "refused" not in said:
                said.add("refused")
                lines.append(REFUSED_ONE if refused == 1 else f"Couldn't draw {refused} of the images — see below.")
            continue
        key = _same_place(card)
        if key is None or len(groups[key]) == 1:
            lines.append(line)
            continue
        if key in said:
            continue
        said.add(key)
        where = f"added to post {key[1]}" if key[0] == "post" else "in this chat and your media library"
        lines.append(f"Here are your images — photos {_and(sorted(groups[key]))}, {where}.")
    return lines


from app.agents.graph.pipeline.image_rescue import closing_message, rescue_lines as rescue_lines


def drawing_chip(aspects: list[Any]) -> str:
    """The drawing chip's name: ``draw_image_16x9`` when every image drawn has that fixed
    shape (its placeholder takes it), else ``draw_image`` (a square one too:
    the placeholder's own shape)."""
    from app.services.images.models import ASPECTS

    shapes = {a for a in aspects}
    shape = next(iter(shapes)) if len(shapes) == 1 else None
    return f"draw_image_{shape.replace(':', 'x')}" if shape in ASPECTS and shape != "1:1" else "draw_image"


async def draw(state: Any, cards: list[dict]):
    """Request, show the chip, draw: yields the chip, then one ``Event(output=(the drawn
    cards, lines))`` (:func:`run`'s)."""
    asked, refused = await request(state, cards)
    if asked:
        yield progress_event(drawing_chip([cards[turn["place"]].get("aspect") for turn in asked]))
    yield Event(output=await run(state, asked, refused))


def _with_lines(summary: dict, lines: list[str]) -> dict:
    """``summary`` with the drawn images' lines where the branch left :data:`DRAW_SLOT`
    (its ``error`` — an image-only edit's answer — or a note), else as notes; each line
    its own paragraph (images for different posts never run into one)."""
    text = "\n\n".join(lines)
    out = dict(summary)
    if isinstance(out.get("error"), str) and DRAW_SLOT in out["error"]:
        out["error"] = _tidy(out["error"].replace(DRAW_SLOT, text))
        return out
    notes = [str(n) for n in out.get("notes") or [] if n]
    if any(DRAW_SLOT in n for n in notes):
        out["notes"] = [t for t in (_tidy(n.replace(DRAW_SLOT, text)) for n in notes) if t]
    elif lines:
        out["notes"] = [*notes, *lines]
    return out


def _tidy(text: str) -> str:
    """Spaces squeezed, each line its own paragraph (the chat's markdown runs single
    line breaks together), empty lines dropped."""
    return "\n\n".join(" ".join(line.split()) for line in text.split("\n") if line.strip())


async def draw_node(ctx: Any, node_input: Any):
    """The create and edit branches' draw step: what they queued is drawn, its lines put
    in the summary for their finalize; the summary passes on unchanged with none."""
    from app.agents.graph.manage_finalize import _coerce_summary

    from app.agents.graph.pipeline.carousel_draw import DECK_KEY, run_deck

    state = ctx.state
    summary = dict(node_input) if isinstance(node_input, dict) else _coerce_summary(node_input)
    if state.get(DECK_KEY):
        # A carousel's slides: its own executor, its own cap; then its placement.
        lines = []
        async for event in run_deck(state, summary):
            if event.output is not None:
                lines = list(event.output)
            else:
                yield event
        summary = _with_lines(summary, lines)
    cards = list(state.get(TURN_DRAW_QUEUE_KEY) or [])
    state[TURN_DRAW_QUEUE_KEY] = None
    if not cards:
        yield Event(output=summary)
        return
    lines: list[str] = []
    async for event in draw(state, cards):
        if event.output is not None:
            lines = list(event.output[1])
        else:
            yield event
    yield Event(output=_with_lines(summary, lines))


__all__ = [
    "DRAW_SLOT", "MAX_DRAWS", "NOTHING_CHARGED", "closing_message", "draw", "draw_node", "grouped_lines", "left_out_line", "queue", "refused_line",
    "request", "run",
]
