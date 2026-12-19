"""A carousel's slides drawn and put on its post, then the post placed.

``create_place`` queues the turn's one carousel post (:func:`queue_deck`: the slides the
writer returned, staged by ``carousel.stage``) instead of placing it; ``create_draw``
(``image_draw.draw_node``) runs :func:`run_deck` before its finalize:

* **cost up front** — every slide priced as the job prices it (the cover with the user's
  photos it starts from, each follower with the cover too) against the spendable balance,
  and the hourly limit's room for all of them (``jobs.hourly_wait``). Short of either,
  nothing is drawn: one refused ``image`` card (``credit_limit`` / ``rate_limited``) says
  why for the whole deck.
* **the cover first**, then the followers at once, each with the cover as its first
  reference photo so lettering, palette and scene match. A cover that fails stops the deck.
  A follower whose generation failed retryably is drawn once more when the hour has room;
  a slide that was made but could not go on the post is never redrawn.
* each slide is an ``image`` card with ``carousel_id`` / ``slide`` / ``carousel_post_id``
  (``chat_turn.card`` copies them from its turn), its prompt built here: the lettering
  first and never cut, then the deck's look, then its scene. Never "slide" or "N/M" in a
  prompt: the model draws it.
* **settled** — the slides put in their order on the post and each given its alt text
  (headline, line, scene); only with every slide on the post is the post placed, the
  saved draft checked to hold every slide copied in order (``studio_placement.place``'s
  ``verify``). Photos mode (the user's photos are the slides) draws nothing: it is checked
  and placed the same way.

The ordinary image cap (``image_draw.MAX_DRAWS``) is not this executor's: it draws up to
``carousel.DRAW_MAX`` slides.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from google.adk.events import Event

from app.agents.generation_turn import generation_id, no_ai_images, warn
from app.agents.graph.pipeline import carousel
from app.agents.graph.pipeline.image_draw import NO_AI_IMAGES_LINE
from app.agents.graph.progress import progress_event
from app.agents.shared.constants import TURN_DRAWS_KEY
from app.edition_text import sold

logger = logging.getLogger(__name__)

#: The carousel ``create_place`` queued for ``create_draw``.
DECK_KEY = "_turn_carousel_deck"
#: A slide's prompt: lettering + look + scene (the image service takes up to 2000).
SLIDE_PROMPT_CHARS = 1500
#: A follower's failure worth one more try in the turn.
RETRYABLE = ("timeout", "no_image", "internal_error", "provider_error")


# ─── queueing (create_place) ───────────────────────────────────────────────────
def deck_posts(state: Any, posts: list[dict]) -> list[dict]:
    """This turn's new posts whose media are slides (drawn or the user's photos)."""
    ids = carousel.deck_ids(state)
    return [p for p in posts if str(p.get("id")) in ids]


def _account_platform(state: Any, post: dict) -> Optional[str]:
    """The network of the account the post goes to; None on no account."""
    from app.agents.tools.post_limits import post_account
    from app.services.studio_drafts import ACCOUNTS_CLEARED_KEY

    if post.get(ACCOUNTS_CLEARED_KEY):
        return None
    # Its own account alone: a deck on none is kept on no account when written for another
    # network (below), never moved to one there by its written-for account.
    own = post_account(state, post) if post.get("social_connection_id") else None
    if own:
        return own.get("platform")
    return state.get("social_connection_platform") if state.get("social_connection_id") else None


def keep_network(state: Any, post: dict) -> tuple[dict, bool]:
    """A deck written for a network its account is not on (Instagram copy in an X chat) keeps
    that network with no account (``ACCOUNTS_CLEARED_KEY``): no placement, now or later,
    can send it to the other network's account. ``(post as staged, cleared)``."""
    from app.services.studio_drafts import ACCOUNTS_CLEARED_KEY

    entry = carousel.staged(state, post.get("id")) or {}
    network = entry.get("network")
    platform = _account_platform(state, post)
    if not network or platform is None or platform == network:
        return post, platform is None and bool(network) and not post.get("social_connection_id") \
            and not state.get("social_connection_id")
    post = {**post, "social_connection_id": None, ACCOUNTS_CLEARED_KEY: True}
    state[f"_pending_post:{post['id']}"] = post
    logger.info("[GRAPH:carousel] post %s written for %s, its account is on %s: kept on no account",
                post["id"], network, platform)
    return post, True


