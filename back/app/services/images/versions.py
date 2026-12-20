"""Which chat photos are versions of one image.

A picture redrawn or changed is a new VERSION of the photo it comes from: its ``image`` card and its registry
entry carry ``version_of`` (that chat photo's id; the key is on every card, None for a new picture).
A card from before has no such key: the copy its turn took the place of (``placed.replaced_photo_key``) is the
photo it redrew. One file kept twice is one image: two chat photos of one library file (``source_asset_id``, a
drawn photo's own library copy too) or of one post media (``source_media_id``). A family is the union over those
links (:func:`families`); a photo made FROM another as a base or an example is no version of it.

Read by the image turn's placement (``graph/pipeline/image_place``, ``chat_turn``), the session GET
(``sessions/image_offers``), Replace on posts (``chat_attachments/post_replace``) and the agent's photo notes.
Ids, keys and numbers only, never a word.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Optional
from uuid import UUID

from app.services.chat_attachments import registry


def _cards(cards_log: Any) -> list[dict]:
    return [
        card for entry in cards_log or [] if isinstance(entry, dict)
        for card in entry.get("cards") or [] if isinstance(card, dict) and card.get("kind") == "image"
    ]


def placements(card: Mapping[str, Any]) -> list[dict]:
    """Every place a logged card's turn put its image (``placed_on``; an older card's one ``placed``)."""
    several = [p for p in card.get("placed_on") or [] if isinstance(p, dict)]
    one = card.get("placed")
    return several or ([one] if isinstance(one, dict) else [])


def _log(state: Any) -> list[dict]:
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY

    return _cards(state.get(ACTION_CARDS_LOG_KEY)) if state is not None else []


def logged_version(cards_log: Any, generation_id: Any) -> Optional[str]:
    """The ``version_of`` of the logged card of ``generation_id`` (a photo numbered after its turn)."""
    for card in _cards(cards_log):
        if str((card.get("generation") or {}).get("id")) == str(generation_id) and card.get("version_of"):
            return str(card["version_of"])
    return None


def parents(state: Any, entries: Optional[Iterable[dict]] = None) -> dict[str, str]:
    """``{photo id: the photo id it is a version of}`` (the module's links, the files' own left out)."""
    entries = list(entries if entries is not None else registry.registry(state))
    by_key = {str(e["id"]).replace("-", "")[:12]: str(e["id"]) for e in entries}
    by_generation = {str(e["generation_id"]): str(e["id"]) for e in entries if e.get("generation_id")}
    out = {str(e["id"]): str(e["version_of"]) for e in entries if e.get("version_of")}
    for card in _log(state):
        photo = card.get("chat_photo_id") or by_generation.get(str((card.get("generation") or {}).get("id")))
        if not photo or str(photo) in out:
            continue
        if "version_of" in card:
            parent = card["version_of"]
        else:
            placed = card.get("placed") if isinstance(card.get("placed"), dict) else {}
            parent = by_key.get(str(placed.get("replaced_photo_key")))
        if parent and str(parent) != str(photo):
            out[str(photo)] = str(parent)
    return out


def photo_assets(db, user_id: Any, entries: Iterable[dict]) -> dict[str, str]:
    """``{photo id: the library file it is}`` (a drawn photo's library copy, a photo picked from it)."""
    from app.models.chat_attachment import ChatAttachment

    ids = []
    for entry in entries:
        try:
            ids.append(UUID(str(entry["id"])))
        except ValueError:
            continue
    if not ids:
        return {}
    rows = db.query(ChatAttachment.id, ChatAttachment.source_asset_id).filter(
        ChatAttachment.id.in_(ids), ChatAttachment.user_id == user_id, ChatAttachment.source_asset_id.isnot(None),
    ).all()
    return {str(photo): str(asset) for photo, asset in rows}


def families(state: Any, *, entries: Optional[Iterable[dict]] = None, assets: Optional[Mapping[str, str]] = None,
             same: Iterable[Iterable[str]] = ()) -> dict[str, frozenset[str]]:
    """``{photo id: every photo id that is a version of the same image, its own among them}``. ``entries``: the
    registry (with late photos, when the caller has them); ``assets``: :func:`photo_assets`; ``same``: photos
    known to be one image (a post media's ``chat_ids``, the ``post_media`` stash)."""
    entries = list(entries if entries is not None else registry.registry(state))
    root: dict[str, str] = {}

    def find(i: str) -> str:
        root.setdefault(i, i)
        while root[i] != i:
            root[i] = root[root[i]]
            i = root[i]
        return i

    def join(a: str, b: str) -> None:
        root[find(a)] = find(b)

    for entry in entries:
        photo = str(entry["id"])
        find(photo)
        # The file a photo is, as a node of its own: two photos of one file are one image.
        if asset := (assets or {}).get(photo) or entry.get("source_asset_id"):
            join(photo, f"asset:{asset}")
        if entry.get("source_media_id"):
            join(photo, f"media:{entry['source_media_id']}")
    for photo, parent in parents(state, entries).items():
        join(photo, parent)
    for group in same:
        ids = [str(i) for i in group if i]
        for other in ids[1:]:
            join(ids[0], other)
    groups: dict[str, set[str]] = {}
    for node in list(root):
        if ":" not in node:
            groups.setdefault(find(node), set()).add(node)
    return {photo: frozenset(group) for group in groups.values() for photo in group}


def family(known: Mapping[str, frozenset[str]], photo_id: Any) -> frozenset[str]:
    return known.get(str(photo_id)) or frozenset({str(photo_id)})


def copies(db, user_id: Any, post_ids: list[UUID], entries: Iterable[dict],
           assets: Mapping[str, str]) -> dict[UUID, list[dict]]:
    """``{DB post id: [{id, part, position, chat_ids, file_name}]}``: the posts' images with the chat photos each
    is — the one its file name names (``attach.file_photo_key``), one copied from it (``source_media_id``), one of
    its library file — in the ``post_media`` stash's shape, part by part as they are sent."""
    from app.models.post_media import PostMedia
    from app.models.post_segment import PostSegment
    from app.services.chat_attachments.attach import file_photo_key

    if not post_ids:
        return {}
    by_key, by_media, by_asset = {}, {}, {}
    for entry in entries:
        photo = str(entry["id"])
        by_key[photo.replace("-", "")[:12]] = photo
        if entry.get("source_media_id"):
            by_media.setdefault(str(entry["source_media_id"]), []).append(entry)
        if asset := (assets.get(photo) or entry.get("source_asset_id")):
            by_asset.setdefault(str(asset), []).append(photo)
    rows = db.query(PostMedia.id, PostMedia.post_id, PostMedia.segment_id, PostMedia.position, PostMedia.file_name,
                    PostMedia.asset_id).filter(
        PostMedia.user_id == user_id, PostMedia.post_id.in_(post_ids), PostMedia.status.in_(("pending", "uploaded")),
        PostMedia.unplaced.is_(False), PostMedia.media_type == "image",
    ).all()
    segments = {row.segment_id for row in rows if row.segment_id is not None}
    positions = dict(
        db.query(PostSegment.id, PostSegment.position).filter(PostSegment.id.in_(list(segments))).all()
    ) if segments else {}
    out: dict[UUID, list[dict]] = {}
    for row in rows:
        if row.segment_id is not None and row.segment_id not in positions:
            continue
        own = by_key.get(file_photo_key(row.file_name) or "")
        photos = [*([own] if own else []), *(str(e["id"]) for e in by_media.get(str(row.id), []) if registry.same_media(e, row.id, row.asset_id)),
                  *(by_asset.get(str(row.asset_id), []) if row.asset_id else [])]
        out.setdefault(row.post_id, []).append({
            "id": str(row.id), "part": 1 + (positions[row.segment_id] if row.segment_id is not None else 0),
            "position": row.position, "chat_ids": list(dict.fromkeys(photos)), "file_name": row.file_name,
        })
    for items in out.values():
        items.sort(key=lambda m: (m["part"], m["position"]))
    return out


def photos_of(item: Mapping[str, Any]) -> list[str]:
    """The chat photos a post's media is (:func:`copies`, the ``post_media`` stash), its own first."""
    return list(dict.fromkeys(str(i) for i in [item.get("chat_id"), *(item.get("chat_ids") or [])] if i))


def stands(items: Iterable[dict], photo_id: Any) -> bool:
    """Whether a post holding ``items`` holds that photo."""
    return any(str(photo_id) in photos_of(m) for m in items or [])


def to_replace(items: Iterable[dict], of: frozenset[str], numbers: Mapping[str, int], *,
               photo_id: Any = None, part: Optional[int] = None) -> list[dict]:
    """Which of a post's images a version of the family ``of`` takes the place of: the newest other version on each
    part (``part``: on that one only); none where ``photo_id``, the version going on, stands already."""
    items = [m for m in items or [] if m.get("type", "image") in ("image", "gif")]
    if photo_id is not None and stands(items, photo_id):
        return []
    newest: dict[int, tuple[int, dict]] = {}
    for item in items:
        found = [numbers.get(i, 0) for i in photos_of(item) if i in of]
        at = int(item.get("part") or 1)
        if not found or (part is not None and at != part):
            continue
        if at not in newest or max(found) > newest[at][0]:
            newest[at] = (max(found), item)
    return [item for _at, (_n, item) in sorted(newest.items())]


def numbers(entries: Iterable[dict]) -> dict[str, int]:
    return {str(e["id"]): int(e["n"]) for e in entries if isinstance(e.get("n"), int)}


__all__ = ["copies", "families", "family", "logged_version", "numbers", "parents", "photo_assets", "photos_of", "placements",
           "stands", "to_replace"]
