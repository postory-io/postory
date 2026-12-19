"""What came of each image card's click, read on the session's GET.

A reply's ``image_offer`` card (``agents/graph/pipeline/create_place.image_offer``)
carries an ``offer_id``: the idempotency key of its one click, so the generation
that click started is the ``image_generations`` row with that key
(``services/images/jobs``) — or, when the click sent the image turn (S2/S3: the turn
carries the card's ``offer_id`` and a fresh key), the generation of the newest ``image``
card carrying that ``offer_id`` (:func:`_offer_generations`). After a reload the card is read back here —
:func:`read_image_offers` finds those rows (one query, plus one for the stored
images; blocking, call it through ``run_off_loop``) and :func:`apply_image_offers`
puts each on its card as ``generation``: a made image shows done with its
thumbnail and charge, one still drawing shows its progress, never a fresh
"Generate image" that invites a second press. A failed one (charged nothing) is
given too: the card's next press makes a new generation.

An image turn's ``image`` card (``agents/graph/pipeline/image_run.py``)
names its generation by id (``generation.id``): it is read back the same way, with the
chat photo it became (``chat_photo_id``, its ``url`` — none once deleted or expired)
and that photo's chat number from the registry, so a card logged while the image was
still drawing (a stopped turn) shows it once made — numbered before the next send writes
it: the state read here is the one ``chat_turn.shown`` gives, by that send's own call
(``chat_turn.late``), so the number shown is the one kept. Its ``placed`` is where the image is
now, not only where its turn put it: the board posts holding a copy of its chat photo
(the copy's file name, written by ``chat_attachments.attach``: :func:`_placements`) —
put there later by the agent or "Add to post" too. One no longer on a post whose copy a
newer image took the place of (a later image turn's ``placed.replaced_media_id``, or a
post card's Edit with AI: its generation's ``replace_media_id``) is ``replaced_on``
that post — a copy put there after its turn too, known by the replaced copy's chat
photo key: a later image turn's ``placed.replaced_photo_key`` (``chat_turn._place``) or a
post card Edit with AI's ``image_generations.replaced_photo_key`` (``store.on_post``),
the newest of them (:func:`_replaced_copies`). A copy taken off by hand leaves no trace
(its row is deleted, and its library entry is the chat photo's own), so that card keeps
its turn's reason.
It also says every place it is on (``placed_on``) and the posts another version of it stands on
(``replaces_on``, its Replace button; :func:`_versions`).
``reason_code`` stays what the turn did, but a draw stopped (``stopped``) whose post
has left the board since (the rescue's ``closing.target_post_id``) reads ``post_gone``.

A generation left open past its time (a draw a worker restart lost) is closed here
as the dialog's poll closes it (``jobs.close_stale``), so its card shows the failure
with Try again, never "drawing" forever. A stopped turn's message said its images were
still being drawn: it reads what came of each as they come (:func:`_content`, from the
``closing`` the rescue put on its cards, the image turn's and the drawn ones alike).
"""

from __future__ import annotations

from typing import Optional
from uuid import UUID

from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
from app.schemas.images import ImageOfferGeneration
from app.schemas.session import CarouselSlideNow, ChatMessage, ImageCardElement, ImageCardPlacement
from app.services.images.versions import placements as placements_of


def _uuid(value) -> Optional[UUID]:
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


def _offer_keys(state: dict) -> list[UUID]:
    """Every logged ``image_offer`` card's ``offer_id``, in order, once each."""
    keys: list[UUID] = []
    for entry in state.get(ACTION_CARDS_LOG_KEY) or []:
        for card in (entry or {}).get("cards") or [] if isinstance(entry, dict) else []:
            if isinstance(card, dict) and card.get("kind") == "image_offer" and (key := _uuid(card.get("offer_id"))):
                keys.append(key)
    return list(dict.fromkeys(keys))


def _image_ids(state: dict) -> list[UUID]:
    """Every logged ``image`` card's generation id, once each."""
    from app.services.images.chat_turn import logged_generation_ids

    return [key for key in (_uuid(i) for i in sorted(logged_generation_ids(state.get(ACTION_CARDS_LOG_KEY)))) if key]


