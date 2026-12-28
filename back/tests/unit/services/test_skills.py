"""The skills service (`app.services.skills`): the defaults
(Fix & Format; the three source recipes; Viral post; Writing style)
are seeded once per defaults' version, a deleted default stays deleted, the cap and slug rules hold, every read is
the owner's own, and the catalog holds every skill that is on and not ``always`` (skills as in Claude Code).
A default is turned off, never deleted; a skill turned off applies nowhere. No "when to use"
reads the start of its instructions instead. A skill of the user's own on a default's slug moves to a
free slug."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.models.skill import Skill
from app.schemas.skill import CreateSkillRequest, UpdateSkillRequest
from app.services import skills as svc
from app.services.skill_defaults import DEFAULT_SKILLS
from tests.factories import make_user as _make_user


def make_user(db):
    """A user whose defaults are seeded, as the app's first read seeds them."""
    user = _make_user(db)
    svc.list_user_skills(db, user.id)
    return user

DEFAULT_SLUGS = [d["slug"] for d in DEFAULT_SKILLS]
DEFAULT = "fix-format"


def _slugs(catalog: list[dict]) -> list[str]:
    return [entry["slug"] for entry in catalog]


def _new(name="My skill", **kw) -> CreateSkillRequest:
    return CreateSkillRequest(name=name, description=kw.pop("description", "when it fits"),
                              instructions=kw.pop("instructions", "do this"), **kw)


def test_the_defaults_are_seeded_once_in_order(db):
    user = make_user(db)
    assert [s.slug for s in svc.list_user_skills(db, user.id)] == DEFAULT_SLUGS
    db.refresh(user)
    assert user.skills_seeded_at is not None

    assert [s.slug for s in svc.list_user_skills(db, user.id)] == DEFAULT_SLUGS
    assert db.query(Skill).filter(Skill.user_id == user.id).count() == len(DEFAULT_SKILLS)


def test_every_default_fits_the_schema():
    for default in DEFAULT_SKILLS:
        CreateSkillRequest(**default)
        assert default["kind"] in ("general", "image", "video")
        # The seed writes every default in one insert: one field past its column fails it for every user.
        for field in ("name", "slug", "description"):
            assert len(default[field]) <= Skill.__table__.c[field].type.length, (default["slug"], field)


def test_the_defaults_are_fix_and_format_writing_style_three_source_recipes_viral_post_and_create_character():
    """Fix & Format first, its instructions the formatter's built-in rules (one
    source). Writing style, the writers' style rules, attached to every post write (``always``).
    Post from my thoughts, YouTube link and link. Viral post; it names no number of posts. MEDIA
    12-07: Create character, an image skill that draws one 16:9 character sheet (``aspect``). The
    rest are chosen by their "when to use" (``always`` off). English for every interface language."""
    from app.agents.shared.post_guidelines import WRITING_STYLE_INSTRUCTIONS
    from app.services.post_format import POST_FORMAT_INSTRUCTIONS, POST_FORMAT_SLUG
    from app.services.skill_defaults import default_skills

    assert [(d["slug"], d["name"], d["kind"], d["always"]) for d in DEFAULT_SKILLS] == [
        (POST_FORMAT_SLUG, "Fix & Format", "general", False),
        ("writing-style", "Writing style", "general", True),
        ("post-from-thoughts", "Post from my thoughts", "general", False),
        ("post-from-youtube-link", "Post from YouTube link", "general", False),
        ("post-from-link", "Post from link", "general", False),
        ("viral-post", "Viral post", "general", False),
        ("create-character", "Create character", "image", False),
        ("create-location", "Create location", "image", False)]
    # The Video Director, the Higgsfield Expert skill adapted: a short body, its topics by part, the
    # models part made from the model cards (a card added is in it with no edit). Internal — no
    # user's skill, never in Settings; the agent's turn lists it from code.
    from app.services.skill_defaults import INTERNAL_SKILLS, internal_catalog, parts_of
    from app.services.videos import model_facts
    from app.services.videos.models import GENERATORS
    assert [s["slug"] for s in INTERNAL_SKILLS] == ["video-director"]
    assert [c["id"] for c in internal_catalog()] == ["internal:video-director"]
    director = parts_of("video-director")
    assert [p["key"] for p in director] == [
        "models", *model_facts.families(GENERATORS.values()), "images", "characters", "video-prompts", "fixes",
        "whole-video", "scripts"]
    assert all(m.label in director[0]["text"] for m in GENERATORS.values())
    assert "prompt_as_is" in INTERNAL_SKILLS[0]["instructions"]
    from app.services.skill_defaults import aspect_of
    assert aspect_of("create-character") == "16:9" and aspect_of("viral-post") is None
    assert aspect_of("create-location") == "16:9"  # The same place from the angles its shots need
    assert "16:9" in DEFAULT_SKILLS[6]["instructions"]  # the chat's agent reads the shape from the text
    assert "16:9" in DEFAULT_SKILLS[7]["instructions"] and "2x2" in DEFAULT_SKILLS[7]["instructions"]
    assert "one view" in DEFAULT_SKILLS[7]["instructions"]  # A backdrop needs one, a room four
    assert all(d["instructions"].startswith("Write 3 posts") for d in DEFAULT_SKILLS[2:5])
    viral = DEFAULT_SKILLS[5]["instructions"]
    assert not any(ch.isdigit() for ch in viral) and "a post" not in viral.lower()  # no count to quote
    assert DEFAULT_SKILLS[0]["instructions"] == POST_FORMAT_INSTRUCTIONS
    assert DEFAULT_SKILLS[1]["instructions"] == WRITING_STYLE_INSTRUCTIONS
    assert default_skills() is DEFAULT_SKILLS


