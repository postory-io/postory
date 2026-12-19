"""Where a drawn image goes when it is a new version of one the chat has.

A redraw or change of an image — its card's Regenerate or Edit, "make it darker", a chat v2 action's ``redo_of`` —
is a VERSION of that photo (:func:`version_of`, ids only). With no place named it stays in the chat, every post
keeping what it has; its card puts it in place of the other version (``chat_attachments/post_replace``). A place
named puts it there at once, on EVERY post named, one draw: in place of the version that stands there
(``images.versions.to_replace``), else beside its media. A place is named by the words (chat v2's ``targets``, the
planner's ``place_named``), the composer's Where set to a post, a carousel slide's own deck, a post card's Edit with
AI (that post, in that media's place). The selected post is none: the agent selects the newest one itself after each
create. Kept in the chat by the words or by Where, it goes on none. A brand-new image keeps the rules of
``image_planner._one``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from app.agents.graph.pipeline import photo_notes, post_media
from app.services.chat_attachments import registry
from app.services.images import versions

#: The running chat v2 image action's place, set around ``image_offers_node`` by its adapter
#: (``{posts, redo_of, add, part}``: board ids, a chat photo id or None, bool, 0 for none named).
IMAGE_PLACE_KEY = "_v2_image_place"


def asked(state: Any) -> Optional[dict]:
    """The v2 action's place (:data:`IMAGE_PLACE_KEY`); None on the older graph."""
    place = state.get(IMAGE_PLACE_KEY) if state is not None else None
    return place if isinstance(place, dict) else None


@dataclass
class Version:
    """The image a picture is a new version of: the chat photo, else the post media no chat photo is."""

    photo: Optional[str] = None
    media: Optional[str] = None
    #: The post card's Edit with AI: ``{post_id, media_id}`` its version goes back to.
    held: Optional[dict] = None


@dataclass
class Places:
    """Where it goes: ``(board post, the media it takes the place of, its part)`` each; [] the chat."""

    items: list[tuple[dict, Optional[str], int]] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)


def _item(state: Any, media_id: Any) -> Optional[dict]:
    return next((m for items in post_media.stashed(state).values() for m in items if str(m.get("id")) == str(media_id)), None)


def _of_media(state: Any, media_id: Any, held: Optional[dict] = None) -> Version:
    item = _item(state, media_id) or {}
    ids = versions.photos_of(item)
    return Version(photo=ids[0] if ids else None, media=str(media_id), held=held)


def version_of(state: Any, image: Any, chosen: dict, chat_refs: list[dict], post_refs: list[dict],
               single: bool) -> Optional[Version]:
    """What the planned picture is a version of, or None for a new one (``image`` as planned, its replace read before
    any place rule strips it; ``chosen``: ``image_offer_card.chosen_defaults``; ``single``: the turn plans one image)."""
    from app.agents.graph.pipeline.image_offer_card import edit_photo, target_post

    v2 = asked(state)
    if v2["add"] if v2 is not None else image.add:
        return None
    held = chosen.get("replace") if single else None
    if v2 is None and image.fresh and image.replace is not None and held is None:
        return None  # the older graph's brand-new picture in a replaced image's place: ``image_planner._one``
    known = {str(e["id"]) for e in registry.registry(state)}
    if v2 is not None and v2.get("redo_of") and str(v2["redo_of"]) in known:
        return Version(photo=str(v2["redo_of"]), held=held)
    if image.replace is not None:
        on, _missing = target_post(state, "post", image.replace.post_position)
        item = post_media.media_of(state, on["id"], image.replace.media_index) if on else None
        if item is not None:
            return _of_media(state, item["id"])
    if held is not None:
        return _of_media(state, held["media_id"], held)
    if single and str(chosen.get("version_of")) in known:
        return Version(photo=str(chosen["version_of"]))
    edited = edit_photo(state)
    if edited is not None and (image.fresh or any(str(r["id"]) == str(edited["id"]) for r in chat_refs)):
        return Version(photo=str(edited["id"]))
    if v2 is not None:
        return None  # the agent says a redraw in ``redo_of``: a base photo alone is a new picture
    if post_refs and not chat_refs:
        return _of_media(state, post_refs[0]["id"])
    if chat_refs and (image.needs_base or _on_board(state, chat_refs[0]["id"])):
        return Version(photo=str(chat_refs[0]["id"]))
    return None


def _family(state: Any, photo_id: Optional[str]) -> frozenset[str]:
    if not photo_id:
        return frozenset()
    same = [versions.photos_of(m) for items in post_media.stashed(state).values() for m in items]
    return versions.family(versions.families(state, same=same), photo_id)


