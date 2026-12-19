"""A user's skills: the one reader and writer for the routes, the agent, MCP and the public API.

A skill is a saved instruction, applied as in Claude Code:
every skill that is on and used automatically (``auto_apply``, "Use automatically")
sits in a short catalog — its name and "when to use" (:func:`catalog`) — that the model reads beside a request; it
loads a skill's whole text only when the request fits it (the chat's ``use_skill``; the video pick), so nothing big
rides in every prompt. A skill marked ``always`` is attached by code to every piece of work of its kind instead
(``agents/shared/turn_skills``: a post's text, an image, a video). The user's /slug always applies one: with
``auto_apply`` off, that is the only way (Claude Code's disable-model-invocation). Off is never, everywhere.
The defaults (``skill_defaults``, English only) are given to each
user on the first read of their skills on any surface: the app's list, a chat send,
MCP, the public API; ``users.skills_seeded_at`` marks the copy, and
``users.skill_defaults_version`` the defaults' version their rows follow: a default the user has not edited
(``customized`` false) takes the code's text on their next read after it changes, and a new default is added
then (:func:`ensure_seeded`). A skill of the user's own that
already holds a default's slug keeps its row and id and moves to a free slug
(``fix-format-2``…) so the default can take it. A seeded copy is ``is_default``: never deleted,
only turned off. A skill turned off (``enabled`` false) applies nowhere:
every reader that applies one (``resolve_skills``, ``skills_by_slugs``, :func:`catalog`)
skips it; the lists (Settings, MCP) still show it. A row of the user's own that carries a
default's shipped text on its slug is that default and becomes it in place, never a second
copy beside it (``_adopt_defaults``). A skill's cover is one image of the
user's library: a write that sets one holds the library lock, so the file cannot
be cleaned up between its check and the commit; dropping it only lets the file go, which stays
in the library.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime, timezone

from sqlalchemy import func, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.skill import Skill
from app.models.user import User
from app.schemas.skill import SKILL_ORDER_MAX, SKILL_SLUG_MAX, CreateSkillRequest, SkillResponse, UpdateSkillRequest
from app.services import media_library, skill_covers, slugs
from app.services.post_format import POST_FORMAT_SLUG
from app.services.skill_defaults import (
    WRITING_STYLE_SLUG, aspect_of, default_by_slug, default_skills, default_slugs, defaults_version, parts_of,
    shipped_texts,
)
from app.services.slugs import as_uuid

MAX_SKILLS_PER_USER = 50
_SLUG_PREFIX = "skill"
#: Every kind a skill may have; the catalog's default.
SKILL_KINDS = ("general", "image", "video")
#: A catalog row's "when to use" when the skill has none: the start of its instructions, cut here.
WHEN_FALLBACK_MAX = 200
#: The fields of a default that follow the code while the user has not edited it.
_SYNCED = ("name", "description", "instructions", "kind", "always")


#: The codes the app's refusals carry (``CodedHTTPException``): what a client branches on.
SKILL_SLUG_TAKEN = "skill_slug_taken"
SKILL_LIMIT_REACHED = "skill_limit_reached"
SKILL_NOT_FOUND = "skill_not_found"
SKILL_IS_DEFAULT = "skill_is_default"
SKILL_SLUG_FIXED = "skill_slug_fixed"
SKILL_COVER_UNAVAILABLE = "skill_cover_unavailable"


class SkillSlugTaken(ValueError):
    """Another of the user's skills already has this slug."""

    def __init__(self, slug: str):
        super().__init__(f"A skill with the slug /{slug} already exists")
        self.slug = slug


class SkillIsDefault(ValueError):
    """One of the seeded defaults: it can be turned off, never deleted."""

    def __init__(self, slug: str):
        super().__init__(f"/{slug} is a default skill: turn it off instead of deleting it")
        self.slug = slug


class SkillSlugFixed(ValueError):
    """A default's command never changes: the formatter finds the user's Fix &
    Format by its slug (``post_format.format_rules``)."""

    def __init__(self, slug: str):
        super().__init__(f"/{slug} is a default skill: its command can't change")
        self.slug = slug


class SkillCoverUnavailable(ValueError):
    """The cover named is not a live image of the user's media library."""

    def __init__(self, asset_id: str):
        super().__init__("Not an image in this user's media library")
        self.asset_id = asset_id


