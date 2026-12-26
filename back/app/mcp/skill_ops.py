"""The user's skills in AI apps and the public API (
"list my skills", "apply my skill X to this text", "write it in
Postory with skill X" in ChatGPT or Claude, and the same through ``/api/v1``).

A skill is a saved instruction (``models/skill.py``); AGENT's ``services/skills.py``
is its one reader and writer (the default seeded on the first read, the cap, the
slug rules). This module is what MCP and ``/api/v1`` make of it:

* ``list_skills`` / ``GET /api/v1/skills[/{skill}]`` (:func:`run_list`): every skill,
  and one with its instructions in full, so the client model applies it to a text itself,
  at no cost to Postory. An AI app's list leaves ``instructions`` out (up to 8,000
  characters of its context each); the API's list and Postory's own chat keep them;
* ``save_skill`` / ``POST /skills``, ``PATCH /skills/{skill}`` (:func:`run_save`) and
  ``delete_skill`` / ``DELETE /skills/{skill}`` (:func:`run_delete`);
* ``skills`` on ``generate_post`` (:func:`find`: the turn's ``skill_ids``) and ``skill``
  on ``generate_image`` (:func:`skill_ids`) (a general or image skill: its instructions
  go to the image model as the chat's image button sends them, :func:`image_guidance`).

A skill is named by its id or its slug (any case, a leading ``/`` allowed). Another
user's is never found: ``not_found`` lists the caller's own.
"""

from __future__ import annotations

from typing import Annotated, Literal, Optional

from pydantic import AfterValidator, Field

from app.mcp import claude_catalog
from app.mcp.errors import McpFailure

#: A supplied ``skill`` that names nothing (blank, spaces): ``invalid_argument``,
#: never read as "no skill" — that is the omitted one (None).
BLANK_REF = "`skill` is blank: send a skill's id or slug, or leave it out."


def _not_blank(value: Optional[str]) -> Optional[str]:
    if value is not None and not value.strip():
        raise ValueError(BLANK_REF)
    return value


#: ``skill`` as a REST body or path takes it: an id (36) or a slug (64, a leading "/" allowed).
SkillRefField = Annotated[Optional[str], Field(max_length=65)]
#: ``skill`` as an MCP tool takes it: a blank one is the tool's ``invalid_argument``
#: (``input_validation``) before the tool chooses a list, a create, an update or a paid run.
SkillRef = Annotated[SkillRefField, AfterValidator(_not_blank)]


def require_ref(skill: Optional[str]) -> Optional[str]:
    """``skill`` as given: None when omitted; a supplied blank one is ``invalid_argument``."""
    if skill is not None and not skill.strip():
        raise McpFailure(BLANK_REF, code="invalid_argument")
    return skill
#: The kinds an AI app saves (``video``: AI videos only).
SavedKind = Literal["general", "image", "video"]
#: What each target applies (``agents/shared/turn_skills``: TEXT_KINDS, IMAGE_KINDS).
TEXT_KINDS = ("general",)
IMAGE_KINDS = ("general", "image")
#: What a video applies (``videos.skills.VIDEO_KINDS``).
VIDEO_KINDS = ("general", "video")

#: The fields ``save_skill`` takes beside ``skill``.
FIELDS = ("name", "slug", "description", "instructions", "kind", "auto_apply", "always", "enabled", "cover_asset_id")


def _brief(skill) -> dict:
    return {"id": str(skill.id), "slug": skill.slug, "name": skill.name}


def entries(db, user_id, skills: list) -> list[dict]:
    """Skills as an AI app reads them: facts only, the instructions in full, the cover's
    library file (null without one; one query for all). ``cover_kept_from_auto_delete``
    is true beside a cover: the skill holds it under every cleanup (``media_retention._held``)."""
    from app.services.skills import responses

    fields = ("id", "slug", "name", "kind", "auto_apply", "always", "enabled", "is_default", "customized", "description", "instructions",
              "cover_asset_id", "cover_url")
    rows = [r.model_dump(mode="json") for r in responses(db, user_id, skills)]
    return [
        {**{field: row[field] for field in fields},
         "cover_kept_from_auto_delete": True if row["cover_asset_id"] else None}
        for row in rows
    ]


def _article(word: str) -> str:
    """"an" before a vowel ("an image skill"), else "a"."""
    return "an" if word[:1].lower() in "aeiou" else "a"