def _offer_generations(cards: list[dict]) -> dict[str, str]:
    """``{offer_id: generation id}`` from the ``image`` cards an offer's click made (the
    image turn copies the offer's ``offer_id`` onto its card); a later click wins."""
    out: dict[str, str] = {}
    for card in cards:
        offer, gen = _uuid(card.get("offer_id")), card.get("generation")
        if offer is not None and isinstance(gen, dict) and gen.get("id"):
            out[str(offer)] = str(gen["id"])
    return out


def _image_cards(state: dict) -> list[dict]:
    """Every logged ``image`` card (dicts, in order)."""
    return [
        card
        for entry in state.get(ACTION_CARDS_LOG_KEY) or [] if isinstance(entry, dict)
        for card in entry.get("cards") or []
        if isinstance(card, dict) and card.get("kind") == "image"
    ]


def board_posts(state: dict) -> dict[UUID, tuple[int, str, dict]]:
    """``{DB post id: (board number, session post id, the board post)}``: the post each
    board card's media lives on — its saved draft once saved, else its shadow
    (``posts.card_post_id``; a draft deleted since leaves the board, ``board_view``)."""
    out: dict[UUID, tuple[int, str, dict]] = {}
    for index, post in enumerate(p for p in state.get("posts") or [] if isinstance(p, dict)):
        db_id = _uuid(post.get("saved_draft_id")) or _uuid(post.get("db_post_id"))
        if db_id is not None and db_id not in out:
            out[db_id] = (index + 1, str(post.get("id")), post)
    return out


def _placements(db, user_id: UUID, board: dict[UUID, tuple[int, str, dict]], photo_ids: list[UUID]) -> dict[str, list[dict]]:
    """``{chat photo id: [placement, …]}`` — the board posts holding a copy of each photo
    now, by board number, with the thread part it is on (``images.versions.copies``: a copy
    is known by its file name, one put there from the library by the photo's library file)."""
    from app.services.images import versions
    from app.services.images.chat_turn import thread_part

    if not board or not photo_ids:
        return {}
    entries = [{"id": str(photo_id)} for photo_id in photo_ids]
    held = versions.copies(db, user_id, list(board), entries, versions.photo_assets(db, user_id, entries))
    out: dict[str, list[dict]] = {}
    for post_id, items in held.items():
        number, session_post_id, post = board[post_id]
        for item in items:
            for photo in item["chat_ids"]:
                out.setdefault(photo, []).append({
                    "session_post_id": session_post_id, "number": number, "media_id": item["id"],
                    "part": thread_part(post, item["part"] - 1),
                })
    return {photo: sorted(found, key=lambda p: p["number"]) for photo, found in out.items()}


def _versions(db, user_id: UUID, state: dict, board: dict[UUID, tuple[int, str, dict]], entries: list[dict],
              photo_ids: list[UUID]) -> dict[str, dict]:
    """``{chat photo id: {"versions", "version_of", "replaces_on"}}`` (``images.versions``): the photos
    that are versions of it, the one it redraws, and the board posts that can change where another version stands
    now and it does not (that version's media, as Replace would swap it)."""
    from app.services.chat_attachments.post_replace import changeable
    from app.services.images import versions
    from app.services.images.chat_turn import thread_part

    if not photo_ids:
        return {}
    assets = versions.photo_assets(db, user_id, entries)
    known = versions.families(state, entries=entries, assets=assets)
    numbers, parents = versions.numbers(entries), versions.parents(state, entries)
    held = versions.copies(db, user_id, list(board), entries, assets) \
        if any(len(known.get(str(i)) or ()) > 1 for i in photo_ids) else {}
    can = changeable(db, user_id, {i: board[i] for i in held})
    out: dict[str, dict] = {}
    for photo_id in map(str, photo_ids):
        of = versions.family(known, photo_id)
        on = [
            {"session_post_id": board[i][1], "number": board[i][0], "media_id": item["id"],
             "part": thread_part(board[i][2], item["part"] - 1)}
            for i, items in held.items() if i in can and len(of) > 1
            for item in versions.to_replace(items, of, numbers, photo_id=photo_id)
        ]
        out[photo_id] = {"versions": sorted(of), "version_of": parents.get(photo_id),
                         "replaces_on": sorted(on, key=lambda p: (p["number"], p["part"] or 1))}
    return out


