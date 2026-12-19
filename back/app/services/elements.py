"""A user's Elements: the one reader and writer of its items (was the
Brand kit).

An item is a name, an ``@slug``, a category (``models.element.CATEGORIES``), a text and up to four
library files — images, and videos an AI video follows as a reference; a voice keeps one
audio sample instead (:func:`_require_kinds`); it needs a text or a file, and a category once it
has files. A deleted file's id stays on the item, shown as unavailable: the item still
works, and a save that keeps that id is not refused for it.

Every write holds the user's library lock (``media_library._lock_library``, the ``@`` namespace's
lock too: ``at_namespace``): the cap, the slug and the order are decided one write at a time, and a
file an item takes cannot be cleaned up between its check and the commit. A slug is never a
connector's (``at_namespace.taken_by_connector``): one asked for is refused, a derived one steps past it.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable
from datetime import datetime, timezone

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.element import (
    OTHER, PHOTO_ONLY, VOICE, VOICE_SAMPLE_MAX_SECONDS, VOICE_SAMPLE_MIN_SECONDS, Element,
)

CHARACTER, LOCATION, PROP = "character", "location", "prop"
from app.models.media_asset import MediaAsset
from app.models.skill import Skill
from app.schemas.element import (
    ELEMENT_ORDER_MAX,
    ELEMENT_SLUG_MAX,
    ElementFile,
    ElementLink,
    ElementResponse,
    CreateElementRequest,
    UpdateElementRequest,
)
from app.services import analytics, at_namespace, at_tokens, media_library, slugs

logger = logging.getLogger(__name__)

#: The lists a character keeps of its elements: the kind -> its field in a save, its column.
_LISTS = {LOCATION: ("locations", "location_ids"), PROP: ("props", "prop_ids")}
LINK_FIELDS = ("voice", "locations", "props", "characters")

MAX_ELEMENTS_PER_USER = 100
_SLUG_PREFIX = "element"

#: The codes the app's refusals carry (``CodedHTTPException``): what a client branches on.
ELEMENT_SLUG_TAKEN = "element_slug_taken"
ELEMENT_LIMIT_REACHED = "element_limit_reached"
ELEMENT_NOT_FOUND = "element_not_found"
ELEMENT_ASSET_UNAVAILABLE = "element_asset_unavailable"
ELEMENT_EMPTY = "element_empty"
ELEMENT_CATEGORY_REQUIRED = "element_category_required"
ELEMENT_SLUG_TAKEN_BY_CONNECTOR = "element_slug_taken_by_connector"
ELEMENT_VIDEO_NOT_ALLOWED = "element_video_not_allowed"
ELEMENT_AUDIO_NOT_ALLOWED = "element_audio_not_allowed"
ELEMENT_VOICE_SAMPLE = "element_voice_sample"
ELEMENT_LINK_INVALID = "element_link_invalid"


class ElementRefused(ValueError):
    """A write the elements refuses; nothing was changed."""


class ElementNotFound(ElementRefused):
    """No item of the user has this id."""

    def __init__(self) -> None:
        super().__init__("Element not found")


class ElementSlugTaken(ElementRefused):
    """Another of the user's items already has this slug."""

    def __init__(self, slug: str):
        super().__init__(f"An element with the slug @{slug} already exists")
        self.slug = slug


class ElementSlugTakenByConnector(ElementRefused):
    """The slug is a connector's ``@slug`` (the catalog's or one of the user's connections)."""

    def __init__(self, slug: str):
        super().__init__(f"@{slug} is a connector's; pick another slug")
        self.slug = slug


class ElementLimitReached(ElementRefused):
    """The user already keeps MAX_ELEMENTS_PER_USER items."""

    def __init__(self) -> None:
        super().__init__(f"Maximum of {MAX_ELEMENTS_PER_USER} elements allowed")


class ElementAssetUnavailable(ElementRefused):
    """A file named is not a confirmed image, video or audio of the user's library."""

    def __init__(self, asset_ids: list[str]):
        super().__init__("Not an image, video or audio in this user's media library")
        self.asset_ids = asset_ids