class SkillLimitReached(ValueError):
    """The user already keeps MAX_SKILLS_PER_USER skills."""

    def __init__(self) -> None:
        super().__init__(f"Maximum of {MAX_SKILLS_PER_USER} skills allowed")


def slugify(name: str) -> str:
    """A skill's kebab-case slug from its name (``slugs.slugify``)."""
    return slugs.slugify(name, prefix=_SLUG_PREFIX, max_length=SKILL_SLUG_MAX)


def _append_order(last: int | None, index: int = 0) -> int:
    """The order of the ``index``-th row appended after a user's last order ``last``:
    one rule for seeded defaults and creates, capped at SKILL_ORDER_MAX (an Integer)."""
    return min((last if last is not None else -1) + 1 + index, SKILL_ORDER_MAX)


def _adopt_defaults(db: Session, user_id: uuid.UUID) -> None:
    """Make a row of the user's own that IS a default that default, in place (
    a default is never duplicated). It is one when it sits on the default's
    slug, now or former, and its instructions equal a text the default shipped with
    (``skill_defaults.shipped_texts``: equality with our own fixed texts only). Its id, order and
    ``enabled`` stay. Name, description and instructions all as shipped: all
    three, its kind, ``always`` and the slug come to the current ones (``customized`` false) (the slug stays when another skill of the user
    holds the current one); anything the user changed stays, its slug too. Fix & Format always
    takes its current slug, the one its readers know: another skill on it moves to
    a free one. One default per
    user: a default row on either slug wins, then the row on the current slug; the other row
    stays the user's own, untouched. Runs under the seeding claim's lock on the user."""
    defaults = default_skills()
    rows = (
        db.query(Skill.id, Skill.slug, Skill.is_default, Skill.name, Skill.description, Skill.instructions)
        .filter(Skill.user_id == user_id, Skill.slug.in_([s for d in defaults for s in default_slugs(d)]))
        .order_by(Skill.id)
        .with_for_update()  # an edit or rename of one waits: what is compared is what is written
        .all()
    )
    by_slug = {row.slug: row for row in rows}
    for default in defaults:
        held = [by_slug[slug] for slug in default_slugs(default) if slug in by_slug]
        if any(row.is_default for row in held):
            continue
        texts = shipped_texts(default)
        instructions = {text.instructions for text in texts}
        mine = next((row for row in held if row.instructions in instructions), None)
        if mine is None:
            continue
        untouched = (mine.name, mine.description, mine.instructions) in texts
        changes: dict = {Skill.is_default: True, Skill.customized: not untouched}
        if untouched:
            changes |= {getattr(Skill, field): default[field] for field in _SYNCED}
        db.query(Skill).filter(Skill.id == mine.id).update(changes, synchronize_session=False)
        formatter = default["slug"] == POST_FORMAT_SLUG
        if formatter and mine.slug != POST_FORMAT_SLUG and POST_FORMAT_SLUG in by_slug:
            db.query(Skill).filter(Skill.id == by_slug[POST_FORMAT_SLUG].id).update(
                {Skill.slug: _free_slug(db, user_id, POST_FORMAT_SLUG)}, synchronize_session=False
            )
        if formatter or (untouched and default["slug"] not in by_slug):
            try:
                with db.begin_nested():
                    db.query(Skill).filter(Skill.id == mine.id).update(
                        {Skill.slug: default["slug"]}, synchronize_session=False
                    )
            except IntegrityError:  # a rename (it takes no user lock) claimed the slug meanwhile: the old one stays
                pass


def _sync_defaults(db: Session, user_id: uuid.UUID, first_sync: bool) -> None:
    """The user's default rows they have not edited take the code's text now. ``first_sync``: the
    user's rows have never been synced, so one that carries none of the texts its default shipped with, or another
    kind, was edited before ``customized`` existed: it is marked so and keeps its text."""
    rows = db.query(Skill).filter(Skill.user_id == user_id, Skill.is_default.is_(True),
                                  Skill.customized.is_(False)).with_for_update().all()
    for row in rows:
        default = default_by_slug(row.slug)
        if default is None:
            continue
        # A kind of their own is an edit too: no default ever shipped another kind than it has.
        if first_sync and (row.kind != default["kind"]
                           or (row.name, row.description, row.instructions) not in shipped_texts(default)):
            row.customized = True
            continue
        for field in _SYNCED:
            if getattr(row, field) != default[field]:
                setattr(row, field, default[field])


