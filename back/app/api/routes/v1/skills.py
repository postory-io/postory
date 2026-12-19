"""``/api/v1/skills`` — the user's skills (instructions saved in Settings → Skills):
the MCP tools ``list_skills``, ``save_skill`` and ``delete_skill`` (
``mcp/skill_ops.py``; the path's ``{skill}`` is the tools' ``skill``: an id, or a
slug). ``POST /generations`` (``skills``) and ``POST /images/quote`` take ``skill`` too.
"""

from __future__ import annotations

from typing import Annotated, Any, Optional

from fastapi import Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1._common import Answer, op, public_router
from app.api.v1_invoke import idempotent, invoke
from app.mcp.skill_ops import SavedKind
from app.schemas.skill import (
    SKILL_DESCRIPTION_MAX,
    SKILL_INSTRUCTIONS_MAX,
    SKILL_NAME_MAX,
    SKILL_SLUG_MAX,
)

router = public_router("Skills")

SkillPath = Annotated[str, Path(
    max_length=SKILL_SLUG_MAX + 1, description="A skill's `id` from `GET /skills`, or its slug.",
)]

_NAME = "What the user calls it."
_SLUG = "Kebab-case (`hook-first`), unique among the user's skills. Omitted on create: from the name."
_DESCRIPTION = ("When to use it: Postory's agent applies a skill used automatically (`auto_apply`) when this fits "
                "the request (empty: the start of its instructions stands in).")
_INSTRUCTIONS = "The instructions themselves."
_KIND = "`general` (text, images and videos), `image` (images only) or `video` (AI videos only)."
_ALWAYS = ("`true`: applied to every post (`general`), image or video of its kind instead of chosen by its description "
           "(default `false`).")
_AUTO = ("Use automatically (default `true`): Postory applies it when its description fits, or always (`always`); "
         "`false`: only when called by its `/slug` or sent in `skills`.")
_ENABLED = "`false`: turned off, applied nowhere (default `true`)."

_COVER = "Its cover in Postory: an image's `id` of `GET /media-library`."


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class CreateSkillBody(_Body):
    name: str = Field(..., min_length=1, max_length=SKILL_NAME_MAX, description=_NAME)
    slug: Optional[str] = Field(None, max_length=SKILL_SLUG_MAX + 1, description=_SLUG)
    description: Optional[str] = Field(None, max_length=SKILL_DESCRIPTION_MAX, description=_DESCRIPTION)
    instructions: str = Field(..., min_length=1, max_length=SKILL_INSTRUCTIONS_MAX, description=_INSTRUCTIONS)
    kind: Optional[SavedKind] = Field(None, description=_KIND + " Default `general`.")
    always: Optional[bool] = Field(None, description=_ALWAYS)
    auto_apply: Optional[bool] = Field(None, description=_AUTO)
    enabled: Optional[bool] = Field(None, description=_ENABLED)
    cover_asset_id: Optional[str] = Field(None, max_length=36, description=_COVER)


class UpdateSkillBody(_Body):
    """Only what is sent changes."""

    name: Optional[str] = Field(None, min_length=1, max_length=SKILL_NAME_MAX, description=_NAME)
    slug: Optional[str] = Field(None, max_length=SKILL_SLUG_MAX + 1, description=_SLUG)
    description: Optional[str] = Field(None, max_length=SKILL_DESCRIPTION_MAX, description=_DESCRIPTION)
    instructions: Optional[str] = Field(
        None, min_length=1, max_length=SKILL_INSTRUCTIONS_MAX, description=_INSTRUCTIONS,
    )
    kind: Optional[SavedKind] = Field(None, description=_KIND)
    always: Optional[bool] = Field(None, description=_ALWAYS)
    auto_apply: Optional[bool] = Field(None, description=_AUTO)
    enabled: Optional[bool] = Field(None, description=_ENABLED)
    cover_asset_id: Optional[str] = Field(None, max_length=36, description=_COVER + ' `""` removes the cover.')


