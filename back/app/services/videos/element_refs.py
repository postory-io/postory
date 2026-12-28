"""What an AI video takes from the user's Elements (decision 6 → Video).

An element the words name by ``@slug`` — or a skill the clip applies names in its instructions — brings its files:
its photos become reference photos on a model with ``takes_reference_photos`` (Seedance), its videos reference
clips on a model with ``takes_reference_video``. :func:`resolve` computes that set ONCE, where a clip is quoted or
its card made (the chat card, the MCP / API quote, the Generate video window's quote), after the skills are known;
the set is stored there and the start sends exactly it (``element_references=False``): nothing joins after the
user agreed.

* Order: the user's own files first (``explicit``), then the elements' by their ``@`` order in the words, then
  those the skills name, each element's files in their order; each file once (a picked photo that is an element's
  file is that file).
* A voice brings its audio sample as reference audio, after the user's own, on a model
  with ``takes_reference_audio`` (Seedance) — within its count and seconds, never beside a frame, and on one that
  takes audio only beside a photo or video (Seedance 2.0 Fast) only with one (the
  reference audio contract). Its text goes in as every element's does; a model that takes no audio gets only that.
* Limits: the model's (``max_reference_photos``; ``validate_references`` for clips) — what does not fit is left out.
  Beside a start or end frame no element file goes (Seedance drops references there). On a model that
  takes none, only the elements' text goes. Every file left out is in ``left_out``, said by :func:`notes`.
* ``mapping`` — who is who: ``[{slug, name, category, photos: [n…], videos: [n…], audios: [n…]}]``, each ``n`` a
  1-based place in the photos / clips / audio sent. The video prompt names each by it (``prompt_writer``); :func:`label` rebuilds it for
  a set given as it is (the worker, a stored quote).
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional, Sequence

from sqlalchemy.orm import Session

from app.models.element import VOICE, Element

logger = logging.getLogger(__name__)

PHOTO = "photo"
VIDEO = "video"
AUDIO = "audio"
#: Why an element's file is left out; ``unread``: a sample whose length the worker has not read yet (just uploaded).
#: (``alone`` — a voice with no photo beside it — only on old cards: no model left needs that)
FRAME, MODEL, LIMIT, UNREAD = "frame", "model", "limit", "unread"

#: What each category's files are to the video model (the writer's map, :func:`describe`); ``other``: none (its files go as they are).
VIDEO_ROLES = {
    "character": "the character: the same person, mascot or animal in every frame",
    "prop": "the prop: keep its exact shape, label and markings",
    "location": "the location: the place or background the scene happens in",
    "brand": "the brand: logo and colors to follow, not an object to place",
    "voice": "the voice: whoever speaks says new words in the exact voice and accent of this reference audio",
}


@dataclass(frozen=True)
class ElementRefs:
    """The reference set a clip is made with: ``photos`` (``images.references.Reference``), ``clips`` and
    ``audios`` (``videos.references.VideoRef`` with their seconds), the user's own first; ``mapping`` who is who;
    ``left_out`` the elements' files that do not go (``[{slug, name, kind, count, reason}]``)."""

    photos: list = field(default_factory=list)
    clips: list = field(default_factory=list)
    mapping: list = field(default_factory=list)
    left_out: list = field(default_factory=list)
    #: The elements it names, in order (for ``element_used``).
    items: list = field(default_factory=list)
    audios: list = field(default_factory=list)


def named(db: Session, user_id, words: str, skills: Sequence[dict] = ()) -> list[Element]:
    """The user's elements the words name by ``@slug``, in their order, then those the skills' instructions name
    (``turn_skills.user_entries``' ``elements``), each once; then each named character's own voice (
    "…") when it is not named already.
    Its places and props never join: what a scene takes is what its words name."""
    from app.services import element_text

    items = list(element_text.expand(db, user_id, words or "").items) if words else []
    have = {item.id for item in items}
    wanted = [i for i in (_uuid(raw) for s in skills or () if isinstance(s, dict) for raw in s.get("elements") or [])
              if i is not None and i not in have]
    if wanted:
        rows = {row.id: row for row in db.query(Element).filter(Element.user_id == user_id, Element.id.in_(wanted))}
        for i in dict.fromkeys(wanted):
            if i in rows:
                items.append(rows[i])
    return _with_voices(db, user_id, items)


