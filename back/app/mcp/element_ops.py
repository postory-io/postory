"""The user's Elements in AI apps and the public API.

An item is a name, an ``@slug``, a text, a category and up to four library files; AGENT's
``services/elements.py`` is its one reader and writer (the cap, the slug rules, whose
images). This module is what MCP and ``/api/v1`` make of it:

* ``list_elements`` / ``GET /api/v1/elements[/{item}]`` (:func:`run_list`);
* ``save_element`` / ``POST /elements``, ``PATCH /elements/{item}`` (:func:`run_save`);
* ``delete_element`` / ``DELETE /elements/{item}`` (:func:`run_delete`): its images
  stay in the media library.

An item is named by its id or its slug (any case, a leading ``@`` allowed). Another
user's is never found: ``not_found`` lists the caller's own.
"""

from __future__ import annotations

from typing import Annotated, Optional

from pydantic import AfterValidator, Field

from app.mcp.errors import McpFailure
from app.schemas.element import (
    CATEGORY_DOC,
    ELEMENT_LOCATIONS_MAX,
    ELEMENT_FILES_MAX,
    ELEMENT_NAME_MAX,
    ELEMENT_SLUG_MAX,
    ELEMENT_TEXT_MAX,
    Category,
)

#: A supplied ``item`` that names nothing (blank, spaces): ``invalid_argument``, never
#: read as "a new item" — that is the omitted one (None).
BLANK_REF = "`item` is blank: send an element's id or slug, or leave it out."


def _not_blank(value: Optional[str]) -> Optional[str]:
    if value is not None and not value.strip():
        raise ValueError(BLANK_REF)
    return value


#: ``item`` as an MCP tool takes it: an id (36) or a slug (64, a leading "@" allowed).
ItemRef = Annotated[Optional[str], Field(max_length=ELEMENT_SLUG_MAX + 1), AfterValidator(_not_blank)]
Name = Annotated[Optional[str], Field(max_length=ELEMENT_NAME_MAX)]
Slug = Annotated[Optional[str], Field(max_length=ELEMENT_SLUG_MAX + 1)]
Text = Annotated[Optional[str], Field(max_length=ELEMENT_TEXT_MAX)]
CategoryArg = Annotated[Optional[Category], Field(description=CATEGORY_DOC)]
AssetIds = Annotated[
    Optional[list[Annotated[str, Field(max_length=36)]]], Field(max_length=ELEMENT_FILES_MAX),
]
#: The links: another element's id or slug; the rules are in ``save_element``'s docstring.
VoiceRef = Annotated[Optional[str], Field(max_length=ELEMENT_SLUG_MAX + 1)]
LinkRefs = Annotated[Optional[list[Annotated[str, Field(max_length=ELEMENT_SLUG_MAX + 1)]]],
                     Field(max_length=ELEMENT_LOCATIONS_MAX)]
LocationRefs = PropRefs = CharacterRefs = LinkRefs


def _require_ref(item: Optional[str]) -> Optional[str]:
    """``item`` as given: None when omitted; a supplied blank one is ``invalid_argument``."""
    if item is not None and not item.strip():
        raise McpFailure(BLANK_REF, code="invalid_argument")
    return item


def _brief(item) -> dict:
    return {"id": str(item.id), "slug": item.slug, "name": item.name}


def entries(db, user_id, items: list) -> list[dict]:
    """Items as an AI app reads them: the text in full, each image with its library file.
    A live one carries ``kept_from_auto_delete`` true: the item holds it under every
    cleanup (``media_retention._held``), so an ``auto_delete_at`` read before is void."""
    from app.services.elements import responses

    fields = {"id", "slug", "name", "category", "text", "images", "voice", "locations", "props", "characters"}
    rows = [r.model_dump(mode="json", include=fields) for r in responses(db, user_id, items)]
    for image in (i for row in rows for i in row["images"] if i["available"]):
        image["kept_from_auto_delete"] = True
    return rows


def _gone(db, user_id) -> McpFailure:
    from app.mcp.links import elements_url
    from app.services.elements import list_elements

    return McpFailure(
        "No element of this user has that id or slug.",
        code="not_found",
        items=[_brief(i) for i in list_elements(db, user_id)],
        elements_url=elements_url(),
    )