def ensure_seeded(db: Session, user_id: uuid.UUID) -> None:
    """Give the user the defaults, and bring their unedited default rows to the code's text, once per
    defaults' version (:func:`skill_defaults.defaults_version`). A pass COMMITS ``db``: it ends the
    caller's transaction (its row locks) and expires what it loaded, so a caller that locks or
    reads first calls this before that. One conditional
    update claims the pass in the same transaction as its writes, so two first reads at
    once run one pass. The defaults fill only the room left under the cap, after the user's own skills; a row of
    the user's own that is a default becomes it first, taking no room (``_adopt_defaults``);
    a different skill of their own on a default's slug moves to a free slug (it keeps its row
    and id). A default with no room is not given up: the version stays unmarked,
    so a later read adds it once the user has room."""
    version = defaults_version()
    seen = db.query(User.skills_seeded_at, User.skill_defaults_version).filter(User.id == user_id).first()
    if seen is not None and seen.skills_seeded_at is not None and seen.skill_defaults_version == version:
        return
    claimed = db.execute(
        update(User)
        .where(User.id == user_id,
               (User.skills_seeded_at.is_(None)) | (User.skill_defaults_version.is_distinct_from(version)))
        .values(skills_seeded_at=func.coalesce(User.skills_seeded_at, datetime.now(timezone.utc)),
                skill_defaults_version=version)
        .returning(User.id, User.skills_seeded_at)
        .execution_options(synchronize_session=False)
    ).first()
    if claimed is None:
        db.commit()  # another read ran the pass (or no such user): end the transaction
        return
    first_sync = seen is None or seen.skill_defaults_version is None
    _adopt_defaults(db, user_id)
    _sync_defaults(db, user_id, first_sync)
    own = db.query(Skill.id, Skill.slug, Skill.order, Skill.is_default).filter(Skill.user_id == user_id).all()
    room = MAX_SKILLS_PER_USER - len(own)
    last = max((order for _, _, order, _ in own), default=None)
    have = {slug for _, slug, _, is_default in own if is_default}
    # One skill under any slug it has had (an edited YouTube copy keeps its old one).
    missing = [d for d in default_skills() if not have.intersection(default_slugs(d))]
    fresh = missing[: max(room, 0)]
    by_slug = {slug: skill_id for skill_id, slug, _, is_default in own if not is_default}
    for default in fresh:
        mine = by_slug.get(default["slug"])
        if mine is not None:
            db.query(Skill).filter(Skill.id == mine).update(
                {Skill.slug: _free_slug(db, user_id, default["slug"])}, synchronize_session=False
            )
    if fresh:
        # A rename that claims a default's slug after the read above (update_skill takes
        # no user lock) skips that default instead of failing the read.
        db.execute(
            pg_insert(Skill)
            .values([
                {"id": uuid.uuid4(), "user_id": user_id, "order": _append_order(last, index),
                 "is_default": True, "enabled": True, "auto_apply": True, "customized": False,
                 **{k: v for k, v in default.items() if k in _SYNCED or k == "slug"}}
                for index, default in enumerate(fresh)
            ])
            .on_conflict_do_nothing(constraint="uq_skills_user_slug")
        )
    if len(fresh) < len(missing):  # no room for every default yet: a later read adds the rest
        db.execute(
            update(User).where(User.id == user_id).values(skill_defaults_version=None)
            .execution_options(synchronize_session=False)
        )
    db.commit()


def list_user_skills(db: Session, user_id: uuid.UUID) -> list[Skill]:
    """The user's skills in their order (seeding the defaults on the first read)."""
    ensure_seeded(db, user_id)
    return (
        db.query(Skill)
        .filter(Skill.user_id == user_id)
        .order_by(Skill.order, Skill.created_at)
        .all()
    )


def responses(db: Session, user_id: uuid.UUID, skills: list[Skill]) -> list[SkillResponse]:
    """The user's ``skills`` as the API answers them, each with its cover (one query for all)."""
    live = skill_covers.live_images(db, user_id, (s.cover_asset_id for s in skills))
    out = []
    for skill in skills:
        asset = live.get(skill.cover_asset_id)
        out.append(SkillResponse.model_validate(skill).model_copy(update={
            "cover_asset_id": asset.id if asset else None,
            # The library keeps no smaller variant of an image: its own file.
            "cover_url": asset.public_url if asset else None,
            "aspect": aspect_of(skill.slug) if skill.is_default else None,
        }))
    return out