def _replaced_copies(db, user_id: UUID, board: dict[UUID, tuple[int, str, dict]], cards: list[dict],
                     made: list, photo_ids: list[UUID]) -> dict[str, dict]:
    """``{chat photo key: {"session_post_id", "media_id"}}``: the newest image that took
    the place of a copy of that photo on a board post — a later image turn (its card's
    ``placed.replaced_photo_key``, ``chat_turn._place``) or a post card's Edit with AI
    (its generation's ``replaced_photo_key``, ``images.store.on_post``). Both read the
    copy's file name before it came off."""
    from datetime import datetime, timezone

    from app.models.image_generation import ImageGeneration
    from app.services.chat_attachments.attach import photo_key

    keys = {photo_key(photo_id) for photo_id in photo_ids}
    if not keys:
        return {}
    finished = {str(row.id): row.finished_at for row in made}
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    found: list[tuple[datetime, str, dict]] = []
    for card in cards:
        gen = card.get("generation")
        for placed in placements_of(card) if isinstance(gen, dict) else []:
            if placed.get("replaced_media_id") and placed.get("replaced_photo_key") in keys:
                found.append((finished.get(str(gen.get("id"))) or oldest, str(placed["replaced_photo_key"]), {
                    "session_post_id": str(placed["session_post_id"]), "media_id": str(placed["replaced_media_id"]),
                }))
    direct = db.query(ImageGeneration.post_id, ImageGeneration.replace_media_id,
                      ImageGeneration.replaced_photo_key, ImageGeneration.finished_at).filter(
        ImageGeneration.user_id == user_id, ImageGeneration.status == "succeeded",
        ImageGeneration.replaced_photo_key.in_(list(keys)), ImageGeneration.post_id.in_(list(board)),
    ).all() if board else []
    for row in direct:
        if row.post_id in board:
            found.append((row.finished_at or oldest, row.replaced_photo_key, {
                "session_post_id": board[row.post_id][1], "media_id": str(row.replace_media_id),
            }))
    out: dict[str, dict] = {}
    for _at, key, on in sorted(found, key=lambda item: item[0]):
        out[key] = on
    return out


def _replaced(db, user_id: UUID, cards: list[dict]) -> set[str]:
    """The media ids among the image cards' placements a newer image took the place of:
    a later image turn's (its card's ``placed.replaced_media_id``) or a post card's Edit
    with AI (its generation's ``replace_media_id``)."""
    from app.models.image_generation import ImageGeneration

    placed = [p for card in cards for p in placements_of(card)]
    out = {str(p["replaced_media_id"]) for p in placed if p.get("replaced_media_id")}
    media_ids = [m for m in (_uuid(p.get("media_id")) for p in placed) if m is not None and str(m) not in out]
    if media_ids:
        out.update(str(m) for (m,) in db.query(ImageGeneration.replace_media_id).filter(
            ImageGeneration.user_id == user_id, ImageGeneration.replace_media_id.in_(media_ids),
            ImageGeneration.status == "succeeded",
        ).all())
    return out


#: ``read_image_offers`` keys an ``image`` card's read by its generation id under this prefix.
IMAGE_KEY = "image:"


def read_image_offers(state: dict) -> dict[str, dict]:
    """The session's image cards' reads (:func:`_read_images`) and its video cards' (``video_offers.read``,
    keys of their own), one dict for :func:`apply_image_offers`."""
    from app.services.sessions import video_offers

    return {**_read_images(state), **video_offers.read(state)}


def _in_elements(db, user_id, photo_ids: list) -> dict[str, dict]:
    """``{chat photo id: {"id", "slug", "name"}}``: the user's element that holds the photo's Media copy (its
    ``source_asset_id``), the first by the elements' order — the card's Edit element in place of Add."""
    from app.models.chat_attachment import ChatAttachment
    from app.models.element import Element

    if not photo_ids:
        return {}
    assets = {
        str(photo.source_asset_id): str(photo.id)
        for photo in db.query(ChatAttachment).filter(ChatAttachment.id.in_(photo_ids), ChatAttachment.source_asset_id.isnot(None)).all()
    }
    if not assets:
        return {}
    out: dict[str, dict] = {}
    for element in db.query(Element).filter(Element.user_id == user_id).order_by(Element.order, Element.created_at).all():
        for asset_id in element.asset_ids or []:
            photo_id = assets.get(str(asset_id))
            if photo_id and photo_id not in out:
                out[photo_id] = {"id": str(element.id), "slug": element.slug, "name": element.name}
    return out


