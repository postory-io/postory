"""Elements images in a chat (section 2).

An item a turn's words name by ``@slug`` (the message, its skills)
brings its library images into the chat as photos with a number: a file this chat already
holds as a live photo keeps that photo, any other becomes a new one
(``library.from_library``). They are on hand, never "the message's photos": a plan that
wants one names its number (``registry.turn_photos``).

* :func:`named` — the images a turn names, each once (the message before the skills).
* :func:`plan` — before the turn's gates, reads only: which are live here, which to
  attach; past ``MAX_CHAT_PHOTOS_PER_TURN`` photos a message is refused whole (422
  ``element_too_many_photos``), never cut.
* :func:`attach` — past the gates: the new ones as unsent photos, for ``binding.bind``.
* :func:`bring` — an item the chat agent names itself ("use my logo", no ``@``): the same, mid-turn.
* :func:`library_files` — the other way: chat photos as the library files an item holds.
* :func:`for_image` — the Generate image button, where no agent decides: the prompt's
  images are references the picture is drawn from. :func:`for_library_image` — AI apps and the
  API, which have no chat: the references are the library files themselves.

An image that is gone, or cannot be kept as a chat photo, is skipped and named in
``missing``: the item works by its words.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any, Iterable, Optional, Sequence

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.element import Element
from app.models.chat_attachment import ChatAttachment
from app.services import elements, element_text, slugs
from app.services.chat_attachments import library, registry
from app.services.coded_http_error import CodedHTTPException
from app.services.media import MAX_IMAGE_SIZE
from app.services.media_types import ALLOWED_IMAGE_TYPES
from app.services.plan_limits import LimitExceeded

logger = logging.getLogger(__name__)

#: A message's refusal: its photos and its items' images pass the message's limit.
ELEMENT_TOO_MANY_PHOTOS = "element_too_many_photos"


@dataclass(frozen=True)
class Named:
    """One image of an item a turn names; ``by`` the words that name it (``registry.BY_*``)."""

    asset_id: str
    slug: str
    name: str
    by: str

    def mark(self) -> dict:
        return {"slug": self.slug, "name": self.name, "by": self.by}


@dataclass(frozen=True)
class Planned:
    """``photos``: each image with the live photo it already is here (None: to attach);
    ``missing``: the items the message names with an image that is not available, each once."""

    photos: tuple[tuple[Named, Optional[str]], ...] = ()
    missing: tuple[Named, ...] = ()


def named_in(items: Iterable[Element], by: str) -> list[Named]:
    return [Named(str(a), item.slug, item.name, by) for item in items for a in item.asset_ids or []]


def once(images: Iterable[Named]) -> list[Named]:
    """Each file once, the first that named it."""
    kept: dict[str, Named] = {}
    for image in images:
        kept.setdefault(image.asset_id, image)
    return list(kept.values())


def named(db: Session, user_id, delta: dict) -> list[Named]:
    """The images the turn ``delta`` (``sessions.chat.build_turn_state_delta``) names."""
    from app.agents.shared.turn_skills import TURN_SKILLS_KEY
    from app.services.sessions.messages import TURN_ELEMENT_KEY

    used = delta.get(TURN_ELEMENT_KEY) or {}
    by_source = {
        registry.BY_MESSAGE: [ref["id"] for ref in used.get("message") or []],
        registry.BY_SKILL: [i for s in delta.get(TURN_SKILLS_KEY) or [] for i in s.get("elements") or []],
    }
    ids = {i for i in (slugs.as_uuid(raw) for raws in by_source.values() for raw in raws) if i is not None}
    if not ids:
        return []
    rows = {
        str(row.id): row
        for row in db.query(Element).filter(Element.user_id == user_id, Element.id.in_(ids)).all()
    }
    return once(
        image for by, raws in by_source.items()
        for image in named_in((rows[str(i)] for i in raws if str(i) in rows), by)
    )


def _attachable(db: Session, user_id, images: Sequence[Named]) -> set[str]:
    """The files of ``images`` a chat can hold: live images of the user's, of a kept type and size."""
    return {
        asset_id for asset_id, asset in elements.live_images(db, user_id, (n.asset_id for n in images)).items()
        if asset.mime_type in ALLOWED_IMAGE_TYPES and asset.file_size <= MAX_IMAGE_SIZE
    }