def find(db, user_id, wanted: str):
    """The user's item ``wanted`` names (id, else slug), or ``not_found`` listing theirs."""
    from app.services.elements import get_element

    item = get_element(db, user_id, wanted)
    if item is None:
        raise _gone(db, user_id)
    return item


def _session():
    from app.database import SessionLocal

    return SessionLocal()


def run_list(caller, item: Optional[str]) -> dict:
    """``list_elements``: every item of the user in their order, or the one ``item``
    names (``{"item": …}``). Worker thread."""
    from app.mcp.links import elements_url
    from app.models.user import User
    from app.services.elements import list_elements
    from app.services.plan_limits import plan_features

    db = _session()
    try:
        if _require_ref(item) is not None:
            found = find(db, caller.user_id, item)
            return {"item": entries(db, caller.user_id, [found])[0], "elements_url": elements_url()}
        items = entries(db, caller.user_id, list_elements(db, caller.user_id))
        return {"items": items, "count": len(items), "limit": plan_features.cap(db.get(User, caller.user_id), "elements"),
                "elements_url": elements_url()}
    finally:
        db.close()


def _invalid(exc) -> McpFailure:
    """A pydantic refusal as ``invalid_argument`` naming the fields, never the values."""
    fields = sorted({str(err["loc"][0]) for err in exc.errors() if err.get("loc")})
    return McpFailure(
        f"Not a valid element: check {', '.join(fields)} (name 1-{ELEMENT_NAME_MAX}, text 0-{ELEMENT_TEXT_MAX} "
        f"characters; slug starts with a letter: lowercase letters, digits and single hyphens; up to "
        f"{ELEMENT_FILES_MAX} asset_ids).",
        code="invalid_argument",
        fields=fields,
    )


#: A save of a picture that is an element already: the user's own name stands.
SAVED_ALREADY = ("This picture was saved already, as this element (a button on its card does it): it was completed, not "
                 "made twice, and keeps its name and @slug. Call it by them; to rename it, save it with `item`.")


def _already(db, user_id, given: dict):
    """The element a new one would only repeat: the same files and category, where one of the two has no text. The card's
    button saves a drawn hero by its name alone, and the AI app, told of it or not, saved the same picture again with its
    look (claude.ai, live 12-13: @baker-tom and @baker). Two texts over one picture are two elements."""
    from app.services.elements import made_from

    if not given.get("asset_ids") or not given.get("category"):
        return None
    said = bool((given.get("text") or "").strip())
    return next((i for i in made_from(db, user_id, given["category"], given["asset_ids"])
                 if not said or not (i.text or "").strip()), None)


