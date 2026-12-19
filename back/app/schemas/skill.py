"""Skill schemas: a saved instruction applied by its /slug and, while it is used automatically (``auto_apply``),
chosen by the model by its "when to use" or attached to every piece of work of its kind (``always``)."""

import uuid
from datetime import datetime
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator

from app.services.slugs import SLUG_PATTERN, is_uuid_shaped

SkillKind = Literal["general", "image", "video"]

SKILL_NAME_MAX = 80
SKILL_SLUG_MAX = 64
SKILL_DESCRIPTION_MAX = 300
SKILL_INSTRUCTIONS_MAX = 8000
# A position far past any list (50 skills), far under the column's Integer range.
SKILL_ORDER_MAX = 100_000


def _clean_text(value: Optional[str]) -> Optional[str]:
    """Trimmed, without what Postgres cannot store (a NUL, a lone surrogate)."""
    if not isinstance(value, str):
        return value
    return value.encode("utf-8", "ignore").decode().replace("\x00", "").strip()


def _clean_slug(value: Optional[str]) -> Optional[str]:
    """A slug as typed: trimmed, a leading "/" dropped, lowercased; then it must be
    kebab-case and not UUID-shaped (it would read as a skill's id)."""
    if not isinstance(value, str):
        return value
    slug = value.strip().lstrip("/").lower()
    if not SLUG_PATTERN.fullmatch(slug):
        raise ValueError("slug must be lowercase letters, digits and single hyphens (e.g. hook-first)")
    if is_uuid_shaped(slug):
        raise ValueError("slug must not look like an id")
    return slug


def _clean_cover(value: object) -> object:
    """"" (takes the cover off), else the file's id as a UUID's own text; a client's UUID object too."""
    text = str(value).strip() if isinstance(value, (str, uuid.UUID)) else value
    if not isinstance(text, str) or not text:
        return text
    try:
        return str(uuid.UUID(text))
    except ValueError as exc:
        raise ValueError("cover_asset_id must be a library file's id, or empty for no cover") from exc


#: A skill's cover as every surface takes it: the id of one of the user's library images; "" for none.
SkillCoverId = Annotated[Optional[Annotated[str, Field(max_length=36)]], BeforeValidator(_clean_cover)]


class CreateSkillRequest(BaseModel):
    """A new skill. The slug is derived from the name when left out."""

    name: str = Field(..., min_length=1, max_length=SKILL_NAME_MAX)
    slug: Optional[str] = Field(None, min_length=1, max_length=SKILL_SLUG_MAX)
    # When to use it: what the model reads to choose it (empty: the start of its instructions).
    description: str = Field("", max_length=SKILL_DESCRIPTION_MAX)
    instructions: str = Field(..., min_length=1, max_length=SKILL_INSTRUCTIONS_MAX)
    kind: SkillKind = "general"
    # Use automatically: chosen by the model (or attached, ``always``); off: only by its /slug.
    auto_apply: bool = True
    # Attached to every piece of work of its kind instead of chosen by the model.
    always: bool = False
    # Off: applied nowhere, still listed in Settings.
    enabled: bool = True
    # A library image's id; left out, null or "": the skill has no cover of its own.
    cover_asset_id: SkillCoverId = None

    _strip = field_validator("name", "description", "instructions", mode="before")(_clean_text)
    _slug = field_validator("slug", mode="before")(_clean_slug)


class UpdateSkillRequest(BaseModel):
    """A skill's changes; a field left out stays as it is."""

    name: Optional[str] = Field(None, min_length=1, max_length=SKILL_NAME_MAX)
    slug: Optional[str] = Field(None, min_length=1, max_length=SKILL_SLUG_MAX)
    description: Optional[str] = Field(None, max_length=SKILL_DESCRIPTION_MAX)
    instructions: Optional[str] = Field(None, min_length=1, max_length=SKILL_INSTRUCTIONS_MAX)
    kind: Optional[SkillKind] = None
    auto_apply: Optional[bool] = None
    always: Optional[bool] = None
    enabled: Optional[bool] = None
    # A library image's id replaces the cover; "" takes it off; left out or null keeps it.
    cover_asset_id: SkillCoverId = None
    # The skill's place in the user's list; bounded so an append (max + 1) stays an Integer.
    order: Optional[int] = Field(None, ge=0, le=SKILL_ORDER_MAX)

    _strip = field_validator("name", "description", "instructions", mode="before")(_clean_text)
    _slug = field_validator("slug", mode="before")(_clean_slug)


class SkillResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    description: str
    instructions: str
    kind: SkillKind
    # Use automatically; off: only its /slug applies it.
    auto_apply: bool = True
    always: bool = False
    # One of Postory's defaults: never deleted, only turned off.
    is_default: bool = False
    # A default the user edited: it keeps their text and no longer follows Postory's updates.
    customized: bool = False
    # Off: applied nowhere (no / menu, typed /slug or router).
    enabled: bool = True
    # The shape an image skill draws in when none is picked (a default's: Create character 16:9); null: none.
    aspect: Optional[str] = None
    # Its cover: a live image of the user's library, its id and address; both null without
    # one, or once its file is deleted (the skill then shows its default or a drawn one).
    cover_asset_id: Optional[uuid.UUID] = None
    cover_url: Optional[str] = None
    order: int = 0
    last_used_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class SkillCoverRef(BaseModel):
    """A skill a library file is the cover of."""

    id: uuid.UUID
    name: str


class SkillsListResponse(BaseModel):
    skills: list[SkillResponse]
    # How many skills one user may keep.
    limit: int