def _with_voices(db: Session, user_id, items: list[Element]) -> list[Element]:
    """``items`` and, after them, each character's own voice not among them (each once)."""
    have = {item.id for item in items}
    wanted = [item.voice_id for item in items if item.category == "character" and item.voice_id
              and item.voice_id not in have]
    if not wanted:
        return items
    rows = {row.id: row for row in db.query(Element).filter(
        Element.user_id == user_id, Element.id.in_(wanted), Element.category == VOICE)}
    return [*items, *(rows[i] for i in dict.fromkeys(wanted) if i in rows)]


def _uuid(raw: Any) -> Optional[uuid.UUID]:
    try:
        return uuid.UUID(str(raw))
    except (TypeError, ValueError):
        return None


def _files(db: Session, user_id, items: Sequence[Element]) -> tuple[dict, dict, dict]:
    """``({asset id: True}`` for each item file that is a live image a video model can read, ``{asset id: seconds}``
    for each live video with a known length, ``{asset id: (seconds or None, file name)}`` for each voice's live
    MP3 / WAV sample``)``."""
    from app.services.elements import live_files
    from app.services.media import MAX_IMAGE_SIZE
    from app.services.media_types import ALLOWED_IMAGE_TYPES
    from app.services.videos.references import AUDIO_MIMES

    live = live_files(db, user_id, (str(a) for item in items for a in item.asset_ids or []))
    images = {a: True for a, asset in live.items() if asset.media_type == "image"
              and asset.mime_type in ALLOWED_IMAGE_TYPES and (asset.file_size or 0) <= MAX_IMAGE_SIZE}
    videos = {a: float(asset.duration_seconds) for a, asset in live.items()
              if asset.media_type == "video" and asset.duration_seconds and asset.duration_seconds > 0}
    voices = {str(a) for item in items if item.category == VOICE for a in item.asset_ids or []}
    audios = {a: (float(asset.duration_seconds) if asset.duration_seconds and asset.duration_seconds > 0 else None,
                  asset.file_name or None)
              for a, asset in live.items()
              if a in voices and asset.media_type == "audio" and asset.mime_type in AUDIO_MIMES}
    return images, videos, audios


def _asset_of(db: Session, user_id, photos: Sequence) -> dict:
    """``{(kind, id): library asset id}`` of the photos given: a library file is itself; a chat photo or a post's
    image its library file, when it has one (owner-scoped)."""
    from app.services.chat_attachments.element_photos import _own_assets
    from app.services.images import references as refs

    out = {(p.kind, p.id): str(p.id) for p in photos if p.kind == refs.LIBRARY}
    out.update(_own_assets(db, user_id, [p for p in photos if p.kind != refs.LIBRARY]))
    return out


def _audio_assets(db: Session, user_id, audios: Sequence) -> dict:
    """``{(kind, id): library asset id}`` of the audio given: a library file is itself, a chat audio its library file
    (a voice's sample the message shows as its audio, ``element_photos._samples``), owner-scoped."""
    from app.models.chat_attachment import ChatAttachment
    from app.services.videos import references as video_refs

    out = {(a.kind, a.id): str(a.id) for a in audios if a.kind == video_refs.LIBRARY}
    ids = [a.id for a in audios if a.kind == video_refs.CHAT_AUDIO]
    if ids:
        out.update({(video_refs.CHAT_AUDIO, row_id): str(asset_id) for row_id, asset_id in db.query(
            ChatAttachment.id, ChatAttachment.source_asset_id).filter(
            ChatAttachment.user_id == user_id, ChatAttachment.id.in_(ids), ChatAttachment.source_asset_id.isnot(None),
        ).all()})
    return out


