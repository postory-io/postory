"""The user's Elements in every chat turn (a character saved by the card's button was
"@anna" in the agent's script — it reads Elements only by ``get_my_settings``, and did not).

:func:`read_elements_index` reads, off the loop, each saved item's @slug, name, category and the head of its text,
and which photos of this chat are its files (a chat photo's library file, ``ChatAttachment.source_asset_id``, is one
of its ``asset_ids``); :data:`ELEMENTS_KEY` keeps it for the turn. :func:`elements_block` gives it to the chat agent:
who and what they already saved, so a script, a prompt or a reply names their own @slug and never makes one up.
An AI app's turn reads none (its own ``list_elements``). Our own facts only; names and texts are fenced as data.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Optional

from app.agents.shared.fence import fence

logger = logging.getLogger(__name__)

ELEMENTS_KEY = "_v2_elements"
#: At most this many items listed (the most recently used first); the rest by ``get_my_settings``.
LIST_MAX = 50
#: An item's text in the list (a voice's id, a character's look); the whole by ``get_my_settings`` item.
TEXT_CHARS = 100


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split()).replace('"', "'")


def load(user_id: Any, entries: list[dict]) -> list[dict]:
    """``[{slug, name, category, text, photos, images, voice, places, props, not_for_seedance}]`` of the user's items,
    most recently used first (``images``: how many files it has); ``not_for_seedance``: a character with a picture that is not Seedream's from words alone;
    ``photos``: the numbers of this chat's photos that are its files; a character's own ``voice`` slug and its
    ``places`` and ``props`` slugs (``elements.Links``)."""
    from app.database import SessionLocal
    from app.models.element import Element
    from app.models.image_generation import ImageGeneration
    from app.services.elements import Links
    from app.services.images.versions import photo_assets
    from app.services.videos.model_facts import seedance_takes

    db = SessionLocal()
    try:
        user = uuid.UUID(str(user_id))
        rows = (db.query(Element).filter(Element.user_id == user)
                .order_by(Element.last_used_at.desc().nullslast(), Element.created_at.desc()).all())
        assets = photo_assets(db, user, entries) if rows and entries else {}
        links = Links(rows)
        voices = {row.id: getattr(links.voice(row), "slug", "") for row in rows}
        places = {row.id: [p.slug for p in links.locations(row)] for row in rows}
        props = {row.id: [p.slug for p in links.props(row)] for row in rows}
        pictures = {str(a) for row in rows if row.category == "character" for a in row.asset_ids or []}
        drawn = {str(asset) for asset, model, refs in db.query(
            ImageGeneration.asset_id, ImageGeneration.model, ImageGeneration.references).filter(
                ImageGeneration.user_id == user, ImageGeneration.asset_id.in_([uuid.UUID(a) for a in pictures]))
                 if seedance_takes(model, refs)} if pictures else set()
    finally:
        db.close()
    numbers: dict[str, list[int]] = {}
    for entry in entries:
        asset = assets.get(str(entry.get("id")))
        if asset and isinstance(entry.get("n"), int):
            numbers.setdefault(asset, []).append(entry["n"])
    out = []
    for row in rows:
        photos = sorted({n for a in row.asset_ids or [] for n in numbers.get(str(a), [])})
        out.append({"slug": row.slug, "name": _clean(row.name), "category": row.category,
                    "text": _clean(row.text)[:TEXT_CHARS], "photos": photos,
                    "images": len(row.asset_ids or []), "voice": voices.get(row.id) or "", "places": places.get(row.id) or [],
                    "props": props.get(row.id) or [],
                    "not_for_seedance": row.category == "character"
                    and any(str(a) not in drawn for a in row.asset_ids or [])})
    return out


async def read_elements_index(state: Any) -> Optional[list]:
    """The turn's :data:`ELEMENTS_KEY`: [] with none saved; None in an AI app's turn or when the read failed."""
    import asyncio

    from app.agents.graph.pipeline.carousel import mcp_run
    from app.services.chat_attachments import registry

    user_id = state.get("_user_id")
    if not user_id or mcp_run(state):
        return None
    removed = registry.removed_ids(state)
    entries = [dict(e) for e in registry.registry(state) if str(e.get("id")) not in removed]
    try:
        return await asyncio.to_thread(load, user_id, entries)
    except Exception:  # noqa: BLE001 — the turn goes on; get_my_settings still reads them
        logger.warning("[GRAPH:v2] elements not read", exc_info=True)
        return None


def _line(item: dict) -> str:
    text = f": {item['text']}" if item.get("text") else ""
    photos = item.get("photos") or []
    here = f" (photo {', '.join(map(str, photos))} of this chat)" if photos else ""
    links = "".join((f" [own voice @{item['voice']}]" if item.get("voice") else "",
                     f" [places: {', '.join('@' + p for p in item['places'])}]" if item.get("places") else "",
                     f" [props: {', '.join('@' + p for p in item['props'])}]" if item.get("props") else "",
                     " [not for Seedance]" if item.get("not_for_seedance") else ""))
    return f"@{item['slug']} = {item['category']} \"{item['name']}\"{here}{links}{text}"


def elements_block(state: Any) -> str:
    """The chat agent's per-turn block, or '' when the list was not read (an AI app, a failed read)."""
    items = state.get(ELEMENTS_KEY) if state is not None else None
    if not isinstance(items, list):
        return ""
    if not items:
        return ("## Their Elements\nThey have no saved Elements yet: a person, place, prop or voice to keep the same "
                "is saved first (manage save_element), under the name they give.\n\n")
    shown = [i for i in items if isinstance(i, dict) and i.get("slug")][:LIST_MAX]
    more = len(items) - len(shown)
    rest = f"\n{more} more: get_my_settings part elements." if more > 0 else ""
    from app.services.videos.models import model_for

    return (
        "## Their Elements\n"
        "What they saved to reuse (characters, places, props, brand, voices, other), as of this message. Someone or "
        "something they mean (\"this girl\", \"our room\", \"the avatar we made\", \"my voice\") is the item here — "
        "by its photo of this chat, its category or its text — named by its @slug in every prompt, script and reply "
        "(an @slug in an image or video prompt brings its files: the saved picture itself is drawn from, so never "
        "describe its look instead); never a name you make up, nor an offer to save "
        "what is already here. Messages are often dictated: a name may come misheard, misspelled, translated, inflected "
        "or split in two (\"an a's voice\", \"голос Ані\" for @anna-voice) — take the item that sounds or means "
        "closest, no question; ask only when two fit as well. Nothing here fits and more are saved: read them all "
        "(get_my_settings part elements) before saying there is none. Its whole text and images: get_my_settings part "
        "elements with its slug.\n"
        "A character's [own voice] is the voice it speaks in, in every video: never ask which voice, never put in "
        "another unless they name one; the video brings it by itself and the script names it where the character "
        "speaks. Its [places] only say where it belongs: none is used by default. A video of their character whose "
        "place they neither named nor described: say the place is not set and ask which to use — the character's places first, by "
        "@slug, then their other locations — or offer to make a new one. Its [props] are its own clothes "
        "and things: one goes in only when their words mean it (\"in her red coat\"), by its @slug; none by default, "
        "and never ask which. Clothes or a thing made for a character are linked to it as they are saved "
        "(element_characters). Linking (\"this is Anna's voice\", \"this coat is Anna's\"): manage save_element with "
        "element_voice, element_places, element_props or element_characters.\n"
        "A character [not for Seedance] comes from a photo or another image model: if it is a realistic person, Seedance "
        f"refuses it, so their video goes on {model_for('avatar').label}, said in a line; a cartoon, mascot or animal "
        "goes on any model. They picked or named Seedance for such a person: make no video yet, say plainly that "
        "Seedance takes a realistic person only as a character created from words, not from a photo, and offer both "
        f"ways: a new character from words for Seedance, or this one on {model_for('avatar').label}, which takes any.\n"
        f"{fence('user-elements', chr(10).join(_line(i) for i in shown))}{rest}\n\n"
    )