def _read_images(state: dict) -> dict[str, dict]:
    """``{offer_id: generation}`` for the session's own user's clicks
    (:class:`~app.schemas.images.ImageOfferGeneration` fields), and
    ``{"image:<generation id>": {"generation", "chat_photo_id", "photo_n", "sent_prompt", "placements",
    "replaced_on", "closing"}}`` for its image turns' cards (``placements``: where its image
    is now, present only for a made image; ``closing``: a stopped turn's, which words its
    message anew: :func:`_content`). Closes the stale open ones first (``jobs.close_stale``)."""
    from datetime import datetime, timezone

    from app.database import SessionLocal
    from app.models.chat_attachment import ChatAttachment
    from app.models.image_generation import ImageGeneration
    from app.models.post_media import PostMedia
    from app.services.chat_attachments import registry
    from app.services.chat_attachments.attach import photo_key
    from app.services.images import jobs
    from app.services.images.chat_turn import MEDIA_MIX, NO_TARGET, POST_FULL, POST_GONE, POST_UNAVAILABLE, STOPPED

    #: The reasons a turn left its image in the chat (the card's "Not attached — …").
    left_in_chat = (NO_TARGET, POST_FULL, MEDIA_MIX, POST_UNAVAILABLE, POST_GONE)

    state = state or {}
    user_id = _uuid(state.get("_user_id"))
    keys, image_ids = _offer_keys(state), _image_ids(state)
    if user_id is None or not (keys or image_ids):
        return {}
    db = SessionLocal()
    try:
        rows = db.query(ImageGeneration).filter(
            ImageGeneration.user_id == user_id, ImageGeneration.idempotency_key.in_(keys),
        ).all() if keys else []
        made = db.query(ImageGeneration).filter(
            ImageGeneration.user_id == user_id, ImageGeneration.id.in_(image_ids),
        ).all() if image_ids else []
        jobs.close_stale(db, [*rows, *made])
        media_ids = [row.media_id for row in rows if row.media_id is not None]
        urls = {
            media.id: media.public_url
            for media in db.query(PostMedia).filter(PostMedia.id.in_(media_ids)).all()
        } if media_ids else {}
        photo_ids = [row.chat_attachment_id for row in made if row.chat_attachment_id is not None]
        now = datetime.now(timezone.utc)
        photos = {
            photo.id: photo.public_url
            for photo in db.query(ChatAttachment).filter(ChatAttachment.id.in_(photo_ids)).all()
            if photo.status == "uploaded" and (photo.expires_at is None or photo.expires_at > now)
        } if photo_ids else {}
        made_photos = [row.chat_attachment_id for row in made if row.status == "succeeded" and row.chat_attachment_id]
        placements = _placements(db, user_id, board_posts(state), made_photos)
        cards = _image_cards(state)
        replaced = _replaced(db, user_id, cards) if made_photos else set()
        replaced_copies = _replaced_copies(db, user_id, board_posts(state), cards, made, made_photos)
        versions = _versions(db, user_id, state, board_posts(state), registry.registry(state), made_photos)
        in_elements = _in_elements(db, user_id, made_photos)
    finally:
        db.close()

    def generation(row, url) -> dict:
        return {
            "id": str(row.id),
            "status": row.status,
            "error_code": row.error_code,
            "credits_charged": float(row.credits_charged or 0),
            "image_url": url,
        }

    out = {
        str(row.idempotency_key): generation(row, urls.get(row.media_id) if row.media_id is not None else None)
        for row in rows
    }
    numbers = {str(e["id"]): e.get("n") for e in registry.registry(state)}
    entries = registry.by_id(state)
    gone = registry.removed_ids(state)
    board_numbers = {session_post_id: number for number, session_post_id, _post in board_posts(state).values()}
    on_board = {str(p.get("id")) for p in state.get("posts") or [] if isinstance(p, dict)}
    logged = {
        str(card["generation"].get("id")): card.get("placed")
        for card in cards if isinstance(card.get("generation"), dict)
    }
    reasons = {
        str(card["generation"].get("id")): card.get("reason_code")
        for card in cards if isinstance(card.get("generation"), dict)
    }
    closings = {
        str(card["generation"].get("id")): card["closing"]
        for card in cards if isinstance(card.get("generation"), dict) and isinstance(card.get("closing"), dict)
    }
    # A carousel slide stays bound to the post it was drawn for: its copy there,
    # never the first board post that holds a copy of it.
    bound = {
        str(card["generation"].get("id")): str(card["carousel_post_id"])
        for card in cards if isinstance(card.get("generation"), dict) and card.get("carousel_post_id")
    }
    for row in made:
        photo_id = str(row.chat_attachment_id) if row.chat_attachment_id is not None else None
        url = photos.get(row.chat_attachment_id) if photo_id and photo_id not in gone else None
        read = {
            "generation": generation(row, url if row.status == "succeeded" else None),
            "chat_photo_id": photo_id,
            "photo_n": numbers.get(photo_id) if photo_id else None,
            # A card logged while its image was still drawing (a stopped turn) gets it here.
            "sent_prompt": row.sent_prompt or row.prompt,
        }
        if row.status == "succeeded" and photo_id:
            now_on = placements.get(photo_id) or []
            if str(row.id) in bound:
                now_on = [p for p in now_on if p["session_post_id"] == bound[str(row.id)]]
            was = logged.get(str(row.id))
            read["placements"] = now_on
            read["element"] = in_elements.get(photo_id)
            if photo_id in versions:
                read.update(versions[photo_id])
                if url is None:  # deleted or expired: nothing to put there
                    read["replaces_on"] = []
                elif str(row.id) in bound:  # a slide goes back to its own deck's post only
                    read["replaces_on"] = [p for p in read["replaces_on"] if p["session_post_id"] == bound[str(row.id)]]
            # Replaced on a post: a copy put there later (the agent, Add to post) that a
            # newer image took the place of, else the copy its own turn put there.
            later = replaced_copies.get(photo_key(row.chat_attachment_id))
            if isinstance(later, dict):
                on, media_id = later, later["media_id"]
            elif isinstance(was, dict) and str(was.get("media_id")) in replaced:
                on, media_id = was, was["media_id"]
            else:
                on = media_id = None
            read["replaced_on"] = {
                "session_post_id": str(on["session_post_id"]),
                "number": board_numbers.get(str(on["session_post_id"])),
                "media_id": str(media_id),
            } if not now_on and on is not None else None
            # Stopped while it drew, so put on no post; its post gone since: say so, as
            # a draw that ended with its post gone says (``chat_turn.POST_GONE``).
            target = (closings.get(str(row.id)) or {}).get("target_post_id")
            if (not now_on and read["replaced_on"] is None and reasons.get(str(row.id)) == STOPPED
                    and target and str(target) not in on_board):
                read["reason_code"] = POST_GONE
            # Left in the chat by its turn, put on a post later and taken off again: "No longer
            # on a post", as one its own turn placed reads, whichever path took it off.
            elif (not now_on and read["replaced_on"] is None and reasons.get(str(row.id)) in left_in_chat
                    and entries.get(photo_id, {}).get(registry.PUT_ON_POST)):
                read["reason_code"] = None
        if (closing := closings.get(str(row.id))) is not None:
            read["closing"] = closing
        out[f"{IMAGE_KEY}{row.id}"] = read
    for generation_id, now in _slides_now(state, cards, out).items():
        out[f"{IMAGE_KEY}{generation_id}"]["slide_now"] = now
    for offer, generation_id in _offer_generations(cards).items():
        made_read = out.get(f"{IMAGE_KEY}{generation_id}")
        if offer not in out and made_read is not None:
            out[offer] = made_read["generation"]
    return out