def _samples(db: Session, user_id, images: Sequence[Named]) -> set[str]:
    """The files of ``images`` that are live MP3 / WAV samples of the user's (a voice's): the message
    shows them as its audio, numbered like its photos ("…");
    the video still takes the voice from its item (``videos.element_refs``), never twice."""
    from app.services.videos.references import AUDIO_MIMES

    if not images:
        return set()
    return {asset_id for asset_id, asset in elements.live_files(db, user_id, (n.asset_id for n in images)).items()
            if asset.media_type == "audio" and asset.mime_type in AUDIO_MIMES}


def _videos(db: Session, user_id, images: Sequence[Named]) -> set[str]:
    """The files of ``images`` that are live videos or audio of the user's library (a voice's sample):
    an AI video's references, never a missing photo."""
    if not images:
        return set()
    return {asset_id for asset_id, asset in elements.live_files(db, user_id, (n.asset_id for n in images)).items()
            if asset.media_type in ("video", "audio")}


def _photos_of(db: Session, user_id, session_id: Optional[str], state: Optional[dict], asset_ids: Iterable[str],
               sent: Sequence[Any] = ()) -> dict[str, str]:
    """``{library file: the photo it already is}``: one this message sends (``sent``), else this
    chat's newest live photo of it — numbered, not deleted by the user, not expired."""
    from app.services.videos.references import AUDIO_MIMES

    wanted = [uuid.UUID(a) for a in asset_ids]
    now = datetime.now(timezone.utc)
    removed = registry.removed_ids(state)
    numbered = {
        str(e["id"]): e.get("n") or 0 for e in registry.registry(state)
        if str(e["id"]) not in removed and not registry.expired(e, now)
    }
    sending = {str(i) for i in sent or ()}
    ids = [i for i in (slugs.as_uuid(raw) for raw in (*numbered, *sending)) if i is not None]
    if not wanted or not ids:
        return {}
    rows = db.query(ChatAttachment).filter(
        ChatAttachment.id.in_(ids), ChatAttachment.user_id == user_id, ChatAttachment.source_asset_id.in_(wanted),
        ChatAttachment.mime_type.in_((*ALLOWED_IMAGE_TYPES, *AUDIO_MIMES)), ChatAttachment.status == "uploaded",
    ).all()
    live = [
        row for row in rows if (row.expires_at is None or row.expires_at > now)
        and (str(row.id) in sending or (session_id is not None and row.session_id == session_id))
    ]
    live.sort(key=lambda row: (str(row.id) in sending, numbered.get(str(row.id), 0)))
    return {str(row.source_asset_id): str(row.id) for row in live}


def plan(db: Session, user_id, session_id: Optional[str], state: Optional[dict], images: Sequence[Named],
         attachment_ids: Sequence[Any] = ()) -> Planned:
    """What ``images`` bring to this message (module docstring); writes nothing."""
    from app.schemas.session import MAX_CHAT_PHOTOS_PER_TURN

    if not images:
        return Planned()
    usable = _attachable(db, user_id, images)
    samples = _samples(db, user_id, [n for n in images if n.asset_id not in usable])
    here = _photos_of(db, user_id, session_id, state, usable | samples, attachment_ids)
    photos = tuple((n, here.get(n.asset_id)) for n in images if n.asset_id in usable | samples)
    # An item's live video is no photo and no missing one: it is an AI video's reference.
    videos = _videos(db, user_id, [n for n in images if n.asset_id not in usable])
    gone = {n.slug: n for n in images
            if n.asset_id not in usable and n.asset_id not in videos and n.by == registry.BY_MESSAGE}
    missing = tuple(gone.values())
    # The message's own photos and what it names or adds; a skill's photo already here adds none.
    sent = {str(i) for i in attachment_ids or ()}
    count = len(sent) + sum(
        1 for n, photo in photos if n.asset_id not in samples and photo not in sent
        and (photo is None or n.by == registry.BY_MESSAGE)
    )
    if photos and count > MAX_CHAT_PHOTOS_PER_TURN:
        raise CodedHTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"A message takes at most {MAX_CHAT_PHOTOS_PER_TURN} photos, the images of its elements "
            f"included, and this one has {count}: remove photos or name fewer items.",
            code=ELEMENT_TOO_MANY_PHOTOS, fields={"limit": MAX_CHAT_PHOTOS_PER_TURN, "count": count},
        )
    return Planned(photos, missing)