def get_user_skill(db: Session, user_id: uuid.UUID, id_or_slug: uuid.UUID | str) -> Skill | None:
    """One of the user's skills by id, else by slug (case-insensitive, a leading "/"
    allowed); None when it is missing or someone else's. A slug is never UUID-shaped
    (``schemas.skill``), so a reference is one or the other."""
    query = db.query(Skill).filter(Skill.user_id == user_id)
    skill_id = as_uuid(id_or_slug)
    if skill_id is not None:
        return query.filter(Skill.id == skill_id).first()
    slug = str(id_or_slug or "").strip().lstrip("/").lower()
    if not slug:
        return None
    return query.filter(func.lower(Skill.slug) == slug).first()


def _slug_exists(db: Session, user_id: uuid.UUID, slug: str, *, except_id: uuid.UUID | None = None) -> bool:
    query = db.query(Skill.id).filter(Skill.user_id == user_id, Skill.slug == slug)
    if except_id is not None:
        query = query.filter(Skill.id != except_id)
    return query.first() is not None


def _free_slug(db: Session, user_id: uuid.UUID, base: str) -> str:
    """``base``, or ``base-2``, ``base-3``… — the first the user does not have yet."""
    return slugs.free_slug(
        base, lambda slug: _slug_exists(db, user_id, slug), prefix=_SLUG_PREFIX, max_length=SKILL_SLUG_MAX
    )


def _commit_or_slug_taken(db: Session, slug: str) -> None:
    """Commit; a race that wrote the same slug first (uq_skills_user_slug) is SkillSlugTaken."""
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        if constraint == "uq_skills_user_slug":
            raise SkillSlugTaken(slug) from exc
        raise


def _cover(db: Session, user_id: uuid.UUID, asset_id: str) -> uuid.UUID | None:
    """``asset_id`` as a cover to save ("": none); raises SkillCoverUnavailable for one that is
    no live image of the user's. The caller holds the library lock."""
    if not asset_id:
        return None
    wanted = uuid.UUID(asset_id)
    if wanted not in skill_covers.live_images(db, user_id, [wanted]):
        raise SkillCoverUnavailable(asset_id)
    return wanted


# A derived slug another create wrote first is recomputed this many times.
_CREATE_ATTEMPTS = 3


def create_skill(db: Session, user_id: uuid.UUID, data: CreateSkillRequest) -> Skill:
    """A new skill, last in order. Raises SkillLimitReached at the cap and SkillSlugTaken
    for a given slug the user already has (a derived slug gets a free suffix instead),
    SkillCoverUnavailable for a cover that is not a live image of theirs. The user row is locked
    while the cap, slug and order are decided, so parallel creates run one after another."""
    for attempt in range(_CREATE_ATTEMPTS):
        if data.cover_asset_id:
            media_library._lock_library(db, user_id)
        db.query(User.id).filter(User.id == user_id).with_for_update().one()
        count = db.query(func.count(Skill.id)).filter(Skill.user_id == user_id).scalar() or 0
        if count >= MAX_SKILLS_PER_USER:
            db.rollback()  # release the lock
            raise SkillLimitReached()
        if data.slug:
            if _slug_exists(db, user_id, data.slug):
                db.rollback()
                raise SkillSlugTaken(data.slug)
            slug = data.slug
        else:
            slug = _free_slug(db, user_id, slugify(data.name))
        try:
            cover = _cover(db, user_id, data.cover_asset_id or "")
        except SkillCoverUnavailable:
            db.rollback()
            raise
        last = db.query(func.max(Skill.order)).filter(Skill.user_id == user_id).scalar()
        skill = Skill(
            id=uuid.uuid4(),
            user_id=user_id,
            name=data.name,
            slug=slug,
            description=data.description,
            instructions=data.instructions,
            kind=data.kind,
            auto_apply=data.auto_apply,
            always=data.always,
            enabled=data.enabled,
            cover_asset_id=cover,
            # Last, after seeded defaults too; never past SKILL_ORDER_MAX.
            order=_append_order(last),
        )
        db.add(skill)
        try:
            _commit_or_slug_taken(db, slug)
        except SkillSlugTaken:
            if data.slug or attempt == _CREATE_ATTEMPTS - 1:
                raise
            continue  # a derived slug lost a race (an update wrote it): recompute
        db.refresh(skill)
        return skill
    raise AssertionError("unreachable")