class ElementCategoryRequired(ElementRefused):
    """A new item with files and no category: the user picks it (a text-only one is ``other``)."""

    def __init__(self) -> None:
        super().__init__("Pick a category for an element with files")


class ElementVideoNotAllowed(ElementRefused):
    """A character, prop or location with a video (``models.element.PHOTO_ONLY``)."""

    def __init__(self, category: str) -> None:
        super().__init__(f"A {category} takes photos only; make it a brand or other element to keep a video")
        self.category = category


class ElementAudioNotAllowed(ElementRefused):
    """An audio file in an element that is no voice."""

    def __init__(self) -> None:
        super().__init__("Only a voice element keeps audio; make it a voice")


class ElementVoiceSample(ElementRefused):
    """A voice's files are not one MP3 or WAV sample of 2–15 s (``models.element.VOICE_SAMPLE_*``)."""

    def __init__(self) -> None:
        super().__init__(f"A voice keeps one audio sample: MP3 or WAV, {VOICE_SAMPLE_MIN_SECONDS}–"
                         f"{VOICE_SAMPLE_MAX_SECONDS} seconds")


class ElementLinkInvalid(ElementRefused):
    """A link that names no element of the user's of the kind it takes, or one the item's category
    takes none of: ``voice``, ``locations`` and ``props`` only on a character, ``characters`` only on the others."""

    def __init__(self, field: str, ref: str = "") -> None:
        want = {"voice": "a voice element", "locations": "a location element", "props": "a prop element",
                "characters": "a character element"}.get(field, "an element")
        on = "a voice, a location or a prop" if field == "characters" else "a character"
        super().__init__(f"`{field}` takes {want} of yours, and only {on} has it" + (f" (got {ref!r})" if ref else ""))
        self.field = field
        self.ref = ref


class ElementEmpty(ElementRefused):
    """The item as saved would have no text and no file."""

    def __init__(self) -> None:
        super().__init__("An element needs a text or a file")


# ─── read ───────────────────────────────────────────────────────────────────


def list_elements(db: Session, user_id: uuid.UUID) -> list[Element]:
    """The user's items in their order."""
    return (
        db.query(Element)
        .filter(Element.user_id == user_id)
        .order_by(Element.order, Element.created_at, Element.id)
        .all()
    )


def get_element(db: Session, user_id: uuid.UUID, id_or_slug: uuid.UUID | str) -> Element | None:
    """One of the user's items by id, else by slug (case-insensitive, a leading "@" or the old "$"
    allowed); None when it is missing or someone else's."""
    query = db.query(Element).filter(Element.user_id == user_id)
    item_id = slugs.as_uuid(id_or_slug)
    if item_id is not None:
        return query.filter(Element.id == item_id).first()
    slug = str(id_or_slug or "").strip().lstrip("@$").lower()
    return query.filter(Element.slug == slug).first() if slug else None


def made_from(db: Session, user_id: uuid.UUID, category: str, asset_ids: Iterable[str]) -> list[Element]:
    """The user's elements of ``category`` whose files are exactly ``asset_ids``, oldest first."""
    wanted = sorted({str(i) for i in asset_ids})
    if not wanted:
        return []
    rows = (db.query(Element).filter(Element.user_id == user_id, Element.category == category)
            .order_by(Element.created_at, Element.id).all())
    return [i for i in rows if sorted({str(a) for a in i.asset_ids or []}) == wanted]


def live_images(db: Session, user_id: uuid.UUID, asset_ids: Iterable[str]) -> dict[str, MediaAsset]:
    """The user's live, confirmed images among ``asset_ids``, by id."""
    ids = {uuid.UUID(i) for i in asset_ids}
    if not ids:
        return {}
    rows = media_library._live(db, user_id).filter(MediaAsset.id.in_(ids), MediaAsset.media_type == "image").all()
    return {str(asset.id): asset for asset in rows}


#: The library files an item may hold: images (a chat photo, an AI image's reference), videos (an AI video's
#: reference, ``videos.references.element_videos``) and a voice's audio sample (``videos.element_refs``).
FILE_TYPES = ("image", "video", "audio")