class SkillsAnswer(Answer):
    #: Each skill: ``id``, ``slug``, ``name``, ``kind``, ``auto_apply``, ``always``, ``enabled``,
    #: ``is_default``, ``customized``, ``description``, ``instructions``, ``cover_asset_id``, ``cover_url``
    #: and ``cover_kept_from_auto_delete``.
    skills: list[dict[str, Any]]
    count: int
    #: Postory's built-in skills (the Video Director), read-only: ``GET /skills/{slug}`` reads one.
    built_in: Optional[list[dict[str, Any]]] = None
    #: How many skills one user may keep.
    limit: int
    #: Settings → Skills, where skills are made and edited in Postory.
    skills_url: Optional[str] = None


class SkillAnswer(Answer):
    skill: dict[str, Any]
    #: ``POST /skills`` and ``PATCH``: true when this call made it.
    created: Optional[bool] = None
    skills_url: Optional[str] = None
    #: ``GET /skills/{skill}?part=``: that reference part's ``key``, ``title`` and ``text``.
    part: Optional[dict[str, Any]] = None


class SkillRemovedAnswer(Answer):
    id: str
    slug: str
    name: str
    deleted: bool = True


@router.get("/skills", response_model=SkillsAnswer, openapi_extra=op("list_skills"))
async def get_skills(caller: ApiCaller) -> Response:
    """Every skill of the user, in their order (a new user starts with Postory's
    own, Fix & Format first): `id`, `slug`, `name`, `kind`, `auto_apply`, `always`, `enabled`, `is_default`,
    `customized` (a default the user edited: it no longer follows Postory's updates), `description`, `instructions` in full and its cover (`cover_asset_id`, `cover_url` and
    `cover_kept_from_auto_delete`, `true`: the media library's cleanup never deletes it; all null
    without one or once the file is deleted) — to apply one to a text, follow its instructions. Free."""
    return await invoke("list_skills", caller)


@router.get(
    "/skills/{skill}", response_model=SkillAnswer, openapi_extra=op("list_skills", errors=(404,)),
)
async def get_skill(
    caller: ApiCaller, skill: SkillPath,
    part: Annotated[Optional[str], Query(max_length=64, description="A reference part's `key` (the skill's `parts`): its text.")] = None,
) -> Response:
    """One skill by its `id` or slug, with the same fields and, for a Postory default, its reference `parts`
    (`key`, `title`, `when`); `?part=<key>` answers that part's `text`. `404 not_found`
    lists the user's `skills` (`id`, `slug`, `name`), or the skill's `parts`. Free."""
    return await invoke("list_skills", caller, skill=skill, **({"part": part} if part else {}))


@router.post(
    "/skills", response_model=SkillAnswer, status_code=201,
    openapi_extra=op("save_skill", errors=(404, 409), idempotent=True),
)
async def post_skill(request: Request, caller: ApiCaller, body: CreateSkillBody) -> Response:
    """Create a skill (50 at most: `409 conflict` with `limit`; a slug the user
    already has: `409 conflict` with `slug`; a `cover_asset_id` that is not an image of the user's
    library: `404 media_not_found`). `Idempotency-Key` replays the
    first answer for 24 hours, so a retry makes no second skill."""
    async def answer() -> Response:
        return await invoke("save_skill", caller, status_code=201, **body.model_dump(exclude_none=True))

    return await idempotent(request, caller, answer)


@router.patch(
    "/skills/{skill}", response_model=SkillAnswer, openapi_extra=op("save_skill", errors=(404, 409)),
)
async def patch_skill(caller: ApiCaller, skill: SkillPath, body: UpdateSkillBody) -> Response:
    """Change a skill's name, slug, description, instructions, kind,
    `auto_apply`, `always`, `enabled` or cover; only what is sent changes (a null is left as it is).
    `cover_asset_id`: a library image replaces the cover, `""` removes it; not an image of the
    user's library: `404 media_not_found`. Default skills take a cover too."""
    return await invoke("save_skill", caller, skill=skill, **body.model_dump(exclude_none=True))


@router.delete(
    "/skills/{skill}", response_model=SkillRemovedAnswer, openapi_extra=op("delete_skill", errors=(404, 409)),
)
async def remove_skill(caller: ApiCaller, skill: SkillPath) -> Response:
    """Delete a skill, permanently. One of Postory's defaults: `409 conflict`
    (turn it off with `enabled` `false` instead)."""
    return await invoke("delete_skill", caller, skill=skill)