def _writing_only(caller) -> bool:
    """Claude's directory connector knows the writing skills alone (``claude_catalog``)."""
    return bool(getattr(caller, "claude_host", False))


def find(db, user_id, wanted: str, kinds: Optional[tuple[str, ...]] = None, writing_only: bool = False):
    """The user's skill ``wanted`` names (id, else slug), or the refusal: ``not_found``
    listing the user's skills; with ``kinds``, a skill of another kind is
    ``invalid_argument`` naming the kinds it takes, and one turned off is
    ``invalid_argument`` too (an applying call never runs it in silence)."""
    from app.mcp.links import skills_url
    from app.services.skills import ensure_seeded, get_user_skill, list_user_skills

    ensure_seeded(db, user_id)  # a default named by its slug is found on the user's first call too
    skill = get_user_skill(db, user_id, (wanted or "").strip())
    if skill is None or (writing_only and skill.kind not in TEXT_KINDS):
        raise McpFailure(
            "No skill of this user has that id or slug.",
            code="not_found",
            skills=[_brief(s) for s in list_user_skills(db, user_id) if not writing_only or s.kind in TEXT_KINDS],
            skills_url=skills_url(),
        )
    if kinds is not None and skill.kind not in kinds:
        raise McpFailure(
            f"That skill is {_article(skill.kind)} {skill.kind} skill; this call takes "
            f"{_article(kinds[0])} {' or '.join(kinds)} skill.",
            code="invalid_argument",
            skill=_brief(skill),
        )
    if kinds is not None and not skill.enabled:
        raise McpFailure(
            "That skill is turned off in Postory's Settings → Skills; turn it on there to use it.",
            code="invalid_argument",
            skill=_brief(skill),
        )
    return skill


def _session():
    from app.database import SessionLocal

    return SessionLocal()


# --------------------------------------------------------------------------- #
# list / save / delete
# --------------------------------------------------------------------------- #
def _is_ai_app(caller) -> bool:
    """The call is an AI app's: MCP, not ``/api/v1`` and not Postory's own chat (``in_app``)."""
    return getattr(caller, "transport", "mcp") == "mcp" and not getattr(caller, "in_app", False)


def run_list(caller, skill: Optional[str], part: Optional[str] = None, cards: Optional[bool] = None) -> dict:
    """``list_skills``: every skill of the user in their order (without ``instructions``
    to an AI app) and Postory's built-in ones (``built_in``: the Video Director, which the
    chat loads by itself), or the one ``skill`` names, whole (``{"skill": …}``) with its
    reference ``parts`` — or that ``part``'s text (the chat's ``use_skill`` part).
    ``cards``: whether the app draws our cards (``card_host``; None: unknown, read as it does),
    which the Video Director's words follow (:func:`_for_caller`). Worker thread."""
    from app.mcp.links import skills_url
    from app.services.skills import MAX_SKILLS_PER_USER, list_user_skills

    writing_only = _writing_only(caller)
    db = _session()
    try:
        if part and require_ref(skill) is None:
            raise McpFailure("part applies with a skill: name the skill whose part to read.", code="invalid_argument")
        if require_ref(skill) is not None:
            built_in = None if writing_only else _built_in(skill)
            if built_in is not None:
                built_in = _for_caller(caller, built_in, cards)
                entry, parts = _built_in_entry(built_in), tuple(built_in.get("parts") or ())
            else:
                found = find(db, caller.user_id, skill, writing_only=writing_only)
                entry, parts = entries(db, caller.user_id, [found])[0], _parts(found)
            if part:
                read = next((p for p in parts if p["key"] == part.strip()), None)
                if read is None:
                    raise McpFailure(f"This skill has no part {part.strip()!r}.", code="not_found",
                                     parts=[p["key"] for p in parts])
                return {"skill": {k: entry[k] for k in ("id", "slug", "name")},
                        "part": {k: read[k] for k in ("key", "title", "text")}, "skills_url": skills_url()}
            if parts:
                entry["parts"] = [{k: p[k] for k in ("key", "title", "when")} for p in parts]
            return {"skill": entry, "skills_url": skills_url()}
        rows = list_user_skills(db, caller.user_id)
        items = entries(db, caller.user_id, [s for s in rows if not writing_only or s.kind in TEXT_KINDS])
        built_in = [] if writing_only else [_built_in_entry(s) for s in _built_ins()]
        if _is_ai_app(caller):
            items = [{k: v for k, v in item.items() if k != "instructions"} for item in items]
            built_in = [{k: v for k, v in item.items() if k != "instructions"} for item in built_in]
        return {"skills": items, "count": len(items), "limit": MAX_SKILLS_PER_USER,
                "built_in": built_in, "skills_url": skills_url()}
    finally:
        db.close()


