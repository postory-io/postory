"""The chat state's photo keys, one writer each.

* ``chat_photos`` — the registry, ``{n, id, url, w, h, mime, r2_key, expires_at}``
  per photo, ``n`` sequential per chat and shared by the user and the agent
  ("photo 2"). Written by ``dispatch_turn`` (``binding.turn_photos_delta``, and a
  generated photo that finished after its turn was stopped: ``images.chat_turn.adopt``,
  also on its "Add to post", ``post_attach``)
  and, under the turn's slot, by the image turn (``graph/pipeline/image_run.py``; a
  stopped one by ``agent_run_rescue``): a generated photo's entry adds ``generated``,
  its ``prompt`` and ``generation_id``; the image turn's copy of a post image it draws
  from (``images.chat_turn.request``) adds ``source_media_id``; one an element brought
  (``element_photos``) adds ``element``, ``{slug, name}``. An entry is never removed, so a number is
  never reused.
* ``chat_photos_removed`` — ids the user deleted. Written only by the delete
  endpoint (``removal``).
* ``_pending_turn_meta`` → ``_turn_meta`` — this turn's photos and the client's
  turn id; the user event carries it (``sessions.messages.user_event_delta``).

Pure functions over a state dict: the graph, the transcript parser and the
session detail read them without a DB.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

REGISTRY_KEY = "chat_photos"
REMOVED_KEY = "chat_photos_removed"
#: Set by ``dispatch_turn``; spent onto the turn's user event.
PENDING_TURN_META_KEY = "_pending_turn_meta"
#: On the user event's own ``state_delta``: ``{"photos": [ids], "client_turn_id": str,
#: "element_photos": [{id, slug, name, by, new}], "element_missing": [{slug, name, by}]}``.
TURN_META_KEY = "_turn_meta"
#: An entry an element brought: ``{slug, name}``.
#: Stored as "brand" (its name before Elements) so the photos of older chats keep their mark.
ELEMENT_KEY = "brand"
#: On a turn's meta: the elements photos its words name; the items named with an image not attached.
ELEMENT_PHOTOS_KEY = "element_photos"
ELEMENT_MISSING_KEY = "element_missing"
#: Which words of a turn name an element (``element_photos[].by``).
BY_MESSAGE, BY_SKILL = "message", "skill"


def registry(state: Optional[dict]) -> list[dict]:
    entries = (state or {}).get(REGISTRY_KEY)
    return [e for e in entries if isinstance(e, dict) and e.get("id")] if isinstance(entries, list) else []


def same_media(entry: dict, media_id: Any, asset_id: Any) -> bool:
    """Whether a chat file was copied from this post media (``source_media_id``) and is still its file: a sync can
    put another file under the same media id (``sync/writing``), known by its library file."""
    if str(entry.get("source_media_id") or "") != str(media_id):
        return False
    return not (entry.get("source_asset_id") and asset_id) or str(entry["source_asset_id"]) == str(asset_id)


def removed_ids(state: Optional[dict]) -> set[str]:
    ids = (state or {}).get(REMOVED_KEY)
    return {str(i) for i in ids} if isinstance(ids, list) else set()


def by_id(state: Optional[dict]) -> dict[str, dict]:
    return {str(e["id"]): e for e in registry(state)}


def next_number(state: Optional[dict]) -> int:
    """The number the chat's next file takes: one past the highest ever given (a deleted one's
    too — a number is never reused). The send numbers the message's files from it in the order
    sent, before the elements photos and AI images of its turn (``binding.turn_photos_delta``);
    the session detail gives it as ``next_attachment_n`` so the composer's tiles show theirs."""
    return max((int(e.get("n") or 0) for e in registry(state)), default=0) + 1


#: A chat file's kind by its type (an audio file rides the chat too, a video's sound).
PHOTO, VIDEO, AUDIO = "photo", "video", "audio"


def kind(entry: Optional[dict]) -> str:
    """:data:`PHOTO`, :data:`VIDEO` or :data:`AUDIO`, read from the entry's ``mime``."""
    mime = str((entry or {}).get("mime") or "")
    return VIDEO if mime.startswith("video/") else AUDIO if mime.startswith("audio/") else PHOTO


def is_photo(entry: Optional[dict]) -> bool:
    """A picture: what a post's photo, an image's base or the vision reader can take (never a video or audio)."""
    return kind(entry) == PHOTO


