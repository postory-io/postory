"""``/api/v1/elements`` — the user's elements (texts and images saved in Settings →
Elements, each called by ``@slug``): the MCP tools ``list_elements``,
``save_element`` and ``delete_element`` (``mcp/element_ops.py``; the
path's ``{item}`` is the tools' ``item``: an id, or a slug).
"""

from __future__ import annotations

from typing import Annotated, Optional

from fastapi import Path, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1._common import Answer, op, public_router
from app.api.v1_invoke import idempotent, invoke
from app.mcp import tools_elements  # noqa: F401 — registers the operations
from app.schemas.element import (
    CATEGORY_DOC,
    ELEMENT_FILES_MAX,
    ELEMENT_NAME_MAX,
    ELEMENT_SLUG_MAX,
    ELEMENT_TEXT_MAX,
    ELEMENT_LOCATIONS_MAX,
    Category,
)

router = public_router("Elements")

ItemPath = Annotated[str, Path(
    max_length=ELEMENT_SLUG_MAX + 1, description="An item's `id` from `GET /elements`, or its slug.",
)]
ItemAssetIds = Annotated[list[Annotated[str, Field(max_length=36)]], Field(max_length=ELEMENT_FILES_MAX)]

_NAME = "What the user calls it."
_SLUG = (
    "Kebab-case, a letter first (`summer-sale`), unique among the user's items: `@summer-sale` in a message or a "
    "skill stands for the item. Omitted on create: from the name."
)
_TEXT = "What `@slug` is replaced with. An item has a text, files, or both."
_ASSETS = ("Up to 4 image or video ids from `GET /media-library`, in order; a video is what an AI video follows "
           "(`POST /videos/quote`, Seedance only). A `voice`: one MP3 or WAV audio id of 2-15 s, which a video naming "
           "its `@slug` speaks in (Seedance).")


_VOICE = ("A `character`'s own voice: a `voice` element's id or slug. A video naming the character speaks in it with no "
          "voice named.")
_LOCATIONS = ("A `character`'s places: `location` elements' ids or slugs, in order, replacing its list (`[]`: none). Never "
              "used by default.")
_PROPS = ("A `character`'s props (its clothes, its things): `prop` elements' ids or slugs, in order, replacing its list "
          "(`[]`: none). Never used by default.")
_CHARACTERS = ("A `voice`'s, a `location`'s or a `prop`'s characters: `character` elements' ids or slugs it belongs to, replacing the "
               "list (`[]`: none).")