def _built_ins() -> list:
    from app.services.skill_defaults import INTERNAL_SKILLS

    return INTERNAL_SKILLS


def _built_in(ref: str):
    """The built-in skill ``ref`` names (``internal:<slug>`` or its slug), else None."""
    from app.services.skill_defaults import INTERNAL_ID_PREFIX

    slug = ref.strip().removeprefix(INTERNAL_ID_PREFIX)
    return next((s for s in _built_ins() if s["slug"] == slug), None)


def media_ref(skill: Optional[str]) -> Optional[str]:
    """``skill`` as a picture or clip takes it. A built-in one (the Video Director) is steps the caller follows itself,
    with no row to shape a prompt, so naming it is naming none: a model that read it passes it on."""
    wanted = (skill or "").strip()
    return None if not wanted or _built_in(wanted) else wanted


def _for_caller(caller, skill, cards: Optional[bool]):
    """A built-in skill in the words of who reads it: Postory's own chat its cards and actions; everyone else the
    tools they call (``video_director.app_skill``)."""
    from app.services import video_director

    if getattr(caller, "in_app", False) or skill["slug"] != video_director.VIDEO_DIRECTOR_SLUG:
        return skill
    return {**skill, **video_director.app_skill("app" if _is_ai_app(caller) and cards is not False else "plugin")}


def _built_in_entry(skill) -> dict:
    """A built-in skill as an AI app reads it: read-only, never saved or deleted."""
    from app.services.skill_defaults import INTERNAL_ID_PREFIX

    return {"id": INTERNAL_ID_PREFIX + skill["slug"], "slug": skill["slug"], "name": skill["name"],
            "kind": skill["kind"], "description": skill["description"], "instructions": skill["instructions"],
            "built_in": True}


def _parts(skill) -> tuple:
    """A default skill's reference parts (``skill_defaults.parts_of``); none for the user's own."""
    from app.services.skill_defaults import parts_of

    return parts_of(skill.slug) if getattr(skill, "is_default", False) else ()


def _invalid(exc) -> McpFailure:
    """A pydantic refusal as ``invalid_argument`` naming the fields, never the values."""
    fields = sorted({str(err["loc"][0]) for err in exc.errors() if err.get("loc")})
    return McpFailure(
        "Not a valid skill: check " + ", ".join(fields) + " (name 1-80, description 0-300, "
        "instructions 1-8000 characters; slug lowercase letters, digits and single hyphens; cover_asset_id a "
        "library image's id, or empty for no cover).",
        code="invalid_argument",
        fields=fields,
    )


def _writer(db, caller):
    """The caller's user, gated as an AI app's write — or, for Postory's own chat acting
    as the user (``caller.in_app``), without the AI-app switches
    (``gates.require_in_app_writer``, as ``auto_refresh``)."""
    from app.mcp.gates import require_in_app_writer, require_writer

    return (require_in_app_writer if getattr(caller, "in_app", False) else require_writer)(db, caller)