def live_files(db: Session, user_id: uuid.UUID, asset_ids: Iterable[str]) -> dict[str, MediaAsset]:
    """The user's live, confirmed images, videos and audio among ``asset_ids``, by id."""
    ids = {uuid.UUID(i) for i in asset_ids}
    if not ids:
        return {}
    rows = media_library._live(db, user_id).filter(
        MediaAsset.id.in_(ids), MediaAsset.media_type.in_(FILE_TYPES),
    ).all()
    return {str(asset.id): asset for asset in rows}


def responses(db: Session, user_id: uuid.UUID, items: list[Element]) -> list[ElementResponse]:
    """The user's ``items`` as the API answers them, each file with its asset (one query for all), each link with
    the element it names (one query for all)."""
    live = live_files(db, user_id, (i for item in items for i in item.asset_ids))
    links = Links.read(db, user_id) if items else Links([])
    return [
        ElementResponse(
            id=item.id, name=item.name, slug=item.slug, category=item.category, text=item.text,
            images=[_image(asset_id, live.get(asset_id)) for asset_id in item.asset_ids],
            order=item.order, last_used_at=item.last_used_at,
            skills_rewritten=getattr(item, "skills_rewritten", 0),
            created_at=item.created_at, updated_at=item.updated_at,
            voice=_link(links.voice(item)), locations=[_link(i) for i in links.locations(item)],
            props=[_link(i) for i in links.props(item)], characters=[_link(i) for i in links.characters(item)],
        )
        for item in items
    ]


def _link(item: Element | None) -> ElementLink | None:
    return ElementLink(id=item.id, slug=item.slug, name=item.name) if item is not None else None


class Links:
    """The links between a user's elements, read from one list of all of them: a character's own
    voice, its places and its props; a voice's, a location's or a prop's characters. A link to an element deleted or
    no longer of its kind reads as none."""

    def __init__(self, rows: list[Element]):
        self.rows = rows
        self.by_id = {row.id: row for row in rows}

    @classmethod
    def read(cls, db: Session, user_id: uuid.UUID) -> "Links":
        return cls(list_elements(db, user_id))

    def voice(self, item: Element) -> Element | None:
        found = self.by_id.get(item.voice_id) if item.category == CHARACTER and item.voice_id else None
        return found if found is not None and found.category == VOICE else None

    def _listed(self, item: Element, kind: str) -> list[Element]:
        if item.category != CHARACTER:
            return []
        found = (self.by_id.get(slugs.as_uuid(i)) for i in getattr(item, _LISTS[kind][1]) or [])
        return [row for row in found if row is not None and row.category == kind]

    def locations(self, item: Element) -> list[Element]:
        return self._listed(item, LOCATION)

    def props(self, item: Element) -> list[Element]:
        return self._listed(item, PROP)

    def characters(self, item: Element) -> list[Element]:
        if item.category == VOICE:
            return [row for row in self.rows if row.category == CHARACTER and row.voice_id == item.id]
        if item.category in _LISTS:
            column = _LISTS[item.category][1]
            return [row for row in self.rows if row.category == CHARACTER and str(item.id) in (getattr(row, column) or [])]
        return []


def _image(asset_id: str, asset: MediaAsset | None) -> ElementFile:
    if asset is None:
        return ElementFile(asset_id=uuid.UUID(asset_id), available=False)
    return ElementFile(
        asset_id=asset.id, url=asset.public_url, width=asset.width, height=asset.height,
        alt_text=asset.alt_text, available=True, media_type=asset.media_type,
        duration_seconds=asset.duration_seconds if asset.media_type in ("video", "audio") else None,
        file_name=asset.file_name,
    )


# ─── write ──────────────────────────────────────────────────────────────────


def derived_slug(name: str) -> str:
    """The slug a name gives, led by a letter ("2026 launch" -> "element-2026-launch"):
    ``@50`` never names an item."""
    slug = slugs.slugify(name, prefix=_SLUG_PREFIX, max_length=ELEMENT_SLUG_MAX)
    return slug if slug[0].isalpha() else f"{_SLUG_PREFIX}-{slug}"[:ELEMENT_SLUG_MAX].rstrip("-")


def _slug_exists(db: Session, user_id: uuid.UUID, slug: str) -> bool:
    return db.query(Element.id).filter(Element.user_id == user_id, Element.slug == slug).first() is not None