LinkRefs = Annotated[list[Annotated[str, Field(max_length=ELEMENT_SLUG_MAX + 1)]], Field(max_length=ELEMENT_LOCATIONS_MAX)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class CreateElementBody(_Body):
    name: str = Field(..., min_length=1, max_length=ELEMENT_NAME_MAX, description=_NAME)
    slug: Optional[str] = Field(None, max_length=ELEMENT_SLUG_MAX + 1, description=_SLUG)
    category: Optional[Category] = Field(None, description=CATEGORY_DOC)
    text: Optional[str] = Field(None, max_length=ELEMENT_TEXT_MAX, description=_TEXT)
    asset_ids: Optional[ItemAssetIds] = Field(None, description=_ASSETS)
    voice: Optional[str] = Field(None, max_length=ELEMENT_SLUG_MAX + 1, description=_VOICE)
    locations: Optional[LinkRefs] = Field(None, description=_LOCATIONS)
    props: Optional[LinkRefs] = Field(None, description=_PROPS)
    characters: Optional[LinkRefs] = Field(None, description=_CHARACTERS)


class UpdateElementBody(_Body):
    """Only what is sent changes."""

    name: Optional[str] = Field(None, min_length=1, max_length=ELEMENT_NAME_MAX, description=_NAME)
    slug: Optional[str] = Field(None, max_length=ELEMENT_SLUG_MAX + 1, description=_SLUG)
    category: Optional[Category] = Field(None, description=CATEGORY_DOC)
    text: Optional[str] = Field(None, max_length=ELEMENT_TEXT_MAX, description=_TEXT + ' `""`: no text.')
    asset_ids: Optional[ItemAssetIds] = Field(None, description=_ASSETS + " Replaces the item's; `[]`: none.")
    voice: Optional[str] = Field(None, max_length=ELEMENT_SLUG_MAX + 1, description=_VOICE + ' `""`: unlinks it.')
    locations: Optional[LinkRefs] = Field(None, description=_LOCATIONS)
    props: Optional[LinkRefs] = Field(None, description=_PROPS)
    characters: Optional[LinkRefs] = Field(None, description=_CHARACTERS)


class ElementImage(BaseModel):
    #: The file's id in the media library.
    asset_id: str
    #: Null once the file is deleted (``available`` false).
    url: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    alt_text: Optional[str] = None
    available: bool
    #: ``image``, ``video`` or ``audio`` (a voice's sample); absent once the file is deleted.
    media_type: Optional[str] = None
    #: A video's or an audio's seconds.
    duration_seconds: Optional[float] = None
    #: The file's name.
    file_name: Optional[str] = None
    #: True: the media library's cleanup never deletes it. Absent once the file is deleted.
    kept_from_auto_delete: Optional[bool] = None


class ElementLink(BaseModel):
    id: str
    slug: str
    name: str


class Element(BaseModel):
    id: str
    slug: str
    name: str
    #: ``character``, ``prop``, ``location``, ``brand``, ``voice`` or ``other``.
    category: Category
    text: str
    images: list[ElementImage]
    #: A character's own voice: a video naming the character speaks in it.
    voice: Optional[ElementLink] = None
    #: A character's places, never used by default.
    locations: list[ElementLink] = []
    #: A character's props, never used by default.
    props: list[ElementLink] = []
    #: A voice's, a location's or a prop's characters.
    characters: list[ElementLink] = []


class ElementsAnswer(Answer):
    items: list[Element]
    count: int
    #: How many items one user may keep.
    limit: int
    #: Settings → Elements, where items are made and edited in Postory.
    elements_url: Optional[str] = None


class ElementAnswer(Answer):
    item: Element
    #: ``POST /elements`` and ``PATCH``: true when this call made it.
    created: Optional[bool] = None
    #: ``POST``: the same files were an element of this category already, so that one is answered.
    note: Optional[str] = None
    elements_url: Optional[str] = None


class ElementRemovedAnswer(Answer):
    id: str
    slug: str
    name: str
    deleted: bool = True


@router.get("/elements", response_model=ElementsAnswer, openapi_extra=op("list_elements"))
async def get_elements(caller: ApiCaller) -> Response:
    """Every element of the user, in their order: `id`, `slug`, `name`, `category`,
    `text` in full and `images` (with `kept_from_auto_delete` `true`: the media
    library's cleanup never deletes it; an image whose file was deleted is
    `available` `false` with neither it nor a `url`). Free."""
    return await invoke("list_elements", caller)


@router.get(
    "/elements/{item}", response_model=ElementAnswer, openapi_extra=op("list_elements", errors=(404,)),
)
async def get_element(caller: ApiCaller, item: ItemPath) -> Response:
    """One item by its `id` or slug, with the same fields. `404 not_found`
    lists the user's `items` (`id`, `slug`, `name`). Free."""
    return await invoke("list_elements", caller, item=item)


@router.post(
    "/elements", response_model=ElementAnswer, status_code=201,
    openapi_extra=op("save_element", errors=(404, 409), idempotent=True),
)
async def post_element(request: Request, caller: ApiCaller, body: CreateElementBody) -> Response:
    """Create an element: a `text`, up to 4 library images or videos (a `voice`: one audio sample), or both, and
    its `category` (required with files: else `422 invalid_argument` naming `category`). 100
    items at most: `409 conflict` with `limit`; a slug the user already has:
    `409 conflict` with `slug`; a file that is no image, video or audio of the user's library:
    `404 media_not_found`. `Idempotency-Key` replays the first answer for 24
    hours, so a retry makes no second item. The same files already saved in that category, with one of the
    two having no `text`: that element is completed and answered, `created` `false` with a `note`."""
    async def answer() -> Response:
        return await invoke("save_element", caller, status_code=201, **body.model_dump(exclude_none=True))

    return await idempotent(request, caller, answer)


@router.patch(
    "/elements/{item}", response_model=ElementAnswer, openapi_extra=op("save_element", errors=(404, 409)),
)
async def patch_element(caller: ApiCaller, item: ItemPath, body: UpdateElementBody) -> Response:
    """Change an item's name, slug, category, text, images or links; only what is sent changes.
    An image the item already holds may stay after its file was deleted."""
    return await invoke("save_element", caller, item=item, **body.model_dump(exclude_none=True))


@router.delete(
    "/elements/{item}", response_model=ElementRemovedAnswer, openapi_extra=op("delete_element", errors=(404,)),
)
async def remove_element(caller: ApiCaller, item: ItemPath) -> Response:
    """Delete an item, permanently; its images stay in the media library."""
    return await invoke("delete_element", caller, item=item)