def test_a_deleted_default_never_returns(db):
    """One gone (deleted before defaults were kept) is not seeded again."""
    user = make_user(db)
    db.delete(svc.get_user_skill(db, user.id, DEFAULT))
    db.commit()

    assert [s.slug for s in svc.list_user_skills(db, user.id)] == DEFAULT_SLUGS[1:]


def test_create_derives_a_free_slug_and_goes_last(db):
    user = make_user(db)
    first = svc.create_skill(db, user.id, _new("Café Launch Post!"))
    assert first.slug == "cafe-launch-post"
    second = svc.create_skill(db, user.id, _new("Cafe launch post"))
    assert second.slug == "cafe-launch-post-2"
    assert svc.create_skill(db, user.id, _new("Хук")).slug == "khuk"
    assert [s.id for s in svc.list_user_skills(db, user.id)][-3:-1] == [first.id, second.id]


def test_slugify_romanizes_cyrillic_and_falls_back_to_a_short_id():
    assert svc.slugify("Привіт світ") == "pryvit-svit"
    assert svc.slugify("М'ята, Їжак і Ґанок") == "myata-yizhak-i-ganok"
    assert svc.slugify("Съешь ещё этих булок") == "sesh-eshchyo-etykh-bulok"
    assert svc.slugify("Hook first!") == "hook-first"
    for name in ("你好", "!!!"):
        slug = svc.slugify(name)
        assert slug.startswith("skill-") and len(slug) == len("skill-") + 6
    assert svc.slugify("你好") != svc.slugify("你好")


def test_a_derived_slug_that_loses_a_race_is_recomputed(db, monkeypatch):
    user = make_user(db)
    svc.create_skill(db, user.id, _new("Launch post"))
    # The first look misses the slug another request already wrote.
    real_free_slug, calls = svc._free_slug, []

    def stale_once(db_, user_id, base):
        calls.append(base)
        return base if len(calls) == 1 else real_free_slug(db_, user_id, base)

    monkeypatch.setattr(svc, "_free_slug", stale_once)
    second = svc.create_skill(db, user.id, _new("Launch post"))
    assert second.slug == "launch-post-2"
    assert len(calls) == 2