def _check_slug(db: Session, user_id: uuid.UUID, slug: str) -> None:
    """A slug the user asks for: not another item's, not a connector's."""
    if at_namespace.taken_by_connector(db, user_id, slug):
        raise ElementSlugTakenByConnector(slug)
    if _slug_exists(db, user_id, slug):
        raise ElementSlugTaken(slug)


def _require_kinds(category: str, asset_ids: Iterable[str], live: dict[str, MediaAsset]) -> None:
    """A character, prop or location keeps no video (``models.element.PHOTO_ONLY``); only a voice keeps audio, and
    a voice keeps one sample, an MP3 or WAV of 2–15 s (a length not read yet passes: the worker reads it after an
    upload; ``videos.element_refs`` leaves such a sample out until then). A deleted file's id is no file."""
    from app.services.videos.models import REFERENCE_SECONDS_SLACK
    from app.services.videos.references import AUDIO_MIMES

    files = [live[str(a)] for a in asset_ids or [] if str(a) in live]
    if category == VOICE:
        seconds = files[0].duration_seconds if len(files) == 1 else None
        if files and (len(files) > 1 or files[0].media_type != "audio" or files[0].mime_type not in AUDIO_MIMES
                      or (seconds is not None and not VOICE_SAMPLE_MIN_SECONDS <= seconds
                          <= VOICE_SAMPLE_MAX_SECONDS + REFERENCE_SECONDS_SLACK)):
            raise ElementVoiceSample()
        return
    if any(f.media_type == "audio" for f in files):
        raise ElementAudioNotAllowed()
    if category in PHOTO_ONLY and any(f.media_type == "video" for f in files):
        raise ElementVideoNotAllowed(category)


def _require_available(asset_ids: list[str], live: dict[str, MediaAsset], *, keep: Iterable[str] = ()) -> None:
    """Every file is a live image or video of the user's, or one the item already held (``keep``)."""
    missing = [i for i in asset_ids if i not in live and i not in keep]
    if missing:
        raise ElementAssetUnavailable(missing)


def create_element(
    db: Session, user_id: uuid.UUID, data: CreateElementRequest, *, source: str | None = None
) -> Element:
    """A new item, last in order. Raises a ``ElementRefused``; a derived slug the user
    already has gets a free suffix instead of a refusal. ``source`` (agent | mcp | api) sends
    ``element_created`` from here; the app's own forms send it from the browser."""
    media_library._lock_library(db, user_id)
    try:
        item = _create(db, user_id, data)
    except ElementRefused:
        db.rollback()  # release the lock
        raise
    db.commit()
    db.refresh(item)
    if source:
        analytics.capture(
            distinct_id=user_id, event="element_created",
            properties={"category": item.category, "source": source, "files": len(item.asset_ids or [])},
        )
    return item


def _create(db: Session, user_id: uuid.UUID, data: CreateElementRequest) -> Element:
    asset_ids = [str(i) for i in data.asset_ids]
    if not data.text and not asset_ids:
        raise ElementEmpty()
    from app.models.user import User
    from app.services.plan_limits import plan_features

    # One at a time per account: requests sent together each counted the same rows and all passed the limit.
    db.query(User.id).filter(User.id == user_id).with_for_update().first()
    count = db.query(func.count(Element.id)).filter(Element.user_id == user_id).scalar() or 0
    if count >= MAX_ELEMENTS_PER_USER:
        raise ElementLimitReached()
    plan_features.require_up_to(db.get(User, user_id), "elements", count + 1, used=count)
    _require_available(asset_ids, live_files(db, user_id, asset_ids))
    if data.category is None and asset_ids:
        raise ElementCategoryRequired()
    _require_kinds(data.category or OTHER, asset_ids, live_files(db, user_id, asset_ids))
    if data.slug:
        slug = data.slug
        _check_slug(db, user_id, slug)
    else:
        connectors = at_namespace.catalog_slugs() | at_namespace.connector_slugs(db, user_id)
        slug = slugs.free_slug(
            derived_slug(data.name), lambda s: s in connectors or _slug_exists(db, user_id, s),
            prefix=_SLUG_PREFIX, max_length=ELEMENT_SLUG_MAX,
        )
    last = db.query(func.max(Element.order)).filter(Element.user_id == user_id).scalar()
    item = Element(
        id=uuid.uuid4(), user_id=user_id, name=data.name, slug=slug, category=data.category or OTHER, text=data.text,
        asset_ids=asset_ids,
        order=min((last if last is not None else -1) + 1, ELEMENT_ORDER_MAX),
    )
    db.add(item)
    links = {k: getattr(data, k) for k in LINK_FIELDS if getattr(data, k) is not None}
    if links:
        db.flush()  # the item's row exists before a character points at it
        _set_links(db, user_id, item, links)
    return item