#: The reference kinds that name a chat file by its id (``videos.references``, a card's inputs).
CHAT_KINDS = frozenset({"chat_photo", "chat_video", "chat_audio"})


def numbered(state: Optional[dict], refs: Any) -> list:
    """``refs`` (``[{kind, id, …}]``) with each chat file's number ``n`` from the registry (a card shows "Video 6",
    "Audio 7"); one the registry lacks, or of another kind, as it is."""
    numbers = {str(e["id"]): e.get("n") for e in registry(state)}
    out = []
    for ref in refs if isinstance(refs, list) else []:
        if isinstance(ref, dict) and ref.get("kind") in CHAT_KINDS and isinstance(numbers.get(str(ref.get("id"))), int):
            ref = {**ref, "n": numbers[str(ref.get("id"))]}
        out.append(ref)
    return out


def files_noun(state: Optional[dict], numbers: list[int], *, capital: bool = False) -> str:
    """``photo`` / ``photos`` / ``video`` / ``audio file`` / ``files`` — the noun for these chat numbers, by
    their kinds (one kind: its word; mixed: ``files``)."""
    kinds = {kind(e) for e in registry(state) if e.get("n") in set(numbers)} or {PHOTO}
    many = len(numbers) != 1
    if len(kinds) > 1:
        word = "files" if many else "file"
    else:
        word = {PHOTO: "photo", VIDEO: "video", AUDIO: "audio file"}[kinds.pop()] + ("s" if many else "")
    return word.capitalize() if capital else word


#: An entry's mark that a copy of the photo went on a post after its turn (any attach): its
#: image card, left in the chat by its turn, reads "No longer on a post" once off again.
PUT_ON_POST = "put_on_post"


def marked_put_on_post(state: Optional[dict], ids: Iterable[str]) -> Optional[list[dict]]:
    """The registry with ``ids`` marked :data:`PUT_ON_POST`; None when none needed it."""
    wanted = {str(i) for i in ids}
    entries = registry(state)
    if not any(str(e["id"]) in wanted and not e.get(PUT_ON_POST) for e in entries):
        return None
    return [{**e, PUT_ON_POST: True} if str(e["id"]) in wanted else e for e in entries]


def turn_meta(delta: Any) -> dict:
    """A user event's ``_turn_meta``, or the turn's in the chat state (``{}`` when none).

    The graph's state is ADK's ``State``, a mapping but no ``dict``: read through ``get``.
    """
    meta = delta.get(TURN_META_KEY) if delta is not None and hasattr(delta, "get") else None
    return meta if isinstance(meta, dict) else {}


def meta_photo_ids(meta: dict) -> list[str]:
    photos = meta.get("photos") if isinstance(meta, dict) else None
    return [str(p) for p in photos] if isinstance(photos, list) else []


def meta_element_photos(meta: dict) -> list[dict]:
    raw = meta.get(ELEMENT_PHOTOS_KEY) if isinstance(meta, dict) else None
    return [p for p in raw if isinstance(p, dict) and p.get("id")] if isinstance(raw, list) else []


def meta_shown_ids(meta: dict) -> list[str]:
    """The photos a user message shows: those it sent, then the elements ones its words name or
    that came into the chat with it."""
    elements = [str(p["id"]) for p in meta_element_photos(meta) if p.get("by") == BY_MESSAGE or p.get("new")]
    return list(dict.fromkeys([*meta_photo_ids(meta), *elements]))


@dataclass(frozen=True)
class TurnPhotos:
    """A turn's photos. ``sent``: the ids the user attached to the message — "this photo", and what
    code takes when a plan names none. ``elements``: the element photos its words name (a sent one
    too) — on hand, so code never takes one no plan named by its number."""

    sent: tuple[str, ...] = ()
    elements: tuple[dict, ...] = ()


def turn_photos(state: Optional[dict]) -> TurnPhotos:
    """This turn's photos: the one place that tells the sent from the elements ones."""
    meta = turn_meta(state)
    return TurnPhotos(tuple(meta_photo_ids(meta)), tuple(meta_element_photos(meta)))


def photo_numbers(state: Optional[dict], ids: Iterable[str]) -> list[int]:
    """The chat numbers of ``ids``, in their order; an id the registry lacks is skipped."""
    known = by_id(state)
    return [int(known[i]["n"]) for i in ids if i in known and isinstance(known[i].get("n"), int)]