def resolve(db: Session, user, model, words: str, skills: Sequence[dict] = (), frames: Sequence[str] = (),
            explicit: tuple = ((), ())) -> ElementRefs:
    """The reference set for a clip on ``model`` (module docstring). ``explicit``: ``(photos, clips[, audios])`` the
    user gave — checked by the caller (``images.references.Reference``, ``videos.references.VideoRef`` with
    seconds); they go first and as they are (their own limits are the caller's refusals). Reads only."""
    from app.services.images import references as refs
    from app.services.videos import references as video_refs
    from app.services.videos.models import VideoChoiceError, validate_reference_audio, validate_references

    own_photos, own_clips = list(explicit[0] or ()), list(explicit[1] or ())
    own_audios = list(explicit[2] or ()) if len(explicit) > 2 else []
    items = named(db, user.id, words, skills)
    if not items:
        return ElementRefs(own_photos, own_clips, label_items([], own_photos, own_clips, {}, own_audios), [], [],
                           own_audios)
    images, videos, samples = _files(db, user.id, items)
    picked = _asset_of(db, user.id, own_photos)
    have_assets = set(picked.values())
    have_clips = {(c.kind, c.id) for c in own_clips}
    photos, clips, audios = list(own_photos), list(own_clips), list(own_audios)
    heard = _audio_assets(db, user.id, own_audios)
    picked.update(heard)
    have_audios = {(a.kind, a.id) for a in own_audios} | {(video_refs.LIBRARY, uuid.UUID(a)) for a in heard.values()}
    left: dict[tuple, dict] = {}

    def leave(item: Element, kind: str, reason: str) -> None:
        entry = left.setdefault((item.slug, kind, reason), {"slug": item.slug, "name": item.name, "kind": kind,
                                                           "count": 0, "reason": reason})
        entry["count"] += 1

    takes_photos = bool(getattr(model, "takes_reference_photos", False))
    takes_clips = bool(getattr(model, "takes_reference_video", False))
    takes_audio = bool(getattr(model, "takes_reference_audio", False))
    for item in items:
        for raw in item.asset_ids or []:
            asset = str(raw)
            if asset in images:
                if asset in have_assets:
                    continue
                have_assets.add(asset)
                if frames:
                    leave(item, PHOTO, FRAME)
                elif not takes_photos:
                    leave(item, PHOTO, MODEL)
                elif len(photos) >= model.max_reference_photos:
                    leave(item, PHOTO, LIMIT)
                else:
                    photos.append(refs.Reference(refs.LIBRARY, uuid.UUID(asset)))
                    picked[(refs.LIBRARY, uuid.UUID(asset))] = asset
            elif asset in videos:
                clip = video_refs.VideoRef(video_refs.LIBRARY, uuid.UUID(asset), videos[asset])
                if (clip.kind, clip.id) in have_clips:
                    continue
                have_clips.add((clip.kind, clip.id))
                if frames:
                    leave(item, VIDEO, FRAME)
                    continue
                if not takes_clips:
                    leave(item, VIDEO, MODEL)
                    continue
                try:
                    validate_references(model, [c.seconds for c in [*clips, clip]])
                except VideoChoiceError:
                    leave(item, VIDEO, LIMIT)
                    continue
                clips.append(clip)
            elif asset in samples:
                audio = video_refs.VideoRef(video_refs.LIBRARY, uuid.UUID(asset), *samples[asset])
                if (audio.kind, audio.id) in have_audios:
                    continue
                have_audios.add((audio.kind, audio.id))
                if frames:
                    leave(item, AUDIO, FRAME)
                elif not takes_audio:
                    leave(item, AUDIO, MODEL)
                elif audio.seconds is None:
                    leave(item, AUDIO, UNREAD)
                else:
                    try:
                        validate_reference_audio(model, [a.seconds for a in [*audios, audio]])
                    except VideoChoiceError:
                        leave(item, AUDIO, LIMIT)
                        continue
                    audios.append(audio)
    return ElementRefs(photos, clips, label_items(items, photos, clips, picked, audios), list(left.values()), items,
                       audios)