def run_save(caller, skill: Optional[str], changes: dict) -> dict:
    """``save_skill``: a new skill when ``skill`` is None (``name`` and ``instructions``
    needed), else the given fields of the one it names. Worker thread."""
    from pydantic import ValidationError

    from app.mcp.links import skills_url
    from app.schemas.skill import CreateSkillRequest, UpdateSkillRequest
    from app.services.skills import (
        MAX_SKILLS_PER_USER,
        SkillCoverUnavailable,
        SkillLimitReached,
        SkillSlugFixed,
        SkillSlugTaken,
        create_skill,
        ensure_seeded,
        update_skill,
    )

    # An empty cover_asset_id is a change (it takes the cover off); a null one is left out.
    given = {k: v for k, v in changes.items() if k in FIELDS and v is not None}
    require_ref(skill)
    writing_only = _writing_only(caller)
    # Not an argument there (``claude_catalog.NO_IMAGE_FIELDS``); one sent is refused.
    if writing_only and given.get("kind", "general") not in TEXT_KINDS:
        raise claude_catalog.refusal("generate_video" if given["kind"] == "video" else "generate_image")
    db = _session()
    try:
        user_id = _writer(db, caller).id
        ensure_seeded(db, user_id)  # a new skill never takes a default's slug, to lose it at the next read
        try:
            if skill is not None:
                found = find(db, user_id, skill, writing_only=writing_only)
                if not given:
                    raise McpFailure("Give at least one field to change.", code="invalid_argument")
                saved = update_skill(db, user_id, found.id, UpdateSkillRequest(**given))
                created = False
            else:
                saved = create_skill(db, user_id, CreateSkillRequest(**given))
                created = True
        except ValidationError as exc:
            raise _invalid(exc) from exc
        except SkillSlugTaken as exc:
            raise McpFailure(
                "Another of this user's skills has that slug; choose another.",
                code="conflict", slug=exc.slug,
            ) from exc
        except SkillSlugFixed as exc:
            raise McpFailure(
                "That is one of Postory's default skills: its slug can't change. Change its other fields instead.",
                code="conflict", slug=exc.slug, is_default=True,
            ) from exc
        except SkillCoverUnavailable as exc:
            raise McpFailure(
                "The cover is not an image in this user's media library.",
                code="media_not_found", asset_ids=[exc.asset_id],
            ) from exc
        except SkillLimitReached as exc:
            raise McpFailure(
                f"This user has {MAX_SKILLS_PER_USER} skills, the most there can be; delete one first.",
                code="conflict", limit=MAX_SKILLS_PER_USER,
            ) from exc
        if saved is None:  # deleted between the find and the update
            raise McpFailure("No skill of this user has that id or slug.", code="not_found")
        return {"skill": entries(db, user_id, [saved])[0], "created": created, "skills_url": skills_url()}
    finally:
        db.close()


def run_delete(caller, skill: str) -> dict:
    """``delete_skill``: the skill ``skill`` names, permanently; a default one is
    ``conflict`` (it is turned off instead). Worker thread."""
    from app.services.skills import SkillIsDefault, delete_skill

    require_ref(skill)
    db = _session()
    try:
        user = _writer(db, caller)
        found = find(db, user.id, skill, writing_only=_writing_only(caller))
        brief = _brief(found)
        try:
            delete_skill(db, user.id, found.id)
        except SkillIsDefault as exc:
            raise McpFailure(
                "That is one of Postory's default skills: it can't be deleted. Turn it off instead "
                "(save_skill with enabled false).",
                code="conflict", message_id="default_skill_no_delete", skill=brief,
            ) from exc
        return {**brief, "deleted": True}
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# A skill on generate_image
# --------------------------------------------------------------------------- #
def skill_ids(db, user_id, wanted: Optional[str], kinds: tuple[str, ...]) -> list:
    """``[id]`` of the user's skill ``wanted`` names, of one of ``kinds`` (:func:`find`'s
    refusals); ``[]`` when none is named; a supplied blank one is ``invalid_argument``."""
    if require_ref(wanted) is None:
        return []
    return [find(db, user_id, wanted, kinds).id]


def skill_aspect(db, user_id, ids) -> Optional[str]:
    """The shape the first of these skills draws in when it is a default that sets one (``skill_defaults.aspect_of``:
    Create character's 16:9), whatever shape the call names; None otherwise."""
    from app.services.skill_defaults import aspect_of
    from app.services.skills import resolve_skills

    rows = resolve_skills(db, user_id, ids) if ids else []
    return next((shape for r in rows if r.is_default and (shape := aspect_of(r.slug))), None)


def image_guidance(db, user_id, ids) -> str:
    """What the image model gets after the prompt for these skills, as a chat turn's
    image button sends it (``turn_skills.image_guidance``); "" when none is left."""
    from app.agents.shared.turn_skills import ACTIVE_SKILLS_KEY, image_guidance as guidance, user_entries
    from app.services.skills import resolve_skills

    if not ids:
        return ""
    return guidance({ACTIVE_SKILLS_KEY: user_entries(db, user_id, resolve_skills(db, user_id, ids))})


__all__ = [
    "IMAGE_KINDS",
    "SavedKind",
    "SkillRef",
    "SkillRefField",
    "TEXT_KINDS",
    "VIDEO_KINDS",
    "entries",
    "find",
    "image_guidance",
    "require_ref",
    "run_delete",
    "run_list",
    "run_save",
    "skill_aspect",
    "skill_ids",
]