def numbers_label(numbers: list[int]) -> str:
    """``[3, 4]`` → ``"3–4"``; ``[1, 3, 4, 5]`` → ``"1, 3–5"``; ``[2]`` → ``"2"``."""
    spans: list[str] = []
    ordered = sorted(set(numbers))
    i = 0
    while i < len(ordered):
        j = i
        while j + 1 < len(ordered) and ordered[j + 1] == ordered[j] + 1:
            j += 1
        spans.append(str(ordered[i]) if i == j else f"{ordered[i]}–{ordered[j]}")
        i = j + 1
    return ", ".join(spans)


def sent_photos_marker(state: Optional[dict], ids: list[str]) -> str:
    """The transcript's stand-in for a turn's files: ``[sent photos 3–4]``, ``[sent video 5]``, ``[sent files 3–5]``."""
    numbers = photo_numbers(state, ids)
    if not numbers:
        return ""
    return f"[sent {files_noun(state, numbers)} {numbers_label(numbers)}]"


def this_turn_photos_line(state: Optional[dict], message: str) -> str:
    """The router command's fact about this turn's files (photos, videos, audio), or ``""`` (no reading)."""
    numbers = photo_numbers(state, turn_photos(state).sent)
    if not numbers:
        return ""
    noun = files_noun(state, numbers)
    words = "" if (message or "").strip() else " (no words)"
    return f"THIS TURN: {noun} {', '.join(str(n) for n in numbers)}{words}\n"


def expired(entry: dict, now: Optional[datetime] = None) -> bool:
    """The photo's file is past its 30 days (the cleanup removes it): no url, nothing to read."""
    now = now or datetime.now(timezone.utc)
    raw = entry.get("expires_at")
    if not isinstance(raw, str):
        return False
    try:
        when = datetime.fromisoformat(raw)
    except ValueError:
        return False
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when <= now


def resolve(state: Optional[dict], ids: list[str], now: Optional[datetime] = None) -> list[dict]:
    """A bubble's files as the API shows them: ``{id, n, url, width, height, expired}``, a video's and an audio's
    ``media_type`` with its ``seconds`` and an audio's file ``name`` when known.

    A deleted photo leaves the bubble; an expired one stays as a plate with no url.
    """
    now = now or datetime.now(timezone.utc)
    known, gone = by_id(state), removed_ids(state)
    out: list[dict] = []
    for photo_id in ids:
        entry = known.get(photo_id)
        if entry is None or photo_id in gone:
            continue
        is_expired = expired(entry, now)
        what = kind(entry)
        out.append({
            "id": photo_id, "n": entry.get("n"), "url": None if is_expired else entry.get("url"),
            "width": entry.get("w"), "height": entry.get("h"), "expired": is_expired,
            **({"media_type": what} if what != PHOTO else {}),
            **({"seconds": entry["seconds"]} if what != PHOTO and isinstance(entry.get("seconds"), (int, float)) else {}),
            **({"name": entry["name"]} if what == AUDIO and isinstance(entry.get("name"), str) else {}),
            **({"element": entry[ELEMENT_KEY]} if isinstance(entry.get(ELEMENT_KEY), dict) else {}),
        })
    return out


async def refresh_stored_photos(state, engine, owner, session_id):
    """Project live gallery references onto historical chat entries for this read."""
    from uuid import UUID
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from app.models.chat_attachment import ChatAttachment

    entries = registry(state)
    if not entries or engine is None:
        return
    ids = []
    for entry in entries:
        try:
            ids.append(UUID(str(entry["id"])))
        except ValueError:
            continue
    if not ids:
        return
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        result = await db.scalars(select(ChatAttachment).where(
            ChatAttachment.id.in_(ids), ChatAttachment.user_id == owner, ChatAttachment.session_id == session_id,
        ))
        rows = {str(row.id): row for row in result}
    projected = []
    for entry in entries:
        row = rows.get(str(entry["id"]))
        if row and row.status == "uploaded":
            expires = row.expires_at.isoformat() if not row.source_asset_id and row.expires_at else None
            projected.append({**entry, "expires_at": expires, "url": row.public_url, "r2_key": row.r2_key})
        else:
            projected.append({**entry, "expires_at": "1970-01-01T00:00:00+00:00", "url": None, "r2_key": None})
    state[REGISTRY_KEY] = projected