def label_items(items: Sequence[Element], photos: Sequence, clips: Sequence, assets: dict,
                audios: Sequence = ()) -> list[dict]:
    """Who is who among ``photos``, ``clips`` and ``audios`` (``assets``: each photo's library file,
    :func:`_asset_of`): each element holding one of them, in the elements' order, with the 1-based places of its
    photos, videos and audio (``audios`` only when it has one: a map from before voices reads the same)."""
    out = []
    for item in items:
        files = {str(a) for a in item.asset_ids or []}
        at_photos = [n for n, p in enumerate(photos, 1) if assets.get((p.kind, p.id)) in files]
        at_clips = [n for n, c in enumerate(clips, 1) if c.kind == "library" and str(c.id) in files]
        at_audios = [n for n, a in enumerate(audios, 1)
                     if (str(a.id) if a.kind == "library" else assets.get((a.kind, a.id))) in files]
        if at_photos or at_clips or at_audios:
            # A voice's characters among the items: whose voice it is, for the prompt's writer.
            speakers = [i.name for i in items if item.category == VOICE and i.category == "character"
                        and getattr(i, "voice_id", None) == item.id]
            out.append({"slug": item.slug, "name": item.name, "category": item.category,
                        "photos": at_photos, "videos": at_clips, **({"audios": at_audios} if at_audios else {}),
                        **({"speaks_for": speakers} if speakers else {})})
    return out


def label(db: Session, user_id, words: str, skills: Sequence[dict], photos: Sequence, clips: Sequence,
          audios: Sequence = ()) -> list[dict]:
    """The map of a set given as it is (stored on a card, a quote or a row): the elements the words and skills
    name, matched to its photos, clips and audio by their files. ``[]`` when none."""
    return label_set(db, user_id, named(db, user_id, words, skills), photos, clips, audios)


def label_set(db: Session, user_id, items: Sequence[Element], photos: Sequence, clips: Sequence,
              audios: Sequence = ()) -> list[dict]:
    """:func:`label` for elements already read (``prompt_refit``: an offer card's, by their slugs)."""
    if not items or not (photos or clips or audios):
        return []
    return label_items(items, photos, clips, {**_asset_of(db, user_id, photos), **_audio_assets(db, user_id, audios)},
                       audios)


def among(db: Session, user_id, photos: Sequence, clips: Sequence, audios: Sequence = (),
          first: Sequence[str] = ()) -> list[dict]:
    """The map of a set as it was made, no words read: the user's elements holding its files. ``first``: the slugs the
    card already names; another element is named only for files none of those hold."""
    if not (photos or clips or audios):
        return []
    items = db.query(Element).filter(Element.user_id == user_id).order_by(Element.order).all()
    known = [i for i in items if i.slug in set(first)]
    out = label_set(db, user_id, known, photos, clips, audios)
    held = {(key, n) for e in out for key in ("photos", "videos", "audios") for n in e.get(key) or []}
    for entry in label_set(db, user_id, [i for i in items if i not in known], photos, clips, audios):
        places = {(key, n) for key in ("photos", "videos", "audios") for n in entry.get(key) or []}
        if not places & held:
            out.append(entry)
            held |= places
    return out


def _places(word: str, numbers: Sequence[int]) -> str:
    """``photo 3`` · ``photos 1–2`` · ``photos 1, 3``."""
    nums = sorted(numbers)
    if len(nums) == 1:
        return f"{word} {nums[0]}"
    run = nums == list(range(nums[0], nums[-1] + 1))
    return f"{word}s {nums[0]}–{nums[-1]}" if run else f"{word}s {', '.join(map(str, nums))}"


def describe(mapping: Sequence[dict]) -> list[str]:
    """One line per element of the map, for the video prompt's writer and its fallback: "photos 1–2: Anna — the
    character: …"; a brand's files are a style, never an object."""
    lines = []
    for entry in mapping or ():
        role = VIDEO_ROLES.get(str(entry.get("category") or ""))
        where = " and ".join(p for p in (
            _places("photo", entry.get("photos") or []) if entry.get("photos") else "",
            _places("reference video", entry.get("videos") or []) if entry.get("videos") else "",
            _places("reference audio", entry.get("audios") or []) if entry.get("audios") else "",
        ) if p)
        speakers = [str(n) for n in entry.get("speaks_for") or []]
        if speakers:
            role = f"{' and '.join(speakers)}'s own voice: {' and '.join(speakers)} says new words in the exact " \
                   "voice and accent of this reference audio"
        lines.append(f"{where}: {entry.get('name')}" + (f" — {role}" if role else ""))
    return lines