def update_skill(
    db: Session, user_id: uuid.UUID, skill_id: uuid.UUID, data: UpdateSkillRequest
) -> Skill | None:
    """The skill with the given changes; None when it is missing or someone else's.
    Raises SkillSlugTaken for a slug another of the user's skills has, SkillSlugFixed
    for a new slug on a default (its command is fixed) and SkillCoverUnavailable
    for a cover that is not a live image of theirs. A null field is left as it is; the cover
    is taken off by an empty one (a default then shows its own art again)."""
    if data.cover_asset_id:
        media_library._lock_library(db, user_id)
    try:
        return _update_skill(db, user_id, skill_id, data)
    except (SkillSlugFixed, SkillSlugTaken, SkillCoverUnavailable):
        db.rollback()  # release the lock
        raise


def _update_skill(
    db: Session, user_id: uuid.UUID, skill_id: uuid.UUID, data: UpdateSkillRequest
) -> Skill | None:
    skill = db.query(Skill).filter(Skill.id == skill_id, Skill.user_id == user_id).first()
    if skill is None:
        return None
    changes = {k: v for k, v in data.model_dump(exclude_unset=True).items() if v is not None}
    slug = changes.get("slug")
    if slug and slug != skill.slug and skill.is_default:
        raise SkillSlugFixed(skill.slug)
    if slug and slug != skill.slug and _slug_exists(db, user_id, slug, except_id=skill.id):
        raise SkillSlugTaken(slug)
    if "cover_asset_id" in changes:
        changes["cover_asset_id"] = _cover(db, user_id, changes["cover_asset_id"])
    for field, value in changes.items():
        setattr(skill, field, value)
    default = default_by_slug(skill.slug) if skill.is_default else None
    if default is not None and any(field in _SYNCED for field in changes):
        # Edited, it keeps the user's text; brought back to the code's exactly, it follows the code again.
        skill.customized = any(getattr(skill, field) != default[field] for field in _SYNCED)
    _commit_or_slug_taken(db, slug or skill.slug)
    db.refresh(skill)
    return skill


def delete_skill(db: Session, user_id: uuid.UUID, skill_id: uuid.UUID) -> bool:
    """Delete one of the user's skills; False when it is missing or someone else's.
    Raises SkillIsDefault for a seeded default: it is turned off, never deleted."""
    skill = db.query(Skill).filter(Skill.id == skill_id, Skill.user_id == user_id).first()
    if skill is None:
        return False
    if skill.is_default:
        raise SkillIsDefault(skill.slug)
    db.delete(skill)
    db.commit()
    return True


def resolve_skills(db: Session, user_id: uuid.UUID, ids: Iterable[uuid.UUID | str]) -> list[Skill]:
    """The user's own skills among ``ids``, in the order asked; an unknown, foreign,
    malformed or turned-off id is dropped."""
    wanted: list[uuid.UUID] = []
    for raw in ids or []:
        value = as_uuid(raw)
        if value is not None and value not in wanted:
            wanted.append(value)
    if not wanted:
        return []
    rows = db.query(Skill).filter(Skill.user_id == user_id, Skill.id.in_(wanted), Skill.enabled.is_(True)).all()
    by_id = {row.id: row for row in rows}
    return [by_id[i] for i in wanted if i in by_id]


def skills_by_slugs(db: Session, user_id: uuid.UUID, slugs: Iterable[str]) -> list[Skill]:
    """The user's own skills with these slugs that are on, in the order asked (the router's picks)."""
    wanted = [s for s in dict.fromkeys(str(s).lower() for s in slugs or []) if s]
    if not wanted:
        return []
    rows = db.query(Skill).filter(Skill.user_id == user_id, Skill.slug.in_(wanted), Skill.enabled.is_(True)).all()
    by_slug = {row.slug: row for row in rows}
    return [by_slug[s] for s in wanted if s in by_slug]