def _slides_now(state: dict, cards: list[dict], reads: dict) -> dict[str, dict]:
    """``{slide card's generation id: CarouselSlideNow fields}``: each drawn slide
    as it stands on the post it was drawn for — the newest of its draw and its redos and retries
    (``carousel.SLIDES_KEY``) on that post now, with its place among the post's media."""
    from app.agents.graph.pipeline.carousel import SLIDES_KEY
    from app.database import SessionLocal
    from app.models.post_media import PostMedia

    slots: dict[tuple, list[str]] = {}
    for generation_id, entry in ((state or {}).get(SLIDES_KEY) or {}).items():
        slots.setdefault((entry.get("carousel_id"), entry.get("slide")), []).append(str(generation_id))
    out: dict[str, dict] = {}
    for card in cards:
        own = str((card.get("generation") or {}).get("id") or "")
        if not own or not card.get("carousel_id") or card.get("slide") is None:
            continue
        bound = str(card.get("carousel_post_id") or "")
        for generation_id in reversed(slots.get((card["carousel_id"], card["slide"])) or [own]):
            read = reads.get(f"{IMAGE_KEY}{generation_id}") or {}
            on = [p for p in read.get("placements") or [] if str(p.get("session_post_id")) == bound]
            if on and on[0].get("media_id"):
                out[own] = {"media_id": str(on[0]["media_id"]), "position": None, "chat_photo_id": read.get("chat_photo_id"),
                            "photo_n": read.get("photo_n"), "image_url": (read.get("generation") or {}).get("image_url")}
                break
    if out:
        db = SessionLocal()
        try:
            positions = dict(db.query(PostMedia.id, PostMedia.position).filter(
                PostMedia.id.in_([UUID(n["media_id"]) for n in out.values()])).all())
        finally:
            db.close()
        for now in out.values():
            now["position"] = positions.get(UUID(now["media_id"]))
    return out