def name_in_prompt(db: Session, user_id, words: str, mapping: Sequence[dict]) -> str:
    """A finished prompt (``prompt_as_is``, the Video Director skill) with each ``@slug`` of the user's elements put
    as the video model can read it: its name and the reference files that are its in the frozen set (``mapping``,
    :func:`label_items`) — "Maya (reference photos 1–2)" at its first mention, "Maya" after; an element none of whose files went in, its name alone. An
    ``@`` that names no element of theirs stays as written."""
    from app.services.at_tokens import TOKEN, token_slugs

    slugs = token_slugs(words or "")
    if not slugs:
        return words
    names = dict(db.query(Element.slug, Element.name).filter(Element.user_id == user_id, Element.slug.in_(slugs)).all())
    placed = {str(e.get("slug") or "").lower(): e for e in mapping or ()}
    # A character's own voice the words do not name (it joined by itself, :func:`named`): said at its first mention.
    voices = {str(n): e["audios"] for e in mapping or () if e.get("audios") and e.get("speaks_for")
              and str(e.get("slug") or "").lower() not in slugs for n in e["speaks_for"]}
    values = {}
    for slug in slugs:
        entry = placed.get(slug) or {}
        name = entry.get("name") or names.get(slug)
        if not name:
            continue
        where = " and ".join(p for p in (
            _places("reference photo", entry["photos"]) if entry.get("photos") else "",
            _places("reference video", entry["videos"]) if entry.get("videos") else "",
            _places("reference audio", entry["audios"]) if entry.get("audios") else "",
        ) if p)
        if name in voices:
            voice = f"speaks in the exact voice and accent of {_places('reference audio', voices[name])}"
            where = f"{where}; {voice}" if where else voice
        values[slug] = (f"{name} ({where})" if where else name, name)
    seen: set[str] = set()

    def put(match) -> str:  # the first mention names its files, the rest the name alone
        slug = match.group(2).lower()
        if slug not in values:
            return match.group(0)
        first, again = values[slug]
        text = again if slug in seen else first
        seen.add(slug)
        return match.group(1) + text

    return TOKEN.sub(put, words)


def _owners(left: Sequence[dict]) -> str:
    slugs = list(dict.fromkeys(f"@{e['slug']}" for e in left))
    names = [f"{s}'s" for s in slugs]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _family(ids: Iterable[str]) -> Optional[str]:
    """The models that take a kind, as a line names them: a family all of whose models take it by its name, any other
    by its own ("Seedance or HappyWan"); None where none does."""
    from app.services.videos.models import VIDEO_MODELS, get_model

    models = [m for m in (get_model(i) for i in ids) if m is not None]
    names = [m.family if all(x in models for x in VIDEO_MODELS.values() if x.family == m.family) else m.label
             for m in models]
    return " or ".join(dict.fromkeys(names)) or None


def notes(left_out: Sequence[dict], model, frames: Sequence[str] = ()) -> list[str]:
    """What a card, a reply or a quote says of the files left out, one line per reason and kind, in English:
    "Grok Imagine Lite doesn't take @anna's photos — Seedance does."."""
    from app.services.videos.models import FIRST_FRAME, photo_reference_models

    out = []
    for reason in (FRAME, MODEL, LIMIT, UNREAD):
        for kind in (PHOTO, VIDEO, AUDIO):
            group = [e for e in left_out or () if e.get("reason") == reason and e.get("kind") == kind]
            if not group:
                continue
            owners, count = _owners(group), sum(int(e.get("count") or 0) for e in group)
            if kind == AUDIO:
                out.append(_voice_note(reason, owners, model, frames))
                continue
            files = "photos" if kind == PHOTO else "videos"
            if reason == FRAME:
                side = "starts" if FIRST_FRAME in (frames or (FIRST_FRAME,)) else "ends"
                out.append(f"It {side} on a photo, so {owners} {files} are left out: a video that starts or ends on "
                           "a photo uses no references.")
            elif reason == MODEL:
                if kind == PHOTO:
                    taker = _family(photo_reference_models())
                    out.append(f"{model.label} doesn't take {owners} photos" + (f" — {taker} does." if taker else "."))
                else:
                    from app.services.videos.models import VIDEO_MODELS

                    taker = _family(m.id for m in VIDEO_MODELS.values() if m.takes_reference_video)
                    out.append(f"{model.label} doesn't follow {owners} videos" + (f" — {taker} does." if taker else "."))
            else:
                most = (f"{model.max_reference_photos} reference photos" if kind == PHOTO else
                        f"{model.max_reference_videos} reference videos, {model.max_reference_seconds} s together")
                one = count == 1
                out.append(f"{model.label} takes at most {most}, so {count} of {owners} {files[:-1] if one else files} "
                           f"{'is' if one else 'are'} left out.")
    return out