def test_a_given_slug_the_user_has_is_refused(db):
    user = make_user(db)
    with pytest.raises(svc.SkillSlugTaken):
        svc.create_skill(db, user.id, _new(slug="/Fix-Format"))

    mine = svc.create_skill(db, user.id, _new(slug="mine"))
    other = svc.create_skill(db, user.id, _new(slug="other"))
    with pytest.raises(svc.SkillSlugTaken):
        svc.update_skill(db, user.id, mine.id, UpdateSkillRequest(slug=other.slug))
    # Its own slug again is no conflict.
    assert svc.update_skill(db, user.id, mine.id, UpdateSkillRequest(slug="mine")).slug == "mine"


def test_a_slug_that_is_not_kebab_case_is_rejected():
    with pytest.raises(ValueError):
        _new(slug="Hook first")
    with pytest.raises(ValueError):
        _new(slug="hook--first")


def test_the_cap_holds(db, monkeypatch):
    user = make_user(db)
    monkeypatch.setattr(svc, "MAX_SKILLS_PER_USER", len(DEFAULT_SKILLS) + 1)
    svc.create_skill(db, user.id, _new())
    with pytest.raises(svc.SkillLimitReached):
        svc.create_skill(db, user.id, _new("Another"))


def test_update_changes_only_what_is_given(db):
    user = make_user(db)
    skill = svc.create_skill(db, user.id, _new(kind="image"))
    updated = svc.update_skill(db, user.id, skill.id, UpdateSkillRequest(always=True, name=None))
    assert (updated.always, updated.name, updated.kind) == (True, "My skill", "image")


def test_another_users_skill_is_never_read_or_changed(db):
    owner, stranger = make_user(db), make_user(db)
    skill = svc.create_skill(db, owner.id, _new(slug="private-one"))

    assert svc.get_user_skill(db, stranger.id, skill.id) is None
    assert svc.get_user_skill(db, stranger.id, "private-one") is None
    assert svc.update_skill(db, stranger.id, skill.id, UpdateSkillRequest(name="x")) is None
    assert svc.delete_skill(db, stranger.id, skill.id) is False
    assert svc.resolve_skills(db, stranger.id, [skill.id]) == []
    assert svc.get_user_skill(db, owner.id, "/PRIVATE-ONE").id == skill.id


def test_resolve_keeps_the_order_asked_and_drops_unknown_ids(db):
    user = make_user(db)
    a, b = svc.create_skill(db, user.id, _new("A")), svc.create_skill(db, user.id, _new("B"))
    got = svc.resolve_skills(db, user.id, [str(b.id), "not-a-uuid", uuid.uuid4(), a.id, b.id])
    assert [s.id for s in got] == [b.id, a.id]


def test_catalog_holds_every_skill_that_is_on_of_the_kinds_asked(db):
    """As in Claude Code, every skill that is on is offered by its name and "when to use" —
    the defaults once chosen only by a chip or a typed /slug too; one turned off, or ``always`` (attached by code),
    is not."""
    from app.agents.shared.turn_skills import APPLIED_KINDS, ROUTER_KINDS
    from app.services.videos.skills import VIDEO_KINDS

    user = make_user(db)
    svc.create_skill(db, user.id, _new(slug="video-one", kind="video"))
    svc.create_skill(db, user.id, _new(slug="image-one", kind="image"))
    svc.create_skill(db, user.id, _new(slug="always-one", always=True))
    svc.create_skill(db, user.id, _new(slug="off-one", enabled=False))
    used = svc.create_skill(db, user.id, _new("Used recently", slug="used-recently", description="recent"))
    svc.mark_used(db, [used.id])

    chat = svc.catalog(db, user.id, kinds=APPLIED_KINDS)  # a chat turn's: video skills apply there too
    assert chat[0] == {"id": str(used.id), "slug": "used-recently", "name": "Used recently", "kind": "general",
                       "description": "recent"}
    assert {"video-one", "image-one"} <= set(_slugs(chat))
    assert "always-one" not in _slugs(chat) and "off-one" not in _slugs(chat)
    shown = {d["slug"] for d in DEFAULT_SKILLS if not d["always"]}
    assert shown <= set(_slugs(chat)) and "writing-style" not in _slugs(chat)
    router = _slugs(svc.catalog(db, user.id, kinds=ROUTER_KINDS))  # the old graph's intent router
    assert "image-one" in router and "video-one" not in router
    video = _slugs(svc.catalog(db, user.id, kinds=VIDEO_KINDS))  # an AI video's
    assert "video-one" in video and "image-one" not in video and "used-recently" in video
    assert "video-one" in _slugs(svc.catalog(db, user.id))  # SKILL_KINDS: every kind