def run_save(caller, item: Optional[str], changes: dict) -> dict:
    """``save_element``: a new item when ``item`` is None (``name`` and a text or an
    image needed), else the given fields of the one it names. A new one that repeats a
    saved one completes it (:func:`_already`). Worker thread."""
    from pydantic import ValidationError

    from app.mcp.common import parse_uuid
    from app.mcp.gates import require_writer
    from app.mcp.links import elements_url
    from app.schemas.element import CreateElementRequest, UpdateElementRequest
    from app.services.elements import (
        MAX_ELEMENTS_PER_USER,
        ElementAssetUnavailable,
        ElementAudioNotAllowed,
        ElementCategoryRequired,
        ElementEmpty,
        ElementLimitReached,
        ElementLinkInvalid,
        ElementNotFound,
        ElementSlugTaken,
        ElementSlugTakenByConnector,
        ElementVideoNotAllowed,
        ElementVoiceSample,
        create_element,
        update_element,
    )

    given = {k: v for k, v in changes.items() if v is not None}
    if "asset_ids" in given:
        given["asset_ids"] = [parse_uuid(v, f"asset_ids[{i}]") for i, v in enumerate(given["asset_ids"])]
    _require_ref(item)
    db = _session()
    try:
        user = require_writer(db, caller)
        user_id = user.id
        # The in-app agent's card undoes a new element by deleting it, so it never takes over an older one.
        twin = None if item is not None or getattr(caller, "in_app", False) else _already(db, user_id, given)
        try:
            if twin is not None:
                rest = {k: v for k, v in given.items() if k not in ("name", "slug", "category", "asset_ids")}
                saved = update_element(db, user_id, twin.id, UpdateElementRequest(**rest)) if rest else twin
            elif item is not None:
                found = find(db, user_id, item)
                if not given:
                    raise McpFailure("Give at least one field to change.", code="invalid_argument")
                saved = update_element(db, user_id, found.id, UpdateElementRequest(**given))
            else:
                source = "api" if getattr(caller, "transport", None) == "rest" else (
                    "agent" if getattr(caller, "in_app", False) else "mcp")
                saved = create_element(db, user_id, CreateElementRequest(**given), source=source)
        except ValidationError as exc:
            raise _invalid(exc) from exc
        except ElementSlugTakenByConnector as exc:
            raise McpFailure(
                "That slug is a connector's @slug (the user's or Postory's catalog); choose another.",
                code="conflict", slug=exc.slug, taken_by="connector",
            ) from exc
        except ElementSlugTaken as exc:
            raise McpFailure(
                "Another of this user's elements has that slug; choose another.",
                code="conflict", slug=exc.slug,
            ) from exc
        except ElementLimitReached as exc:
            raise McpFailure(
                f"This user has {MAX_ELEMENTS_PER_USER} elements, the most there can be; delete one first.",
                code="conflict", limit=MAX_ELEMENTS_PER_USER,
            ) from exc
        except ElementAssetUnavailable as exc:
            raise McpFailure(
                "Not an image, video or audio in this user's media library.", code="media_not_found",
                asset_ids=exc.asset_ids,
            ) from exc
        except ElementCategoryRequired as exc:
            raise McpFailure(
                "An element with files needs a category: character, prop, location, brand, voice or other.",
                code="invalid_argument", fields=["category"],
            ) from exc
        except ElementVideoNotAllowed as exc:
            raise McpFailure(
                "A character, prop or location takes photos only (video models take who or what is in a "
                "picture from photos; a reference video carries motion). Use category brand or other for a video.",
                code="invalid_argument", fields=["category", "asset_ids"], category=exc.category,
            ) from exc
        except ElementAudioNotAllowed as exc:
            raise McpFailure(
                "Only a voice element keeps audio: use category voice for a voice sample.",
                code="invalid_argument", fields=["category", "asset_ids"],
            ) from exc
        except ElementVoiceSample as exc:
            raise McpFailure(f"{exc}.", code="invalid_argument", fields=["asset_ids"]) from exc
        except ElementLinkInvalid as exc:
            raise McpFailure(f"{exc}.", code="invalid_argument", fields=[exc.field], ref=exc.ref) from exc
        except ElementEmpty as exc:
            raise McpFailure(
                "An element needs a text or a file.", code="invalid_argument", fields=["asset_ids", "text"],
            ) from exc
        except ElementNotFound as exc:  # deleted between the find and the update
            raise _gone(db, user_id) from exc
        return {"item": entries(db, user_id, [saved])[0], "created": item is None and twin is None,
                **({"note": SAVED_ALREADY} if twin is not None else {}), "elements_url": elements_url()}
    finally:
        db.close()


def run_delete(caller, item: str) -> dict:
    """``delete_element``: the item ``item`` names, permanently; its images stay in
    the media library. Worker thread."""
    from app.mcp.gates import require_writer
    from app.services.elements import ElementNotFound, delete_element

    _require_ref(item)
    db = _session()
    try:
        user_id = require_writer(db, caller).id
        found = find(db, user_id, item)
        brief = _brief(found)
        try:
            delete_element(db, user_id, found.id)
        except ElementNotFound as exc:  # deleted between the find and the delete
            raise _gone(db, user_id) from exc
        return {**brief, "deleted": True}
    finally:
        db.close()


__all__ = ["AssetIds", "CategoryArg", "CharacterRefs", "ItemRef", "LocationRefs", "Name", "PropRefs", "Slug", "Text", "VoiceRef", "entries", "find", "run_delete", "run_list", "run_save"]
