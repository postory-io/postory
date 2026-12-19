"""Elements schemas: a name, a category, a text and files called by ``@slug`` (was the Brand kit)."""

import uuid
from datetime import datetime
from typing import Annotated, Literal, Optional

from pydantic import AfterValidator, BaseModel, BeforeValidator, Field

from app.services.slugs import SLUG_PATTERN, is_uuid_shaped

#: ``models.element.CATEGORIES``, as an API type.
Category = Literal["character", "prop", "location", "brand", "voice", "other"]

#: How each category is used, in one line each (decision 3): the API's,
#: MCP's and the agent's description of ``category``.
CATEGORY_DOC = (
    "Category: `character` (a person, mascot or animal kept the same everywhere), `prop` (an object kept exactly: "
    "shape, label), `location` (a place), `brand` (logo, colors, look), `voice` (one MP3/WAV sample, 2-15 s, that "
    "Seedance speaks in), `other` (anything). Videos only in `brand`/`other`, audio only in `voice`. Required with "
    "files; with none: `other`."
)

ELEMENT_NAME_MAX = 80
ELEMENT_SLUG_MAX = 64
ELEMENT_TEXT_MAX = 2000
ELEMENT_FILES_MAX = 4
# A position far past any list, far under the column's Integer range.
ELEMENT_ORDER_MAX = 100_000


def _clean_text(value: object) -> object:
    """Trimmed, without what Postgres cannot store (a NUL, a lone surrogate)."""
    if not isinstance(value, str):
        return value
    return value.encode("utf-8", "ignore").decode().replace("\x00", "").strip()


def _clean_slug(value: object) -> object:
    """A slug as typed: trimmed, a leading "@" (or the old "$") dropped, lowercased; then kebab-case
    that starts with a letter (``@50`` is never one) and is not UUID-shaped (an id)."""
    if not isinstance(value, str):
        return value
    slug = value.strip().lstrip("@$").lower()
    if not SLUG_PATTERN.fullmatch(slug) or not slug[0].isalpha():
        raise ValueError(
            "slug must start with a letter and hold lowercase letters, digits and single hyphens (e.g. summer-sale)"
        )
    if is_uuid_shaped(slug):
        raise ValueError("slug must not look like an id")
    return slug


Name = Annotated[str, Field(min_length=1, max_length=ELEMENT_NAME_MAX), BeforeValidator(_clean_text)]
Slug = Annotated[str, Field(min_length=1, max_length=ELEMENT_SLUG_MAX), BeforeValidator(_clean_slug)]
Text = Annotated[str, Field(max_length=ELEMENT_TEXT_MAX), BeforeValidator(_clean_text)]
# A repeated file counts once, at its first place.
AssetIds = Annotated[
    list[uuid.UUID], Field(max_length=ELEMENT_FILES_MAX), AfterValidator(lambda ids: list(dict.fromkeys(ids)))
]


#: How many places, and how many props, one character may list.
ELEMENT_LOCATIONS_MAX = 20
#: Another element of the user's, by its id or its slug (a leading "@" allowed).
LinkRef = Annotated[str, Field(max_length=ELEMENT_SLUG_MAX + 1), BeforeValidator(_clean_text)]
LinkRefs = Annotated[
    list[LinkRef], Field(max_length=ELEMENT_LOCATIONS_MAX), AfterValidator(lambda refs: list(dict.fromkeys(refs)))
]

#: The links between elements, as the API's, MCP's and the agent's description.
LINKS_DOC = (
    "A character's own `voice` (a voice element: a video naming the character speaks in it, no voice named) and its "
    "`locations` (location elements: its places, offered when a scene names none, never used by default) and `props` "
    "(prop elements: its clothes and things, never used by default); a voice's, a location's or a prop's `characters` "
    "(the characters it belongs to). Each an element's id or slug; `voice` \"\" unlinks, "
    "a list replaces the links, [] none."
)


class CreateElementRequest(BaseModel):
    """A new item: a text, files (images, videos), or both. The slug is derived from the name when left out."""

    name: Name
    slug: Optional[Slug] = None
    # Left out: ``text`` when the item has no file; with files it must be given (``element_category_required``).
    category: Optional[Category] = None
    text: Text = ""
    # The user's own library images and videos (an AI video's reference), in order; the first is the cover. A voice:
    # its one audio sample.
    asset_ids: AssetIds = []
    # Links (``LINKS_DOC``): a character's voice, places and props; a voice's, location's or prop's characters.
    voice: Optional[LinkRef] = None
    locations: Optional[LinkRefs] = None
    props: Optional[LinkRefs] = None
    characters: Optional[LinkRefs] = None


class UpdateElementRequest(BaseModel):
    """An item's changes; a field left out (or null) stays as it is."""

    name: Optional[Name] = None
    slug: Optional[Slug] = None
    category: Optional[Category] = None
    text: Optional[Text] = None
    asset_ids: Optional[AssetIds] = None
    order: Optional[int] = Field(None, ge=0, le=ELEMENT_ORDER_MAX)
    # ``""`` unlinks the voice; a list replaces the links, ``[]`` none (``LINKS_DOC``).
    voice: Optional[LinkRef] = None
    locations: Optional[LinkRefs] = None
    props: Optional[LinkRefs] = None
    characters: Optional[LinkRefs] = None


class ElementFile(BaseModel):
    asset_id: uuid.UUID
    # Null once the file is deleted (available false).
    url: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    alt_text: Optional[str] = None
    available: bool
    # "image", "video" or "audio" (a voice's sample); null once the file is deleted.
    media_type: Optional[str] = None
    # A video's or an audio's length (s).
    duration_seconds: Optional[float] = None
    # Its file name (a voice's sample is shown by it).
    file_name: Optional[str] = None


class ElementLink(BaseModel):
    """Another element an element is linked to."""

    id: uuid.UUID
    slug: str
    name: str


class ElementResponse(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    category: Category
    text: str
    images: list[ElementFile]
    order: int = 0
    last_used_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
    #: On a rename: how many of the user's skills had ``@old`` rewritten to ``@new``.
    skills_rewritten: int = 0
    #: A character's own voice, places and props; a voice's, location's or prop's characters (``LINKS_DOC``).
    voice: Optional[ElementLink] = None
    locations: list[ElementLink] = []
    props: list[ElementLink] = []
    characters: list[ElementLink] = []


class ElementsListResponse(BaseModel):
    items: list[ElementResponse]
    # How many items one user may keep.
    limit: int


class ElementRef(BaseModel):
    """An item a library file is in (a delete's warning names it)."""

    id: uuid.UUID
    name: str