def test_catalog_is_most_recently_used_first_then_in_order(db):
    user = make_user(db)
    for slug in ("first", "second", "third"):
        svc.create_skill(db, user.id, _new(slug=slug))
    now = datetime.now(timezone.utc)
    for hours, slug in enumerate(["third", "second"]):
        db.query(Skill).filter(Skill.user_id == user.id, Skill.slug == slug).update(
            {Skill.last_used_at: now - timedelta(hours=hours)}
        )
    db.commit()

    shown = [d["slug"] for d in DEFAULT_SKILLS if not d["always"]]
    assert _slugs(svc.catalog(db, user.id)) == ["third", "second", *shown, "first"]


def test_an_empty_when_to_use_reads_the_start_of_the_instructions(db):
    """No "when to use" no longer keeps a skill out (it was "never auto"): the model reads the
    start of its instructions' first line instead, as Claude Code reads a skill with no description."""
    user = make_user(db)
    bare = svc.create_skill(db, user.id, CreateSkillRequest(name="Bare", instructions="\n  Do the bare thing.\nMore."))
    assert (bare.description, bare.always) == ("", False)
    long = svc.create_skill(db, user.id, CreateSkillRequest(name="Long", instructions="x" * 400))
    entries = {entry["slug"]: entry for entry in svc.catalog(db, user.id)}
    assert entries["bare"]["description"] == "Do the bare thing."
    assert len(entries["long"]["description"]) == svc.WHEN_FALLBACK_MAX and entries["long"]["description"][-1] == "…"
    described = svc.update_skill(db, user.id, bare.id, UpdateSkillRequest(description="When it is bare"))
    assert svc.when_to_use(described) == "When it is bare"
    emptied = svc.update_skill(db, user.id, described.id, UpdateSkillRequest(description="  "))
    assert svc.when_to_use(emptied) == "Do the bare thing."  # emptied again: still offered, by its text
    assert "bare" in _slugs(svc.catalog(db, user.id))


def test_mark_used_stamps_last_used_at(db):
    user = make_user(db)
    skill = svc.get_user_skill(db, user.id, DEFAULT)
    assert skill.last_used_at is None
    svc.mark_used(db, [skill.id, "junk"])
    db.refresh(skill)
    assert skill.last_used_at is not None


def test_any_first_read_seeds_around_the_users_own_skills(db):
    """Every reader seeds (the app, MCP, the public API, a turn's catalog); a
    skill of the user's own on the default's slug keeps its row and id on a free slug."""
    other = _make_user(db)
    assert _slugs(svc.catalog(db, other.id)) == [d["slug"] for d in DEFAULT_SKILLS if not d["always"]]
    user = _make_user(db)
    mine = svc.create_skill(db, user.id, _new("Mine", slug=DEFAULT))
    taken = svc.create_skill(db, user.id, _new("Taken", slug=f"{DEFAULT}-2"))
    db.refresh(user)
    assert user.skills_seeded_at is None

    seeded = svc.list_user_skills(db, user.id)
    assert [(s.id, s.slug, s.is_default) for s in seeded[:3]] == [
        (mine.id, f"{DEFAULT}-3", False), (taken.id, f"{DEFAULT}-2", False), (seeded[2].id, DEFAULT, True)]
    assert [(s.slug, s.is_default, s.always, s.customized) for s in seeded[3:]] == [
        (d["slug"], True, d["always"], False) for d in DEFAULT_SKILLS[1:]]
    assert (seeded[0].name, seeded[0].instructions) == ("Mine", "do this")
    assert seeded[2].name == "Fix & Format"
    assert [s.order for s in seeded] == list(range(len(seeded)))