def when_to_use(skill: Skill) -> str:
    """What the model reads to choose ``skill``: its "when to use", else the start of its instructions' first line
    (as Claude Code reads a skill without a description)."""
    if (skill.description or "").strip():
        return skill.description.strip()
    first = next((line.strip() for line in (skill.instructions or "").splitlines() if line.strip()), "")
    return first if len(first) <= WHEN_FALLBACK_MAX else first[: WHEN_FALLBACK_MAX - 1].rstrip() + "…"


def catalog(db: Session, user_id: uuid.UUID, kinds: tuple[str, ...] = SKILL_KINDS,
            post_defaults: bool = True) -> list[dict]:
    """The skills a model may choose from: every one of the user's that is on and used automatically
    (``auto_apply``), of ``kinds``, not attached by code (``always``), as ``{id, slug, name, kind, description[, parts]}`` — the "when to use" of
    :func:`when_to_use`, ``parts`` a default's reference parts (``{key, title, when}``) — the most recently used
    first; one query, so the id a pick resolves to is the row whose text the model read. The
    default Fix & Format is in it: a caller that runs it by itself leaves it out. ``post_defaults=False`` (a picture's or
    a clip's pick) leaves out every default general skill: each is a post text's recipe or format, so a
    user with none of their own has an empty catalog and no pick is called. A first read seeds the defaults."""
    ensure_seeded(db, user_id)
    query = db.query(Skill).filter(Skill.user_id == user_id, Skill.enabled.is_(True), Skill.auto_apply.is_(True),
                                   Skill.always.is_(False), Skill.kind.in_(kinds))
    if not post_defaults:
        query = query.filter(~(Skill.is_default.is_(True) & (Skill.kind == "general")))
    rows = (
        query
        .order_by(Skill.last_used_at.desc().nulls_last(), Skill.order, Skill.created_at)
        .limit(MAX_SKILLS_PER_USER)
        .all()
    )
    out = []
    for row in rows:
        entry = {"id": str(row.id), "slug": row.slug, "name": row.name, "kind": row.kind,
                 "description": when_to_use(row)}
        parts = parts_of(row.slug) if row.is_default else ()
        if parts:
            entry["parts"] = [{"key": p["key"], "title": p["title"], "when": p["when"]} for p in parts]
        out.append(entry)
    return out


def always_skills(db: Session, user_id: uuid.UUID, kinds: tuple[str, ...] = SKILL_KINDS) -> list[Skill]:
    """The user's skills that are on, used automatically (``auto_apply``) and attached by code to every piece
    of work of their kind (``always``: a general one to posts, images and videos alike), of ``kinds``, in their
    order — without the default Writing
    style, which is the post writers' own style rules (``post_guidelines.writer_rules``, :func:`writing_style`),
    never a picture's or a clip's."""
    return (
        db.query(Skill)
        .filter(Skill.user_id == user_id, Skill.enabled.is_(True), Skill.auto_apply.is_(True), Skill.always.is_(True),
                Skill.kind.in_(kinds), ~(Skill.is_default.is_(True) & (Skill.slug == WRITING_STYLE_SLUG)))
        .order_by(Skill.order, Skill.created_at)
        .all()
    )


def writing_style(db: Session, user_id: uuid.UUID) -> str | None:
    """The post writers' style rules for this user (``post_guidelines.writer_rules``' ``style``): None — the
    default Writing style on and as shipped; "" — turned off, not used automatically (its /slug then brings its
    text as a skill) or made a skill chosen by the model (not always); else their edited text."""
    row = (
        db.query(Skill)
        .filter(Skill.user_id == user_id, Skill.slug == WRITING_STYLE_SLUG, Skill.is_default.is_(True))
        .first()
    )
    if row is None:
        return None
    if not row.enabled or not row.auto_apply or not row.always or row.kind != "general":
        return ""
    return None if not row.customized else (row.instructions or "").strip()


def mark_used(db: Session, skill_ids: Iterable[uuid.UUID | str]) -> None:
    """Stamp the skills a turn applied as used now (the / menu and the catalog sort by it)."""
    ids = [i for i in (as_uuid(raw) for raw in skill_ids or []) if i is not None]
    if not ids:
        return
    db.query(Skill).filter(Skill.id.in_(ids)).update(
        {Skill.last_used_at: datetime.now(timezone.utc)}, synchronize_session=False
    )
    db.commit()