def _voice_note(reason: str, owners: str, model, frames: Sequence[str]) -> str:
    """The line for a voice's sample left out: "Grok Imagine Lite doesn't take @maya-voice's voice — Seedance
    does."."""
    from app.services.videos.models import FIRST_FRAME, audio_reference_models

    if reason == FRAME:
        side = "starts" if FIRST_FRAME in (frames or (FIRST_FRAME,)) else "ends"
        return (f"It {side} on a photo, so {owners} voice is left out: a video that starts or ends on a photo "
                "follows no audio.")
    if reason == MODEL:
        taker = _family(audio_reference_models())
        return f"{model.label} doesn't take {owners} voice" + (f" — {taker} does." if taker else ".")
    if reason == UNREAD:
        return f"{owners} voice sample is still being read, so it is left out — try again in a minute."
    return (f"{model.label} follows at most {model.max_reference_audios} audio files, "
            f"{model.max_reference_audio_seconds} s together, so {owners} voice is left out.")


def as_json(found: ElementRefs) -> dict:
    """What a card or a quote stores: ``reference_photos``, ``reference_videos``, ``element_map``, ``left_out``."""
    return {"reference_photos": [p.as_json() for p in found.photos],
            "reference_videos": [c.as_json() for c in found.clips],
            "element_map": list(found.mapping), "left_out": list(found.left_out)}


def capture_used(user_id, items: Iterable[Element], surface: str, key: Any) -> None:
    """``element_used`` once per element and ``key`` (a generation, an offer, a turn): a resend of the same key
    collapses in product analytics (a deterministic event uuid). Never raises."""
    from app.services import analytics

    try:
        for item in {i.id: i for i in items or ()}.values():
            analytics.capture(
                distinct_id=user_id, event="element_used",
                properties={"category": item.category, "surface": surface},
                uuid=uuid.uuid5(_USED_NAMESPACE, f"{key}:{item.id}"),
            )
    except Exception:  # noqa: BLE001 - analytics never breaks a generation
        logger.debug("element_used not captured", exc_info=True)


def capture_named(db: Session, user_id, words: str, surface: str, key: Any) -> None:
    """``element_used`` for the elements ``words`` name by ``@slug`` (an image's prompt, a dialog's). Never raises."""
    if not words or "@" not in words:
        return
    try:
        capture_used(user_id, named(db, user_id, words), surface, key)
    except Exception:  # noqa: BLE001 - analytics never breaks a generation
        logger.debug("element_used not captured", exc_info=True)


def capture_ids(db: Session, user_id, item_ids: Iterable[Any], surface: str, key: Any) -> None:
    """``element_used`` for these elements of the user's (a chat turn's, an AI app's image). Never raises."""
    wanted = [i for i in (_uuid(raw) for raw in item_ids or ()) if i is not None]
    if not wanted:
        return
    try:
        rows = db.query(Element).filter(Element.user_id == user_id, Element.id.in_(wanted)).all()
        capture_used(user_id, rows, surface, key)
    except Exception:  # noqa: BLE001 - analytics never breaks a turn
        logger.debug("element_used not captured", exc_info=True)


_USED_NAMESPACE = uuid.UUID("0b7f6f8e-2c43-4b1e-9d8a-5a3c1e7d9f20")


__all__ = ["AUDIO", "ElementRefs", "FRAME", "LIMIT", "MODEL", "PHOTO", "UNREAD", "VIDEO", "VIDEO_ROLES", "as_json", "capture_ids",
           "capture_named", "capture_used",
           "describe", "label", "label_items", "named", "notes", "resolve"]