# ─── links ──────────────────────────────────────────────────


def _resolve(db: Session, user_id: uuid.UUID, field: str, refs: Iterable[str], category: str) -> list[Element]:
    """The user's elements ``refs`` name (id or slug), each of ``category``; else ``ElementLinkInvalid``."""
    out = []
    for ref in refs:
        found = get_element(db, user_id, ref) if str(ref or "").strip() else None
        if found is None or found.category != category:
            raise ElementLinkInvalid(field, str(ref or ""))
        if found not in out:
            out.append(found)
    return out


def _set_links(db: Session, user_id: uuid.UUID, item: Element, links: dict) -> None:
    """The links given (``schemas.element.LINKS_DOC``), on ``item`` as it is now saved: ``voice`` (``""`` unlinks),
    ``locations`` and ``props`` on a character; ``characters`` on a voice (each of them speaks in it), a location or
    a prop (each of them lists it), the characters left out losing it."""
    own = next((field for field in ("voice", "locations", "props") if field in links), None)
    if own and item.category != CHARACTER:
        raise ElementLinkInvalid(own)
    if "characters" in links and item.category != VOICE and item.category not in _LISTS:
        raise ElementLinkInvalid("characters")
    if "voice" in links:
        voice = links["voice"]
        item.voice_id = _resolve(db, user_id, "voice", [voice], VOICE)[0].id if voice else None
    for kind, (field, column) in _LISTS.items():
        if field in links:
            setattr(item, column, [str(row.id) for row in _resolve(db, user_id, field, links[field], kind)])
    if "characters" in links:
        chosen = {row.id for row in _resolve(db, user_id, "characters", links["characters"], CHARACTER)}
        for row in db.query(Element).filter(Element.user_id == user_id, Element.category == CHARACTER):
            if item.category == VOICE:
                if row.id in chosen:
                    row.voice_id = item.id
                elif row.voice_id == item.id:
                    row.voice_id = None
            else:
                column = _LISTS[item.category][1]
                have = [i for i in getattr(row, column) or [] if i != str(item.id)]
                setattr(row, column, [*have, str(item.id)] if row.id in chosen else have)


def _drop_links(db: Session, user_id: uuid.UUID, item: Element, was: str) -> None:
    """``item`` stopped being a ``was`` (a category change or a delete): the links of that kind go — a character's
    own voice, places and props, a voice from its characters, a location or a prop from their lists."""
    if was == CHARACTER:
        item.voice_id, item.location_ids, item.prop_ids = None, [], []
    elif was == VOICE or was in _LISTS:
        column = _LISTS[was][1] if was in _LISTS else ""
        for row in db.query(Element).filter(Element.user_id == user_id, Element.category == CHARACTER):
            if was == VOICE and row.voice_id == item.id:
                row.voice_id = None
            elif column and str(item.id) in (getattr(row, column) or []):
                setattr(row, column, [i for i in getattr(row, column) if i != str(item.id)])


def update_element(
    db: Session, user_id: uuid.UUID, item_id: uuid.UUID, data: UpdateElementRequest
) -> Element:
    """The item with the given changes; a null or left-out field stays. Raises a
    ``ElementRefused``."""
    media_library._lock_library(db, user_id)
    try:
        item = _update(db, user_id, item_id, data)
    except ElementRefused:
        db.rollback()  # release the lock
        raise
    db.commit()
    db.refresh(item)
    return item