def attach(db: Session, user, planned: Planned) -> Planned:
    """``planned`` with every image a photo: the new ones unsent, bound by the caller. The upload
    quota's refusal is raised; a file gone or unreadable meanwhile is skipped (``missing``)."""
    photos, missing = [], list(planned.missing)
    for image, photo_id in planned.photos:
        if photo_id is None:
            photo_id = _new_photo(db, user, image)
        if photo_id is not None:
            photos.append((image, photo_id))
        elif image.by == registry.BY_MESSAGE and all(image.slug != m.slug for m in missing):
            missing.append(image)
    return replace(planned, photos=tuple(photos), missing=tuple(missing))


def _new_photo(db: Session, user, image: Named) -> Optional[str]:
    try:
        # audio: a voice's sample is linked as the message's audio (plan's ``_samples``); an image is as before.
        return str(library.from_library(db, user, uuid.UUID(image.asset_id), audio=True).id)
    except LimitExceeded:
        db.rollback()
        raise
    except Exception as exc:  # noqa: BLE001 - gone, unreadable, storage down: the item works by its words
        db.rollback()
        if isinstance(exc, HTTPException) and exc.status_code == status.HTTP_429_TOO_MANY_REQUESTS:
            raise
        logger.warning("[ELEMENTS] the image of $%s was not attached: %s", image.slug, type(exc).__name__,
                       exc_info=not isinstance(exc, HTTPException))
        return None


def bring(db: Session, user, session_id: str, state: Optional[dict],
          item: Element) -> tuple[list[tuple[ChatAttachment, dict]], bool]:
    """``item``'s images as this running turn's chat photos, bound, with their marks (for
    ``binding.turn_photos_delta``'s ``elements``); and whether an image is not available.
    Refusals: :func:`plan`'s and the upload quota's."""
    from app.services.chat_attachments.binding import bind

    here = registry.meta_shown_ids(registry.turn_meta(state))  # the message's photos, for its limit
    planned = attach(db, user, plan(db, user.id, session_id, state, once(named_in([item], registry.BY_MESSAGE)), here))
    rows = {str(r.id): r for r in bind(db, user.id, session_id, [uuid.UUID(i) for _, i in planned.photos])}
    return [(rows[i], image.mark()) for image, i in planned.photos], bool(planned.missing)


def library_files(db: Session, user, photo_ids: Sequence[str]) -> list[str]:
    """The library files of these chat photos, in order: a photo of a library file is that file,
    any other is saved to the library first (``library.save_to_library``, as its button does; kept).
    Raises what that raises: 404 for a photo or file that is gone, 429 ``media_library_full``."""
    return [str(library.save_to_library(db, user, uuid.UUID(i))[0].id) for i in photo_ids]


# ─── the Generate image button ────────────────────────────────────────────────


@dataclass
class ForImage:
    """An image turn's request with its prompt's items put in. ``match``: the reference whose
    shape "match photo" takes (None: the first); ``made``: the photos made for it, each with
    its mark. ``items``: the elements it names; ``missing``: the slugs with an image not available."""

    prompt: str
    references: list
    match: Optional[tuple[str, uuid.UUID]] = None
    made: list[tuple[ChatAttachment, dict]] = field(default_factory=list)
    items: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


def for_image(db: Session, user, session_id: str, state: Optional[dict], prompt: str, references: Sequence[Any],
              max_references: int) -> ForImage:
    """The prompt's items for the image model: each available image a base after the user's own
    (``references.ordered``: own bases, elements, examples), each ``@slug`` "name (reference image N)"
    with N its place as sent. More images than the model takes is refused
    (``too_many_references``) before any is attached."""
    from app.services.images import references as refs
    from app.services.images.models import PROMPT_MAX

    text, images, _items, _missing = _in_prompt(db, user.id, prompt)
    if not images:
        return ForImage(text, list(references))

    own = refs.ordered(refs.without_copies(db, user.id, refs.parse(references)))
    keys = {(r.kind, r.id) for r in own}
    # A photo the user picked that is an item's file is that image, sent once.
    photo_of = _photos_of(db, user.id, session_id, state, [n.asset_id for n in images],
                          [r.id for r in own if r.kind == refs.CHAT_PHOTO])
    new = sum(1 for n in images if (refs.CHAT_PHOTO, slugs.as_uuid(photo_of.get(n.asset_id) or "")) not in keys)
    if len(own) + new > max_references:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail={"code": "too_many_references"})

    made: list[tuple[ChatAttachment, dict]] = []
    for image in images:
        if image.asset_id in photo_of:
            continue
        photo_id = _new_photo(db, user, image)
        if photo_id is None:
            # A picture drawn without the image it was asked from is never charged for.
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail={"code": "reference_unavailable"})
        photo_of[image.asset_id] = photo_id
        made.append((db.get(ChatAttachment, uuid.UUID(photo_id)), image.mark()))

    brand = {n.asset_id: refs.Reference(refs.CHAT_PHOTO, uuid.UUID(photo_of[n.asset_id])) for n in images}
    sent = refs.ordered(refs.without_copies(db, user.id, [*own, *brand.values()]))
    place = {(r.kind, r.id): at for at, r in enumerate(sent, 1)}
    places = {a: place[(r.kind, r.id)] for a, r in brand.items()}
    text = element_text.expand(db, user.id, prompt, references=places).text
    if len(text) > PROMPT_MAX:  # its images say how it looks: the words asked are never lost to its saved text
        text = element_text.expand(db, user.id, prompt, references=places, brief=True).text
    return ForImage(text, [r.as_json() for r in sent], (own[0].kind, own[0].id) if own else None, made)


