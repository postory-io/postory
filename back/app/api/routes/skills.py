"""Skill routes: a user's saved instructions."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.models.skill import Skill
from app.models.user import User
from app.schemas.skill import (
    CreateSkillRequest,
    SkillResponse,
    SkillsListResponse,
    UpdateSkillRequest,
)
from app.services.coded_http_error import CodedHTTPException
from app.services.skills import (
    MAX_SKILLS_PER_USER,
    SKILL_COVER_UNAVAILABLE,
    SKILL_IS_DEFAULT,
    SKILL_LIMIT_REACHED,
    SKILL_NOT_FOUND,
    SKILL_SLUG_FIXED,
    SKILL_SLUG_TAKEN,
    SkillCoverUnavailable,
    SkillIsDefault,
    SkillLimitReached,
    SkillSlugFixed,
    SkillSlugTaken,
    create_skill,
    delete_skill,
    get_user_skill,
    list_user_skills,
    responses,
    update_skill,
)

router = APIRouter(prefix="/skills", tags=["Skills"])
CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


def _slug_taken() -> CodedHTTPException:
    return CodedHTTPException(
        status_code=status.HTTP_409_CONFLICT, detail="A skill with this slug already exists", code=SKILL_SLUG_TAKEN
    )


def _cover_unavailable() -> CodedHTTPException:
    return CodedHTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail="That image is not in your media library",
        code=SKILL_COVER_UNAVAILABLE,
    )


def _answer(db: Session, skill: Skill) -> SkillResponse:
    return responses(db, skill.user_id, [skill])[0]


def _not_found() -> CodedHTTPException:
    return CodedHTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Skill not found", code=SKILL_NOT_FOUND)


@router.get("", response_model=SkillsListResponse)
def list_skills(current_user: CurrentUser, db: DbSession) -> SkillsListResponse:
    """The user's skills in order; the defaults (Fix & Format first) are added on
    the first read."""
    skills = list_user_skills(db, current_user.id)
    return SkillsListResponse(
        skills=responses(db, current_user.id, skills),
        limit=MAX_SKILLS_PER_USER,
    )


@router.post("", response_model=SkillResponse, status_code=status.HTTP_201_CREATED)
def create(data: CreateSkillRequest, current_user: CurrentUser, db: DbSession) -> SkillResponse:
    """Create a skill. Max 50 per user; the slug is derived from the name when left out.
    `cover_asset_id`: a library image for its cover (422 `skill_cover_unavailable` for any other file)."""
    try:
        skill = create_skill(db, current_user.id, data)
    except SkillLimitReached:
        raise CodedHTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Maximum of {MAX_SKILLS_PER_USER} skills allowed",
            code=SKILL_LIMIT_REACHED,
            fields={"limit": MAX_SKILLS_PER_USER},
        )
    except SkillSlugTaken:
        raise _slug_taken()
    except SkillCoverUnavailable:
        raise _cover_unavailable()
    return _answer(db, skill)


@router.get("/{id_or_slug}", response_model=SkillResponse)
def get_skill(id_or_slug: str, current_user: CurrentUser, db: DbSession) -> SkillResponse:
    """One skill by id or slug."""
    skill = get_user_skill(db, current_user.id, id_or_slug)
    if skill is None:
        raise _not_found()
    return _answer(db, skill)


@router.put("/{skill_id}", response_model=SkillResponse)
def update(
    skill_id: UUID, data: UpdateSkillRequest, current_user: CurrentUser, db: DbSession
) -> SkillResponse:
    """Change a skill; a field left out stays as it is. A default's command is fixed
    (409 `skill_slug_fixed`). `cover_asset_id`: a library image replaces the cover (422
    `skill_cover_unavailable` for any other file), an empty one takes it off."""
    try:
        skill = update_skill(db, current_user.id, skill_id, data)
    except SkillSlugTaken:
        raise _slug_taken()
    except SkillSlugFixed:
        raise CodedHTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A default skill's command can't be changed",
            code=SKILL_SLUG_FIXED,
        )
    except SkillCoverUnavailable:
        raise _cover_unavailable()
    if skill is None:
        raise _not_found()
    return _answer(db, skill)


@router.delete("/{skill_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete(skill_id: UUID, current_user: CurrentUser, db: DbSession) -> None:
    """Delete a skill. A default one is refused (409 `skill_is_default`): turn it off instead."""
    try:
        deleted = delete_skill(db, current_user.id, skill_id)
    except SkillIsDefault:
        raise CodedHTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Default skills can be turned off, not deleted",
            code=SKILL_IS_DEFAULT,
        )
    if not deleted:
        raise _not_found()