def test_the_defaults_fill_only_the_room_under_the_cap(db, monkeypatch):
    user = _make_user(db)
    monkeypatch.setattr(svc, "MAX_SKILLS_PER_USER", 2)
    monkeypatch.setattr(svc, "default_skills", lambda: DEFAULT_SKILLS[:1])
    svc.create_skill(db, user.id, _new("Mine"))
    mine_too = svc.create_skill(db, user.id, _new("Mine too"))
    assert [s.is_default for s in svc.list_user_skills(db, user.id)] == [False, False]
    db.refresh(user)
    assert user.skill_defaults_version is None  # not given up: no room yet (the version stays unmarked)
    # Room again (one deleted): the next read adds the default and marks the copy.
    svc.delete_skill(db, user.id, mine_too.id)
    assert [(s.slug, s.is_default) for s in svc.list_user_skills(db, user.id)] == [
        ("mine", False), (DEFAULT, True)]
    db.refresh(user)
    assert user.skills_seeded_at is not None and user.skill_defaults_version is not None
    assert len(svc.list_user_skills(db, user.id)) == 2

    other = _make_user(db)
    svc.create_skill(db, other.id, _new("Mine"))
    assert [s.is_default for s in svc.list_user_skills(db, other.id)] == [False, True]


def test_a_default_under_its_old_slug_is_the_same_skill_never_a_second(db):
    """A user whose copy was seeded as post-format and whose seeding is not marked done
    gets the other defaults and no second formatter; a user's own skill on either slug is no default copy."""
    user = _make_user(db)
    old = Skill(id=uuid.uuid4(), user_id=user.id, name="Post format", slug="post-format", description="d",
                instructions="Edited rules.", kind="general", is_default=True, enabled=True, order=0)
    db.add(old)
    db.commit()
    listed = svc.list_user_skills(db, user.id)
    assert [s.slug for s in listed] == ["post-format", *DEFAULT_SLUGS[1:]]
    assert (listed[0].id, listed[0].name, listed[0].instructions) == (old.id, "Post format", "Edited rules.")

    other = _make_user(db)
    mine = svc.create_skill(db, other.id, _new("Mine", slug="post-format"))
    assert [(s.slug, s.is_default) for s in svc.list_user_skills(db, other.id)[:2]] == [
        ("post-format", False), (DEFAULT, True)]
    assert db.get(Skill, mine.id).slug == "post-format"


def test_an_edited_youtube_default_under_its_old_slug_gets_no_second_copy(db):
    """An edited copy stays on /post-from-youtube; its user, not marked seeded
    (the cap), gets the other defaults only. A user's own skill on the old slug is no default copy."""
    user = _make_user(db)
    old = Skill(id=uuid.uuid4(), user_id=user.id, name="Mine now", slug="post-from-youtube", description="d",
                instructions="Edited.", kind="general", is_default=True, enabled=True, order=0)
    db.add(old)
    db.commit()
    listed = svc.list_user_skills(db, user.id)
    assert [s.slug for s in listed] == [
        "post-from-youtube", *(s for s in DEFAULT_SLUGS if s != "post-from-youtube-link")]
    assert (listed[0].id, listed[0].instructions) == (old.id, "Edited.")
    db.refresh(user)
    assert user.skills_seeded_at is not None

    other = _make_user(db)
    svc.create_skill(db, other.id, _new("Mine", slug="post-from-youtube"))
    assert [s.slug for s in svc.list_user_skills(db, other.id)] == ["post-from-youtube", *DEFAULT_SLUGS]


def test_a_read_that_saw_no_marker_never_seeds_again(db, monkeypatch):
    """Two first reads at once: the waiter's stale look finds no marker, but the claim
    (a conditional update) finds it set, so a default deleted meanwhile stays deleted."""
    user = make_user(db)
    db.delete(svc.get_user_skill(db, user.id, DEFAULT))  # gone as a row: never through the service
    db.commit()

    real_query = db.query

    looked = []

    def stale_marker(*entities, **kw):
        query = real_query(*entities, **kw)
        if entities and entities[0] is svc.User.skills_seeded_at:  # the look before the claim (+ version)
            looked.append(entities)
            query.first = lambda: None
        return query

    monkeypatch.setattr(db, "query", stale_marker)
    svc.ensure_seeded(db, user.id)
    monkeypatch.undo()
    assert looked  # the stale look was taken
    assert svc.get_user_skill(db, user.id, DEFAULT) is None
    assert db.query(Skill).filter(Skill.user_id == user.id).count() == len(DEFAULT_SKILLS) - 1