def for_library_image(db: Session, user_id, prompt: str, references: Sequence[Any] = ()) -> ForImage:
    """The prompt's items for an image asked outside a chat: each available image a base by its
    library file, after own bases and before examples. A picked copy of that file is reused;
    ``@slug`` labels name the final positions. Match keeps the first own photo, even an example,
    else the first element image. Nothing is written; jobs validates and prices the combined list."""
    from app.services.images import references as refs

    text, images, items, missing = _in_prompt(db, user_id, prompt)
    own = refs.ordered(refs.without_copies(db, user_id, refs.parse(references)))
    # A post image or chat photo can already be the library image a token names.
    # Keep its own reference kind so jobs still validates that picked photo's lifetime.
    assets = _own_assets(db, user_id, own) if images else {}
    picked = {}
    for ref in own:
        asset = assets.get((ref.kind, ref.id))
        if asset is not None:
            picked.setdefault(asset, ref)
    brand = {
        n.asset_id: replace(picked[n.asset_id], role=None) if n.asset_id in picked
        else refs.Reference(refs.LIBRARY, uuid.UUID(n.asset_id))
        for n in images
    }
    sent = refs.ordered([*own, *brand.values()])
    # Distinct own post/chat links to the same asset are one image too. Bases win.
    places = {}
    unique = []
    for ref in sent:
        asset = str(ref.id) if ref.kind == refs.LIBRARY else assets.get((ref.kind, ref.id))
        key = (refs.LIBRARY, asset) if asset is not None else (ref.kind, ref.id)
        if key not in places:
            unique.append(ref)
            places[key] = len(unique)
    if images:
        text = element_text.expand(
            db, user_id, prompt, references={n.asset_id: places[(refs.LIBRARY, n.asset_id)] for n in images},
        ).text
    match = (own[0].kind, own[0].id) if own else None
    return ForImage(text, [r.as_json() for r in unique], match, items=items, missing=missing)


def _own_assets(db: Session, user_id, references: Sequence[Any]) -> dict:
    """Owner-scoped identity of a picked post/chat image, never permission to use it."""
    from app.models.post_media import PostMedia
    from app.services.images import references as refs

    assets = {}
    for kind, model, column in (
        (refs.CHAT_PHOTO, ChatAttachment, ChatAttachment.source_asset_id),
        (refs.POST_MEDIA, PostMedia, PostMedia.asset_id),
    ):
        ids = [r.id for r in references if r.kind == kind]
        if ids:
            assets.update({(kind, row_id): str(asset_id) for row_id, asset_id in db.query(model.id, column).filter(
                model.user_id == user_id, model.id.in_(ids), column.isnot(None),
            ).all()})
    return assets


def _in_prompt(db: Session, user_id, prompt: str) -> tuple[str, list[Named], list[str], list[str]]:
    """An image prompt with its items' words put in, their available images, each once, the items'
    ids, and the slugs with an image that is not available."""
    found = element_text.expand(db, user_id, prompt)
    images = once(named_in(found.items, registry.BY_MESSAGE))
    usable = _attachable(db, user_id, images)
    # An item's live video is no missing photo: it is an AI video's reference.
    videos = _videos(db, user_id, [n for n in images if n.asset_id not in usable])
    return (
        found.text if found.items and found.text.strip() else prompt,
        [n for n in images if n.asset_id in usable],
        [str(i.id) for i in found.items],
        list(dict.fromkeys(n.slug for n in images if n.asset_id not in usable and n.asset_id not in videos)),
    )