def _content(message: ChatMessage, offers: dict) -> Optional[str]:
    """A stopped turn's message anew from its image cards as they stand now and the
    ``closing`` the rescue put on them (``image_draw.closing_message``): "Here's your image —
    photo 6" once made, how many are still being drawn until then. Where each is now is
    its card's to say. None when no card on it carries a closing."""
    from app.agents.graph.pipeline.image_draw import closing_message
    from app.services.images.chat_turn import STOPPED

    closing, cards = None, []
    for card in message.cards or []:
        read = offers.get(f"{IMAGE_KEY}{card.generation.id}") if card.kind == "image" and card.generation else None
        if read is None or not isinstance(read.get("closing"), dict):
            continue
        closing = closing or read["closing"]
        reason = read.get("reason_code") or card.reason_code
        # Made and placed before the stop: where its turn put it; stopped: placed nowhere.
        placed = card.placed.model_dump() if card.placed and reason != STOPPED else None
        cards.append({"model": card.model, "generation": read["generation"], "photo_n": read["photo_n"] or card.photo_n,
                      "reason_code": reason, "placed": placed})
    return closing_message(closing, cards) if closing is not None else None


def _refreshed(card, offers: dict):
    if card.kind == "image_offer" and card.offer_id in offers:
        return card.model_copy(update={"generation": ImageOfferGeneration(**offers[card.offer_id])})
    read = offers.get(f"{IMAGE_KEY}{card.generation.id}") if card.kind == "image" and card.generation else None
    if read is None:
        return card
    update = {
        "generation": ImageOfferGeneration(**read["generation"]),
        "chat_photo_id": read["chat_photo_id"] or card.chat_photo_id,
        "photo_n": read["photo_n"] or card.photo_n,
        "sent_prompt": read.get("sent_prompt") or card.sent_prompt,
    }
    if "placements" in read:
        now_on = read["placements"]
        first = now_on[0] if now_on else None
        # The turn's own replace stays named while its copy is where the turn put it.
        kept = card.placed.replaced_media_id if first and card.placed and card.placed.media_id == first["media_id"] else None
        update["placed"] = ImageCardPlacement(**first, replaced_media_id=kept) if first else None
        update["replaced_on"] = ImageCardPlacement(**read["replaced_on"]) if read["replaced_on"] else None
        update["placed_on"] = [ImageCardPlacement(**p) for p in now_on]
        update["replaces_on"] = [ImageCardPlacement(**p) for p in read.get("replaces_on") or []]
        update["version_of"] = read.get("version_of")
        update["versions"] = read.get("versions") or []
        update["element"] = ImageCardElement(**read["element"]) if read.get("element") else None
    if "reason_code" in read:
        update["reason_code"] = read["reason_code"]
    if card.carousel_id:
        update["slide_now"] = CarouselSlideNow(**read["slide_now"]) if read.get("slide_now") else None
    return card.model_copy(update=update)


def apply_image_offers(messages: list[ChatMessage], offers: Optional[dict]) -> list[ChatMessage]:
    """Each image card whose click made a generation, with that ``generation``, and
    each image turn's card as its generation stands now (a stopped turn's message its
    closing line anew); copies only. Each video card too (``video_offers.apply``)."""
    from app.services.sessions import video_offers

    if not offers:
        return messages
    messages = video_offers.apply(messages, offers)
    out = []
    for message in messages:
        if message.cards and any(c.kind in ("image_offer", "image") for c in message.cards):
            update = {"cards": [_refreshed(card, offers) for card in message.cards]}
            if (content := _content(message, offers)) is not None:
                update["content"] = content
            message = message.model_copy(update=update)
        out.append(message)
    return out


__all__ = ["apply_image_offers", "read_image_offers"]