def queue_deck(state: Any, post: dict, fields: dict, placement: Optional[dict]) -> list[str]:
    """Queue ``post``'s slides (and its placement, done once they are on it); the lines now."""
    post, cleared = keep_network(state, post)
    entry = carousel.staged(state, post["id"]) or {}
    lines: list[str] = []
    if placement and cleared and generation_id(state) is None:
        name = carousel.label(entry.get("network") or "")
        lines.append(f"It is written for {name}, and no {name} account of yours posts it, so it is not "
                     "scheduled — it stays on the board.")
        placement = None
    state[DECK_KEY] = {"post_id": str(post["id"]), "placement": placement, "fields": dict(fields)}
    return lines


# ─── prompts and cards ─────────────────────────────────────────────────────────
def slide_prompt(slide: dict, style: str, follower: bool, wide: bool = False) -> str:
    """One slide's prompt: its lettering (never cut), then the deck's look and its scene,
    shortened to fit :data:`SLIDE_PROMPT_CHARS`. ``wide``: a 16:9 slide (X, Bluesky), its words
    centred well inside the frame, as a grid timeline crops its edges."""
    words = f'headline "{slide["headline"]}"' + (f', line "{slide["body"]}"' if slide.get("body") else "")
    lettering = (f"Draw exactly these words and no others on the image, as large, clear lettering: {words}. "
                 "Spell every word exactly as written. No numbers, page marks, logos or any other text.")
    if wide:
        lettering += " Centre the lettering, with wide empty margins on every side."
    if follower:
        lettering += (" Match the first attached image's lettering, palette and look exactly, but not its words "
                      "or its layout.")
    room = SLIDE_PROMPT_CHARS - len(lettering)
    style = style.strip().rstrip(".")
    look = carousel.cut(style, max(0, min(len(style), room // 2 - 10)))
    scene = carousel.cut((slide.get("scene") or "").strip().rstrip("."), max(0, room - len(look) - 20))
    return " ".join(p for p in (lettering, f"Look: {look}." if look else "", f"Scene: {scene}." if scene else "") if p)


slide_alt = carousel.slide_alt

#: The shapes a deck's slides may be asked in: a single picture's, but no 9:16 — a feed carousel
#: crops a full-screen slide (its words lost), so a 9:16 ask takes the network's own shape.
SLIDE_ASPECTS = ("1:1", "4:5", "16:9")


def deck_aspect(fields: dict, network: Optional[str]) -> str:
    """The deck's shape: the fixed one the words asked for, else its network's (``carousel.slide_aspect``)."""
    asked = fields.get("image_aspect")
    return asked if asked in SLIDE_ASPECTS else carousel.slide_aspect(network)


def _card(state: Any, post: dict, prompt: str, refs: list[dict], aspect: str, model: str) -> Optional[dict]:
    """A slide's draw: the user's model at its own default tier (bounded size and cost), in the deck's shape."""
    from app.agents.graph.pipeline.image_offer_card import build_card
    from app.services.images.models import IMAGE_MODELS

    card = build_card(prompt, post, refs, aspect=aspect, state=state,
                      model=model, prompt_chars=SLIDE_PROMPT_CHARS)
    if card is None:
        return None
    image_model = IMAGE_MODELS[card["model"]]
    tier = image_model.resolution_or_default(None)
    card.update(resolution=tier.id, price_credits=image_model.tier_price(tier, len(card["references"])))
    return card


def _model(state: Any) -> str:
    from app.agents.graph.pipeline.image_offer_card import chosen_defaults, unpicked_model

    # Every slide after the cover is drawn from the cover: priced with a photo.
    return chosen_defaults(state).get("model") or unpicked_model(state, 1)


def slide_tier_line(state: Any, post: dict) -> str:
    """The reply's line when the words name a resolution for slides to be drawn: each stays at its model's own
    default (:func:`_card`); '' when that is the one named."""
    from app.agents.action_settings import action_image
    from app.agents.generation_turn import field_image
    from app.services.images.models import IMAGE_MODELS

    asked = field_image(state).get("resolution") or action_image(state).get("resolution")
    model = IMAGE_MODELS[_model(state)]
    own = model.resolution_or_default(None).id
    if not asked or asked == own or (carousel.staged(state, post["id"]) or {}).get("mode") != "draw":
        return ""
    return f"Carousel slides are drawn at {model.label}'s own size ({own}), so {asked} isn't used."


# ─── cost up front ─────────────────────────────────────────────────────────────
def _room(user_id: str, total: int, starts: int, highest: float = 0) -> tuple[Optional[str], Optional[int], float]:
    """``(refusal code or None, seconds until the hour has room, spendable balance)``."""
    from app.database import SessionLocal
    from app.models.user import User
    from app.services.images.jobs import hourly_wait
    from app.services.plan_limits import TrialLimit, enforcement_active, trial_caps
    from app.services.publish_credits import publish_credits_available

    db = SessionLocal()
    try:
        user = db.get(User, uuid.UUID(str(user_id)))
        if user is None:
            return "not_started", None, 0.0
        wait = hourly_wait(db, user.id, starts)
        if wait is not None:
            return "rate_limited", wait, 0.0
        if not enforcement_active(user):
            return None, None, float("inf")
        try:
            if total > 0:  # 0: drawn on the user's own local subscription
                trial_caps.require_image(db, user, highest, starts)
        except TrialLimit:
            return "trial_limit", None, 0.0
        available = publish_credits_available(db, user)
        return (None if total <= 0 or available >= total else "credit_limit"), None, max(0.0, float(available))
    finally:
        db.close()


def _deck_refused(card: dict, code: str, deck: dict, total: int, wait: Optional[int]) -> dict:
    from app.agents.graph.pipeline.image_draw import _refused_card

    shown = _refused_card(card, code)
    shown.update(price_credits=total, slides=deck["count"], carousel_id=deck["id"], slide=None,
                 carousel_post_id=deck["post_id"],
                 retry_at=(datetime.now(timezone.utc) + timedelta(seconds=int(wait))).isoformat() if wait else None)
    return shown


# ─── drawing ───────────────────────────────────────────────────────────────────
async def _request(state: Any, card: dict, deck: dict, slide: int) -> tuple[Optional[dict], Optional[dict]]:
    """``(turn, None)`` for a row asked, ``(None, refused card)`` for a coded refusal. The row
    is written to ``TURN_DRAWS_KEY`` at once, so a Stop between requests leaves none unseen."""
    from app.agents.graph.pipeline.image_draw import _ask, _code, _image, _refused_card, _view, remember_alt
    from app.services.chat_attachments.registry import REGISTRY_KEY

    try:
        turn, numbered = await asyncio.to_thread(
            _ask, str(state.get("_user_id")), str(state.get("_session_id")), _view(state), _image(card))
    except Exception as exc:  # noqa: BLE001 - a coded refusal is the slide's card; anything else propagates
        code = _code(exc)
        if code is None:
            raise
        shown = _refused_card(card, code)
        shown.update(carousel_id=deck["id"], slide=slide, carousel_post_id=deck["post_id"])
        return None, shown
    if numbered:
        state[REGISTRY_KEY] = numbered
    if card.get("alt"):
        remember_alt(state, turn["generation_id"], card["alt"])
    copy = (deck.get("slides") or [])[slide - 1] if slide <= len(deck.get("slides") or []) else {}
    carousel.remember_slide(state, turn["generation_id"], {
        "carousel_id": deck["id"], "slide": slide, "style": deck.get("style") or "", "aspect": deck.get("aspect"),
        **{k: copy.get(k) or "" for k in ("headline", "body", "scene")},
    })
    turn = {**turn, "carousel_id": deck["id"], "slide": slide, "carousel_post_id": deck["post_id"]}
    state[TURN_DRAWS_KEY] = [*(state.get(TURN_DRAWS_KEY) or []), turn]
    return turn, None


async def _draw(state: Any, turns: list[dict]) -> list[dict]:
    """Draw ``turns`` at once on worker threads, then finish each in order (its chat photo,
    its place on the post): the cards. A Stop cancels the node, never a drawing thread."""
    from app.agents.graph.pipeline.image_draw import _restage, _view
    from app.agents.graph.pipeline.image_run import apply_finished
    from app.services.images import chat_turn

    gone = [threading.Event() for _ in turns]
    stopped = chat_turn.stop_asked(state)
    try:
        await asyncio.gather(*(
            asyncio.to_thread(chat_turn.run, turn["generation_id"], turn.get("source"), flag, "", None, stopped)
            for turn, flag in zip(turns, gone)
        ))
    except asyncio.CancelledError:
        for flag in gone:
            flag.set()
        raise
    cards = []
    for turn in turns:
        finished = await asyncio.to_thread(chat_turn.finish, str(state.get("_user_id")), _view(state), turn)
        apply_finished(state, finished, log=False)
        for post in finished.posts:
            _restage(state, post)
        cards.append(finished.card)
        logger.info("[GRAPH:carousel] slide %s %s placed=%s reason=%s", turn.get("slide"),
                    finished.card["generation"]["status"], bool(finished.card.get("placed")),
                    finished.card.get("reason_code"))
    return cards


def _made(card: Optional[dict]) -> bool:
    return bool(card) and (card.get("generation") or {}).get("status") == "succeeded"


def _on_post(card: Optional[dict]) -> bool:
    return _made(card) and bool((card.get("placed") or {}).get("media_id"))


def _retryable(card: Optional[dict]) -> bool:
    generation = (card or {}).get("generation") or {}
    return generation.get("status") == "failed" and generation.get("error_code") in RETRYABLE


def _charged(cards: list[dict]) -> float:
    return sum(float((c.get("generation") or {}).get("credits_charged") or 0) for c in cards if c)


# ─── settling: order, alt, placement ───────────────────────────────────────────
def _settle(user_id: str, media_ids: list[str], alts: list[str]) -> Optional[str]:
    """Put the slides first on their post in order and give each its alt; the post's id."""
    from app.database import SessionLocal
    from app.models.post_media import PostMedia
    from app.services import post_generation_receipts as receipts
    from app.services.media import get_post_media, reorder_media

    db = SessionLocal()
    try:
        ids = [uuid.UUID(m) for m in media_ids]
        rows = {r.id: r for r in db.query(PostMedia).filter(PostMedia.id.in_(ids)).all()}
        if not rows:
            return None
        post_id = next(iter(rows.values())).post_id
        change = receipts.begin(db, post_id)
        for media_id, alt in zip(ids, alts):
            if media_id in rows and alt:
                rows[media_id].alt_text = alt
        receipts.end(db, change)
        db.commit()
        current = [m.id for m in get_post_media(db, post_id)]
        wanted = [*[i for i in ids if i in current], *[i for i in current if i not in ids]]
        if wanted != current:
            reorder_media(db, uuid.UUID(str(user_id)), post_id, wanted)
        return str(post_id)
    finally:
        db.close()


def _shadow_ids(db, post: dict) -> list:
    from app.services.media import get_post_media

    shadow = post.get("db_post_id")
    return [m.id for m in get_post_media(db, uuid.UUID(str(shadow))) if m.status == "uploaded"] if shadow else []


def verify_copy(expected: int):
    """``studio_placement.place``'s check: the draft holds every slide of the shadow,
    each copied from it, in the shadow's order (``copy_post_media`` skips a failed copy)."""
    def verify(db, session_post: dict, draft) -> bool:
        from app.services.media import get_post_media

        shadow = _shadow_ids(db, session_post)
        copied = [m.copied_from_id for m in get_post_media(db, draft.id) if m.status == "uploaded"]
        ok = len(shadow) >= expected and copied == shadow
        if not ok:
            logger.warning("[GRAPH:carousel] draft %s holds %d of the shadow's %d slides in order", draft.id,
                           sum(1 for a, b in zip(copied, shadow) if a == b), len(shadow))
        return ok
    return verify


def _photo_slides_match(user_id: str, post: dict, photo_ids: list[str]) -> bool:
    """Photos mode: the post's media are the chosen photos' copies, in the order sent."""
    from app.database import SessionLocal
    from app.services.chat_attachments.attach import file_photo_key, photo_key
    from app.services.media import get_post_media

    if not post.get("db_post_id"):
        return False
    db = SessionLocal()
    try:
        media = [m for m in get_post_media(db, uuid.UUID(str(post["db_post_id"]))) if m.status == "uploaded"]
        return [file_photo_key(m.file_name) for m in media] == [photo_key(uuid.UUID(i)) for i in photo_ids]
    finally:
        db.close()


async def _place_deck(state: Any, post: dict, queued: dict, expected: int, summary: dict) -> tuple[list[str], list[dict]]:
    """The deck's placement once every slide is on it: ``(lines, receipt cards)``."""
    from app.agents.graph.pipeline.create_place import run_placement

    placement = queued.get("placement")
    if not placement:
        return [], []
    # The draw restaged the post (its shadow id, media rev): place that one, not the copy taken before it.
    post = state.get(f"_pending_post:{post.get('id')}") or post
    results, lines, cards = await run_placement(state, [post], [post], queued.get("fields") or {}, placement,
                                                summary, verify=verify_copy(expected))
    if any(r.get("code") == "save_incomplete" for r in results):
        lines = [line for line in lines if line] + [
            "The carousel's save was incomplete (not every slide was copied), so nothing was saved or "
            "scheduled — it stays on the board whole. Ask again to place it."]
    return lines, cards


async def _unplaced(state: Any, post: dict, queued: dict, expected: int, summary: dict) -> tuple[list[str], list[dict]]:
    """A carousel without every slide: not placed, but a ``generate_post`` request's is kept as an undated draft with the
    ``expected`` slides it has."""
    if generation_id(state) is None or not queued.get("placement"):
        return _unplaced_line(queued), []
    if queued["placement"].get("kind") not in ("drafts", "free_slots"):
        warn(state, "not_scheduled", "schedule", field="carousel_incomplete")
    kept = {**queued, "placement": {**queued["placement"], "kind": "drafts"}}
    return await _place_deck(state, post, kept, expected, summary)


def _unplaced_line(queued: dict) -> list[str]:
    return ["The carousel is not saved or scheduled: not every slide is on it yet."] if queued.get("placement") else []


def _photos_label(numbers: list[int]) -> str:
    return f"photo{'s' if len(numbers) > 1 else ''} {', '.join(map(str, numbers))}"


def deck_refs(state: Any, fields: dict, max_refs: int) -> tuple[list[dict], list[dict], list[str]]:
    """``(the cover's references, each follower's photos after the cover, lines)``: the user's
    photos the slides start from (``image_photos``), then the ones they follow as an example
    (``image_example_photos``, role example —: a carousel "in this style" never sent
    its photo). The cover takes them within the model's limit, bases first; each follower the
    cover first, then as many as the limit leaves. Any left out is named."""
    from app.agents.graph.pipeline.image_offer_card import as_examples, chat_photo_refs, is_example, without_copies

    numbers = [n for n in fields.get("image_photos") or [] if isinstance(n, int)]
    base_refs, lines = chat_photo_refs(state, numbers)
    examples, more = chat_photo_refs(state, [n for n in fields.get("image_example_photos") or [] if n not in numbers])
    lines += more
    photos = without_copies(state, [*base_refs, *as_examples(examples)])
    cover, followers = photos[:max_refs], photos[:max(0, max_refs - 1)]
    out_cover = photos[max_refs:]
    out_followers = [p for p in photos[max(0, max_refs - 1):max_refs] if p.get("n")]
    out_bases = [p["n"] for p in out_cover if p.get("n") and not is_example(p)]
    out_examples = [p["n"] for p in out_cover if p.get("n") and is_example(p)]
    if out_bases:
        lines.append(f"A slide takes at most {max_refs} photos as its base, so {_photos_label(out_bases)} "
                     f"{'are' if len(out_bases) > 1 else 'is'} left out.")
    if out_examples:
        one = len(out_examples) == 1
        lines.append(f"A slide takes at most {max_refs} photos in all, so {_photos_label(out_examples)} "
                     f"{'isn' if one else 'aren'}'t used as {'an example' if one else 'examples'}.")
    if out_followers:
        numbers = [p["n"] for p in out_followers]
        lines.append(f"Slides 2 on start from the cover, so {_photos_label(numbers)} "
                     f"{'are' if len(numbers) > 1 else 'is'} used for the cover only.")
    return cover, followers, lines


# ─── the step ──────────────────────────────────────────────────────────────────
async def run_deck(state: Any, summary: dict):
    """Draw (or check) the queued carousel, settle and place it: yields progress chips, then
    ``Event(output=lines)`` — the reply's English lines."""
    from app.agents.graph.schedule_finalize import log_cards
    from app.agents.graph.pipeline.turn_headline import board_number, merged_board
    from app.services.images.models import IMAGE_MODELS

    queued = state.get(DECK_KEY)
    state[DECK_KEY] = None
    post = state.get(f"_pending_post:{(queued or {}).get('post_id')}")
    entry = carousel.staged(state, (queued or {}).get("post_id"))
    if not isinstance(queued, dict) or not isinstance(post, dict) or not entry:
        yield Event(output=[])
        return
    fields = queued.get("fields") or {}
    number = board_number(merged_board(state), post["id"])
    where = f"post {number}" if number else "the post"

    if entry.get("mode") == "photos":
        photo_ids = _photo_ids(state, entry.get("photos") or [])
        if not await asyncio.to_thread(_photo_slides_match, str(state.get("_user_id")), post, photo_ids):
            if generation_id(state) is None:
                yield Event(output=["Not every photo went onto the carousel in order, so it is not saved or scheduled."
                                    if queued.get("placement") else
                                    "Not every photo went onto the carousel in order — check its media row."])
                return
            lines, receipts = await _unplaced(state, post, queued, 0, summary)
            log_cards(state, receipts)
            yield Event(output=["Not every photo went onto the carousel in order — check its media row.", *lines])
            return
        lines, cards = await _place_deck(state, post, queued, len(photo_ids), summary)
        log_cards(state, cards)
        yield Event(output=lines)
        return

    if no_ai_images(state):
        lines, receipts = await _unplaced(state, post, queued, 0, summary)
        log_cards(state, receipts)
        yield Event(output=[NO_AI_IMAGES_LINE, *lines])
        return
    slides = entry.get("slides") or []
    count = len(slides)
    model = _model(state)
    max_refs = IMAGE_MODELS[model].max_references
    cover_refs, follower_photos, ref_lines = deck_refs(state, fields, max_refs)
    style = entry.get("style") or ""
    aspect = deck_aspect(fields, entry.get("network"))
    wide = aspect == "16:9"
    deck = {"id": str(uuid.uuid4()), "post_id": str(post["id"]), "count": count, "slides": slides, "style": style,
            "aspect": aspect}
    cover = _card(state, post, slide_prompt(slides[0], style, False, wide), cover_refs, aspect, model)
    if cover is None:
        lines, receipts = await _unplaced(state, post, queued, 0, summary)
        log_cards(state, receipts)
        yield Event(output=["The carousel couldn't be drawn.", *lines])
        return
    cover["alt"] = slide_alt(slides[0])
    image_model = IMAGE_MODELS[cover["model"]]
    tier = image_model.resolution_or_default(None)
    follower_price = image_model.tier_price(tier, 1 + len(follower_photos))
    total = int(cover["price_credits"]) + follower_price * (count - 1)
    code, wait, _balance = await asyncio.to_thread(
        _room, str(state.get("_user_id")), total, count, max(int(cover["price_credits"]), follower_price))
    if code is not None:
        lines, receipts = await _unplaced(state, post, queued, 0, summary)
        log_cards(state, [_deck_refused(cover, code, deck, total, wait), *receipts])
        yield Event(output=[f"Couldn't draw the {count} slides — see below.", *lines])
        return

    yield progress_event(f"draw_slides_{count}" + ("" if aspect == "4:5" else "_" + aspect.replace(":", "x")))
    turn, refused = await _request(state, cover, deck, 1)
    cards: list[Optional[dict]] = [None] * count
    if refused is not None:
        lines, receipts = await _unplaced(state, post, queued, 0, summary)
        log_cards(state, [refused, *receipts])
        yield Event(output=["The cover slide couldn't start — see below, so no slide was drawn.",
                            *lines])
        return
    cards[0] = (await _draw(state, [turn]))[0]
    log_cards(state, [cards[0]])  # kept by itself: a Stop while the rest draw keeps the cover's card
    if not _on_post(cards[0]):
        why = ("it was made but could not go on the post" if _made(cards[0]) else "it could not be made")
        lines, receipts = await _unplaced(state, post, queued, 0, summary)
        log_cards(state, receipts)
        yield Event(output=[f"The cover slide {why}, so the other slides were not drawn"
                            f"{'' if _made(cards[0]) else sold(' and nothing was charged')}.", *lines])
        return

    cover_ref = {"kind": "chat_photo", "id": str(cards[0]["chat_photo_id"]), "n": cards[0].get("photo_n"), "url": None}
    follower_refs = [cover_ref, *follower_photos]
    followers = {}
    for n in range(2, count + 1):
        card = _card(state, post, slide_prompt(slides[n - 1], style, True, wide), follower_refs, aspect, model)
        if card is not None:
            card["alt"] = slide_alt(slides[n - 1])
            followers[n] = card
    refused_cards: list[dict] = []
    asked: list[dict] = []
    for n, card in followers.items():
        turn, refused = await _request(state, card, deck, n)
        if refused is not None:
            refused_cards.append(refused)
            cards[n - 1] = refused
        else:
            asked.append(turn)
    if refused_cards:
        log_cards(state, refused_cards)
    for turn, card in zip(asked, await _draw(state, asked) if asked else []):
        cards[turn["slide"] - 1] = card

    # One more try, in the turn, for a follower whose generation failed retryably.
    again = [n for n in range(2, count + 1) if _retryable(cards[n - 1]) and n in followers]
    rate_note = ""
    if again:
        code, wait, _ = await asyncio.to_thread(_room, str(state.get("_user_id")), 0, len(again))
        if code == "rate_limited":
            at = datetime.now(timezone.utc) + timedelta(seconds=int(wait or 0))
            rate_note = (f"The hourly image limit is reached, so slide{'s' if len(again) > 1 else ''} "
                         f"{', '.join(map(str, again))} could not be redrawn now — ask again after "
                         f"{at.strftime('%H:%M')} UTC.")
        else:
            retry_turns = []
            for n in again:
                card = {**followers[n]}
                turn, refused = await _request(state, card, deck, n)
                if turn is not None:
                    retry_turns.append(turn)
            for turn, card in zip(retry_turns, await _draw(state, retry_turns) if retry_turns else []):
                cards[turn["slide"] - 1] = card
    made_cards = [c for c in cards[1:] if c is not None and c.get("generation")]
    log_cards(state, made_cards)

    placed = [c for c in cards if _on_post(c)]
    charged = _charged([c for c in cards if c])
    alts = [slide_alt(s) for s in slides]
    media_ids = [str(c["placed"]["media_id"]) if _on_post(c) else None for c in cards]
    await asyncio.to_thread(_settle, str(state.get("_user_id")), [m for m in media_ids if m],
                            [a for a, m in zip(alts, media_ids) if m])
    credits = f" — {charged:g} credit{'s' if charged != 1 else ''} charged" if charged else ""
    lines = [f"Drew {len(placed)} of {count} slides onto {where}{credits}."
             if len(placed) < count else f"Drew {count} slides onto {where}{credits}."]
    unplaced = [n for n, c in enumerate(cards, 1) if _made(c) and not _on_post(c)]
    missing = [n for n, c in enumerate(cards, 1) if not _made(c)]
    if unplaced:
        lines.append(f"Slide{'s' if len(unplaced) > 1 else ''} {', '.join(map(str, unplaced))} "
                     "{} made and charged but could not go on the post: {} in this chat."
                     .format("were" if len(unplaced) > 1 else "was", "they are" if len(unplaced) > 1 else "it is"))
    if missing:
        lines.append(f"Slide{'s' if len(missing) > 1 else ''} {', '.join(map(str, missing))} couldn't be made "
                     "(nothing charged for {}) — press Try again on {} card below."
                     .format("them" if len(missing) > 1 else "it", "its" if len(missing) == 1 else "each"))
    if rate_note:
        lines.append(rate_note)
    lines += ref_lines
    if len(placed) == count:
        place_lines, receipts = await _place_deck(state, post, queued, count, summary)
        lines += place_lines
        log_cards(state, receipts)
    else:
        more, receipts = await _unplaced(state, post, queued, len(placed), summary)
        lines += more
        log_cards(state, receipts)
    yield Event(output=lines)


def _photo_ids(state: Any, numbers: list[int]) -> list[str]:
    from app.agents.graph.pipeline import photo_notes

    live = {int(e["n"]): str(e["id"]) for e in photo_notes.live_entries(state)}
    return [live[n] for n in numbers if n in live]


__all__ = ["DECK_KEY", "deck_posts", "queue_deck", "run_deck", "slide_alt", "slide_prompt", "verify_copy"]