def test_a_slug_never_takes_an_ids_shape(db):
    some_id = uuid.uuid4()
    for shaped in (str(some_id), some_id.hex):
        with pytest.raises(ValueError):
            _new(slug=shaped)
        with pytest.raises(ValueError):
            UpdateSkillRequest(slug=shaped)
    user = make_user(db)
    derived = svc.create_skill(db, user.id, _new(str(some_id)))
    assert derived.slug == f"skill-{some_id}"
    assert svc.get_user_skill(db, user.id, derived.slug).id == derived.id


def test_a_position_is_bounded_so_an_append_stays_an_integer(db):
    from app.schemas.skill import SKILL_ORDER_MAX

    with pytest.raises(ValueError):
        UpdateSkillRequest(order=2147483647)
    with pytest.raises(ValueError):
        UpdateSkillRequest(order=-1)
    user = make_user(db)
    top = svc.create_skill(db, user.id, _new("Top"))
    svc.update_skill(db, user.id, top.id, UpdateSkillRequest(order=SKILL_ORDER_MAX))
    assert svc.create_skill(db, user.id, _new("Next")).order == SKILL_ORDER_MAX


def test_a_suffixed_slug_never_takes_an_ids_shape(db):
    """R2-20: "<31 hex>-2" parses as a UUID; the final slug is checked."""
    from app.schemas.skill import is_uuid_shaped

    user = make_user(db)
    name = "a" * 31
    first = svc.create_skill(db, user.id, _new(name))
    second = svc.create_skill(db, user.id, _new(name))
    assert first.slug == name
    assert not is_uuid_shaped(second.slug)
    assert svc.get_user_skill(db, user.id, second.slug).id == second.id


def test_seeded_defaults_and_creates_share_one_append_rule(db):
    """R2-21: an unseeded user's row at the top order; the defaults seed
    capped at it, and a later create still lands after every default."""
    from app.schemas.skill import SKILL_ORDER_MAX

    user = _make_user(db)
    top = svc.create_skill(db, user.id, _new("Top"))
    svc.update_skill(db, user.id, top.id, UpdateSkillRequest(order=SKILL_ORDER_MAX))
    seeded = svc.list_user_skills(db, user.id)
    assert all(s.order <= SKILL_ORDER_MAX for s in seeded)
    # Every row here sits at the top order, so the list breaks the tie by created_at. A
    # request is its own transaction on the server; the test's one transaction gives every
    # row the same now(), so the earlier rows get the earlier time they would have had.
    db.query(Skill).filter(Skill.user_id == user.id).update(
        {Skill.created_at: datetime.now(timezone.utc) - timedelta(minutes=1)}, synchronize_session=False)
    db.commit()
    fresh = svc.create_skill(db, user.id, _new("After defaults"))
    assert (fresh.order, svc.list_user_skills(db, user.id)[-1].id) == (SKILL_ORDER_MAX, fresh.id)


def test_a_rename_claiming_a_default_slug_mid_seed_is_skipped(db, monkeypatch):
    """R2-22: a concurrent rename wrote a default's slug after the seed read
    its slugs; the seed skips that default instead of raising a unique error."""
    user = _make_user(db)
    mine = svc.create_skill(db, user.id, _new("Mine"))
    svc.update_skill(db, user.id, mine.id, UpdateSkillRequest(slug=DEFAULT))

    real_query = db.query

    def stale_slugs(*entities, **kw):
        query = real_query(*entities, **kw)
        # By identity: ``==`` against a mapped class (the sync's ``query(Skill)``) builds SQL, not a bool.
        wanted = (Skill.id, Skill.slug, Skill.order, Skill.is_default)
        if len(entities) == len(wanted) and all(a is b for a, b in zip(entities, wanted)):
            query.all = lambda: [(mine.id, "my-skill", 0, False)]
        return query

    monkeypatch.setattr(db, "query", stale_slugs)
    svc.ensure_seeded(db, user.id)
    monkeypatch.undo()
    listed = svc.list_user_skills(db, user.id)
    assert [(s.id, s.slug, s.is_default) for s in listed][0] == (mine.id, DEFAULT, False)
    assert [(s.slug, s.is_default) for s in listed[1:]] == [(slug, True) for slug in DEFAULT_SLUGS[1:]]