def swaps(state: Any, post_id: Any, version: Version, part: int = 0) -> list[dict]:
    """The stashed media of the post a version takes the place of, part by part."""
    items = post_media.stashed(state).get(str(post_id)) or []
    of = _family(state, version.photo)
    found = versions.to_replace(items, of, versions.numbers(registry.registry(state)), part=part or None) if of else []
    if not found and version.media:
        found = [m for m in items if str(m.get("id")) == version.media and (not part or int(m.get("part") or 1) == part)]
    return found


def _on_board(state: Any, photo_id: Any) -> bool:
    version = Version(photo=str(photo_id))
    return any(swaps(state, p.get("id"), version) for p in state.get("posts") or [] if isinstance(p, dict))


def _deck_post(state: Any, version: Version) -> Optional[str]:
    """The post of the carousel whose slide the version redraws (its card's ``carousel_post_id``)."""
    from app.agents.graph.pipeline.carousel import SLIDES_KEY
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY

    of = _family(state, version.photo)
    generations = {str(e.get("generation_id")) for e in registry.registry(state) if str(e["id"]) in of}
    decks = {e.get("carousel_id") for g, e in (state.get(SLIDES_KEY) or {}).items() if str(g) in generations}
    for entry in reversed(state.get(ACTION_CARDS_LOG_KEY) or []):
        for card in entry.get("cards") or [] if isinstance(entry, dict) else []:
            if isinstance(card, dict) and card.get("carousel_post_id") and card.get("carousel_id") in decks:
                return str(card["carousel_post_id"])
    return None


def _named(state: Any, image: Any, target: Optional[dict]) -> tuple[Optional[list[dict]], Optional[str]]:
    """``(the posts a place names, or [] for the chat, or None when none is named; a refusal line)``."""
    from app.agents.graph.pipeline.image_offer_card import board, target_post

    posts = {str(p["id"]): p for p in board(state)}
    v2 = asked(state)
    if image.place_named and image.target == "chat":
        return [], None
    if v2 is not None and v2.get("posts"):
        return [posts[i] for i in v2["posts"] if i in posts], None
    if v2 is None and image.place_named:
        position = image.target_post if image.target == "post" else None
        if position is None and image.replace is not None:
            position = image.replace.post_position
        if position is not None:
            post, missing = target_post(state, "post", position)
            return ([post] if post is not None else None), missing
        chosen = posts.get(str(state.get("selected_post_id") or ""))
        if image.target == "selected" and chosen is not None:
            return [chosen], None
    if isinstance(target, dict) and target.get("kind") == "chat":
        return [], None
    if isinstance(target, dict) and target.get("kind") == "post" and str(target.get("post_id")) in posts:
        return [posts[str(target["post_id"])]], None
    return None, None


def places(state: Any, image: Any, version: Version, target: Optional[dict], on_post: bool = False) -> Places:
    """Where a version goes (the module's rules); ``target``: the composer's Where; ``on_post``: the turn then saves or
    schedules the post (``image_first``), so never the chat."""
    from app.agents.graph.pipeline.image_offer_card import board, default_post

    v2 = asked(state)
    part = int((v2 or {}).get("part") or 0)
    by_id = {str(p["id"]): p for p in board(state)}
    words = bool((v2 or {}).get("posts")) or image.place_named
    if version.held is not None and not words and version.held["post_id"] in by_id:
        # A post card's Edit with AI goes back to that post, in that image's place, whatever Where says.
        item = _item(state, version.held["media_id"]) or {}
        return Places([(by_id[version.held["post_id"]], version.held["media_id"], int(item.get("part") or 1))])
    named, missing = _named(state, image, target)
    if missing:
        return Places(lines=[missing])
    if named is None:
        deck = by_id.get(_deck_post(state, version) or "")
        own = deck if deck is not None and swaps(state, deck["id"], version, part) else None
        post = own or (default_post(state) if on_post else None)
        named = [post] if post is not None else []
    out = Places()
    for post in named:
        explicit = _explicit(state, image, post, named)
        found = [explicit] if explicit is not None else swaps(state, post["id"], version, part)
        if found:
            out.items += [(post, str(m["id"]), int(m.get("part") or 1)) for m in found]
        else:
            out.items.append((post, None, part or 1))
    return out


def _explicit(state: Any, image: Any, post: dict, named: list[dict]) -> Optional[dict]:
    """The image on the one named post the plan's ``replace`` names."""
    from app.agents.graph.pipeline.image_offer_card import target_post

    if image.replace is None or len(named) != 1:
        return None
    on, _missing = target_post(state, "post", image.replace.post_position)
    if on is None or str(on["id"]) != str(post["id"]):
        return None
    return post_media.media_of(state, on["id"], image.replace.media_index)


__all__ = ["IMAGE_PLACE_KEY", "Places", "Version", "asked", "places", "swaps", "version_of"]
