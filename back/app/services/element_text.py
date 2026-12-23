"""``@slug`` in a user's text: an element put in its place.

The token rule is ``services/at_tokens`` (the composer runs the same cases). Only a slug of the
user's own elements is put in; any other ``@x`` stays text (a connector's is the connector's,
an X handle is text).

In its place goes the item's text, its own typed ``/slug``s of the user's skills cut
(``cut_skill_slugs``), or the name of an item with files alone. An ``@`` inside an item's
text is text: one pass, no loops. Callers: a chat message (:func:`expand_message`), a
skill's instructions (:func:`expand_entries`).
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Mapping, Optional

from sqlalchemy.orm import Session

from app.models.element import Element
from app.services.at_tokens import replace_tokens, token_slugs
from app.services.coded_http_error import CodedHTTPException

logger = logging.getLogger(__name__)

#: A message's refusal: its words, the items' put in, pass the chat's limit.
ELEMENT_MESSAGE_TOO_LONG = "element_message_too_long"
#: A saved text (a skill's) grows to this; further tokens stay as typed.
SAVED_TEXT_MAX = 50_000
#: An item's text a title shows whole; a longer one shows as the item's name.
_TITLE_VALUE_MAX = 40


@dataclass
class Expanded:
    """A text with its items put in, and what they bring."""

    text: str
    # The text as a title shows it: a short value, else the item's name.
    title: str
    # In the order first named, each once.
    items: list[Element] = field(default_factory=list)
    # The user's skills the items' texts name by ``/slug``, in order, each once.
    skill_ids: list[str] = field(default_factory=list)
    # The items' images, in order, each once (a deleted file's id too).
    asset_ids: list[str] = field(default_factory=list)

    def refs(self) -> list[dict]:
        """The items as a user message keeps them (``ChatMessage.elements_used``)."""
        return [{"id": str(i.id), "slug": i.slug, "name": i.name} for i in self.items]


def expand(db: Session, user_id: uuid.UUID, text: str, *, limit: int | None = None,
           references: Optional[Mapping[str, int]] = None, brief: bool = False) -> Expanded:
    """``text`` with the user's own ``@slug``s put in; as it is when it names none.
    ``references`` (an image prompt): each image's place among those the image model gets; an
    item with one reads "name (reference image 2 — its role; its text)" (:func:`_with_references`);
    ``brief``: without its text."""
    slugs = token_slugs(text)
    rows = (
        db.query(Element).filter(Element.user_id == user_id, Element.slug.in_(slugs)).all() if slugs else []
    )
    if not rows:
        return Expanded(text=text, title=text)
    by_slug = {row.slug: row for row in rows}
    items = [by_slug[s] for s in slugs if s in by_slug]
    skills = _skills_named(db, user_id, items)
    values = {
        item.slug: _with_references(item, _value(item, [s.slug for s in skills]), references or {}, brief)
        for item in items
    }
    titles = {slug: _title_value(by_slug[slug], value) for slug, value in values.items()}
    return Expanded(
        text=replace_tokens(text, values, limit=limit),
        title=replace_tokens(text, titles),
        items=items,
        skill_ids=[str(s.id) for s in skills],
        asset_ids=list(dict.fromkeys(str(a) for item in items for a in item.asset_ids or [])),
    )


def _skills_named(db: Session, user_id: uuid.UUID, items: list[Element]) -> list:
    from app.agents.shared.turn_skills import APPLIED_KINDS
    from app.services.sessions.turn_skills import typed_slugs
    from app.services.skills import skills_by_slugs

    named = [slug for item in items for slug in typed_slugs(item.text)]
    return [s for s in skills_by_slugs(db, user_id, named) if s.kind in APPLIED_KINDS] if named else []


def _value(item: Element, skill_slugs: list[str]) -> str:
    from app.services.sessions.turn_skills import cut_skill_slugs

    if not item.text.strip():
        return item.name
    return cut_skill_slugs(item.text, skill_slugs, keep_bare=False).strip()


#: How a model uses an element's files, by its category (decision 6): the role its reference
#: images play (an image prompt here; a video prompt's map, ``videos.element_refs``). An ``other`` item's files
#: have none: they are references as they are.
IMAGE_ROLES = {
    "character": "the character",
    "prop": "the prop, keep its exact shape, label and markings",
    "location": "the location/background",
    "brand": "the brand: use this logo where a logo fits, follow these colors and look (a style to follow, not an "
             "object to place)",
}


def _with_references(item: Element, value: str, references: Mapping[str, int], brief: bool = False) -> str:
    """"Anna (reference image 2 — the character; her text)": the item's places among the images sent, the role its
    category gives them (:data:`IMAGE_ROLES`), its text."""
    places = sorted({references[str(a)] for a in item.asset_ids or [] if str(a) in references})
    if not places:
        return value
    label = f"reference image{'s' if len(places) > 1 else ''} {', '.join(map(str, places))}"
    role = IMAGE_ROLES.get(item.category or "")
    words = f"; {value}" if not brief and item.text.strip() and value.strip() else ""
    return f"{item.name} ({label}{f' — {role}' if role else ''}{words})"


def _title_value(item: Element, value: str) -> str:
    return value if len(value) <= _TITLE_VALUE_MAX and "\n" not in value else item.name


def expand_message(db: Session, user_id: uuid.UUID, message: str) -> Expanded:
    """A chat message, its items put in; the words as typed when nothing else is left (an
    item of ``/slug``s alone). Past the chat's limit it is refused (422
    ``element_message_too_long``)."""
    from app.schemas.session import MAX_CHAT_MESSAGE_CHARS

    found = expand(db, user_id, message)
    if not found.items:
        return found
    if len(found.text) > MAX_CHAT_MESSAGE_CHARS:
        raise CodedHTTPException(
            422,
            f"With its elements put in, this message is longer than {MAX_CHAT_MESSAGE_CHARS:,} characters: "
            "name fewer items or shorten their text.",
            code=ELEMENT_MESSAGE_TOO_LONG,
            fields={"limit": MAX_CHAT_MESSAGE_CHARS, "length": len(found.text)},
        )
    if not found.text.strip():
        found.text = message
    return found


def expand_saved(db: Session, user_id: uuid.UUID, text: str) -> Expanded:
    """A skill's saved text, its items put in as they are now. Saved at its own
    typed limit, it grows to SAVED_TEXT_MAX at most."""
    return expand(db, user_id, text, limit=SAVED_TEXT_MAX)


def expand_entries(db: Session, user_id: uuid.UUID, entries: list[dict]) -> list[dict]:
    """A turn's skill entries (``turn_skills.skill_entry``) with their instructions' items
    put in. A ``/slug`` in such an item is cut and never followed: a skill brings no skill.
    An entry keeps its items' ids (``elements``) for their ``last_used_at``."""
    out = []
    for entry in entries:
        found = expand_saved(db, user_id, entry.get("instructions") or "")
        if found.items:
            entry = {**entry, "instructions": found.text, "elements": [str(i.id) for i in found.items]}
        out.append(entry)
    return out