def _owned(db: Session, user_id: uuid.UUID, item_id: uuid.UUID) -> Element:
    item = db.query(Element).filter(Element.id == item_id, Element.user_id == user_id).first()
    if item is None:
        raise ElementNotFound()
    return item


def _update(db: Session, user_id: uuid.UUID, item_id: uuid.UUID, data: UpdateElementRequest) -> Element:
    item = _owned(db, user_id, item_id)
    changes = {k: v for k, v in data.model_dump(exclude_unset=True).items() if v is not None}
    links = {k: changes.pop(k) for k in LINK_FIELDS if k in changes}
    if "slug" in changes and changes["slug"] != item.slug:
        _check_slug(db, user_id, changes["slug"])
    if "asset_ids" in changes:
        changes["asset_ids"] = [str(i) for i in changes["asset_ids"]]
    text, asset_ids = changes.get("text", item.text), changes.get("asset_ids", item.asset_ids)
    if (text, asset_ids) != (item.text, item.asset_ids):
        live = live_files(db, user_id, asset_ids)
        _require_available(asset_ids, live, keep=item.asset_ids)
        # Judged on the row as saved; a deleted file's id is no file.
        if not text and not live:
            raise ElementEmpty()
    if {"category", "asset_ids"} & changes.keys():
        _require_kinds(changes.get("category", item.category), asset_ids, live_files(db, user_id, asset_ids))
    old_slug, old_category = item.slug, item.category
    for field, value in changes.items():
        setattr(item, field, value)
    if item.category != old_category:
        _drop_links(db, user_id, item, old_category)
    if links:
        _set_links(db, user_id, item, links)
    item.skills_rewritten = _rewrite_skills(db, user_id, old_slug, item.slug) if item.slug != old_slug else 0
    return item


def _rewrite_skills(db: Session, user_id: uuid.UUID, old: str, new: str) -> int:
    """``@old`` becomes ``@new`` in the user's skill instructions (a rename keeps the skills
    that call the item working); chat history stays as sent. The number of skills changed.
    Every call is rewritten, even past ``SKILL_INSTRUCTIONS_MAX`` (a cap on what is typed): an
    ``@old`` left behind would silently stop calling the item. The rows are locked,
    so a skill saved meanwhile is read as saved, never overwritten with its older text."""
    changed = 0
    rows = (
        db.query(Skill)
        .filter(Skill.user_id == user_id, Skill.instructions.ilike(f"%@{old}%"))
        .order_by(Skill.id)
        .with_for_update()
    )
    for skill in rows:
        text = at_tokens.replace_tokens(skill.instructions, {old: f"@{new}"})
        if text != skill.instructions:
            skill.instructions = text
            changed += 1
    return changed


def delete_element(db: Session, user_id: uuid.UUID, item_id: uuid.UUID) -> None:
    """Delete one of the user's items; its files stay in the library. Raises
    ``ElementNotFound``."""
    media_library._lock_library(db, user_id)
    try:
        item = _owned(db, user_id, item_id)
    except ElementRefused:
        db.rollback()  # release the lock
        raise
    _drop_links(db, user_id, item, item.category)  # a voice's characters lose it by the key too
    db.delete(item)
    db.commit()


# ─── use ────────────────────────────────────────────────────────────────────


def mark_used(db: Session, item_ids: Iterable[uuid.UUID | str]) -> None:
    """Stamp the items a turn read as used now (the ``@`` menu sorts by it); ``updated_at``
    stays: a use is no edit."""
    ids = [i for i in (slugs.as_uuid(raw) for raw in item_ids or []) if i is not None]
    if not ids:
        return
    db.query(Element).filter(Element.id.in_(ids)).update(
        {Element.last_used_at: datetime.now(timezone.utc), Element.updated_at: Element.updated_at},
        synchronize_session=False,
    )
    db.commit()


def stamp_used(item_ids: Iterable[uuid.UUID | str]) -> None:
    """:func:`mark_used` on its own session; a failure is logged, never the turn's."""
    try:
        from app.database import SessionLocal

        db = SessionLocal()
        try:
            mark_used(db, item_ids)
        finally:
            db.close()
    except Exception:
        logger.error("[ELEMENTS] last_used_at not stamped", exc_info=True)