# ───: defaults, on/off, an empty "when to use" ───────────────────
def test_the_seeded_defaults_are_marked_default_and_refuse_a_delete(db):
    user = make_user(db)
    listed = svc.list_user_skills(db, user.id)
    assert all(s.is_default and s.enabled for s in listed)
    default = svc.get_user_skill(db, user.id, DEFAULT)
    with pytest.raises(svc.SkillIsDefault):
        svc.delete_skill(db, user.id, default.id)
    assert svc.get_user_skill(db, user.id, DEFAULT) is not None
    # Its own skill deletes as before; a create is never a default.
    mine = svc.create_skill(db, user.id, _new("Mine"))
    assert mine.is_default is False and mine.enabled is True
    assert svc.delete_skill(db, user.id, mine.id) is True


def test_a_defaults_command_is_fixed(db):
    """The formatter finds the user's Post format by its slug, so
    a new slug on a default is refused; its other fields and its own slug again save."""
    user = make_user(db)
    default = svc.get_user_skill(db, user.id, DEFAULT)
    with pytest.raises(svc.SkillSlugFixed):
        svc.update_skill(db, user.id, default.id, UpdateSkillRequest(slug="my-format"))
    db.refresh(default)
    assert (default.slug, default.is_default) == (DEFAULT, True)
    saved = svc.update_skill(db, user.id, default.id, UpdateSkillRequest(slug=DEFAULT, instructions="Add emoji."))
    assert (saved.slug, saved.instructions) == (DEFAULT, "Add emoji.")
    # A skill of the user's own still renames freely.
    mine = svc.create_skill(db, user.id, _new("Mine"))
    assert svc.update_skill(db, user.id, mine.id, UpdateSkillRequest(slug="renamed")).slug == "renamed"


def test_a_skill_turned_off_applies_nowhere(db):
    user = make_user(db)
    hook = svc.get_user_skill(db, user.id, DEFAULT)
    mine = svc.create_skill(db, user.id, _new("Mine", slug="mine"))
    off = svc.update_skill(db, user.id, hook.id, UpdateSkillRequest(enabled=False))
    assert off.enabled is False

    assert [s.id for s in svc.resolve_skills(db, user.id, [hook.id, mine.id])] == [mine.id]
    assert [s.slug for s in svc.skills_by_slugs(db, user.id, [DEFAULT, "mine"])] == ["mine"]
    assert DEFAULT not in _slugs(svc.catalog(db, user.id))
    # Still listed and found by its command (Settings, MCP's list).
    assert DEFAULT in [s.slug for s in svc.list_user_skills(db, user.id)]
    assert svc.get_user_skill(db, user.id, DEFAULT).id == hook.id

    svc.update_skill(db, user.id, hook.id, UpdateSkillRequest(enabled=True))
    assert [s.id for s in svc.resolve_skills(db, user.id, [hook.id])] == [hook.id]
    assert DEFAULT in _slugs(svc.catalog(db, user.id))


def test_a_duplicates_name_derives_a_free_command(db):
    """Settings' Duplicate creates "<name> Copy" with no command: the server derives one."""
    user = make_user(db)
    hook = svc.get_user_skill(db, user.id, DEFAULT)
    copy = svc.create_skill(db, user.id, CreateSkillRequest(
        name=f"{hook.name} Copy", description=hook.description, instructions=hook.instructions,
        kind=hook.kind, always=hook.always))
    assert (copy.slug, copy.is_default, copy.enabled) == ("fix-format-copy", False, True)
    again = svc.create_skill(db, user.id, CreateSkillRequest(
        name=f"{hook.name} Copy", description=hook.description, instructions=hook.instructions))
    assert again.slug == "fix-format-copy-2"
