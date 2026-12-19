"""(skills work like Claude Code).

Every skill that is on and not ``always`` is in the catalog the model chooses from; the defaults follow the code
while the user has not edited them (``customized``), once per defaults' version, and a new default reaches every
user; the default Writing style is the writers' style rules (None as shipped, "" off, text edited); Fix & Format
off fixes alone; a long default's parts load by topic in the chat (``use_skill`` with ``part``) and in an AI
video's pick (``slug/part``)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.agents.graph.agent_v2.tools import use_skill
from app.agents.shared import post_guidelines, turn_skills
from app.agents.shared.constants import TURN_RECORD_KEY
from app.models.skill import Skill
from app.schemas.skill import CreateSkillRequest, UpdateSkillRequest
from app.services import post_format, skill_defaults
from app.services import skills as svc
from app.services.skill_defaults import DEFAULT_SKILLS, FORMER_DEFAULTS, default_by_slug, defaults_version
from app.services.videos import skills as video_skills
from tests.factories import make_user

PARTS = (
    {"key": "hooks", "title": "Hooks", "when": "the opening line matters", "text": "HOOK PART TEXT"},
    {"key": "proof", "title": "Proof", "when": "the claim needs backing", "text": "PROOF PART TEXT"},
)


def _seeded(db):
    user = make_user(db)
    svc.list_user_skills(db, user.id)
    return user


def _patch(monkeypatch, slug: str, **changes) -> dict:
    """The default on ``slug`` with ``changes``, for this test (the defaults' version moves with it)."""
    now = list(skill_defaults.DEFAULT_SKILLS)
    at = next(i for i, d in enumerate(now) if d["slug"] == slug)
    now[at] = {**now[at], **changes}
    monkeypatch.setattr(skill_defaults, "DEFAULT_SKILLS", now)
    return now[at]


def _listed(db, user) -> dict[str, Skill]:
    return {s.slug: s for s in svc.list_user_skills(db, user.id)}


# --- the catalog ----------------------------------------------------------------------------------- #
def test_the_catalog_holds_every_skill_that_is_on_and_no_off_or_always_one(db):
    user = _seeded(db)
    svc.create_skill(db, user.id, CreateSkillRequest(name="Mine", instructions="Do mine."))
    svc.create_skill(db, user.id, CreateSkillRequest(name="Stuck", instructions="Do it.", always=True))
    off = svc.get_user_skill(db, user.id, "post-from-thoughts")
    svc.update_skill(db, user.id, off.id, UpdateSkillRequest(enabled=False))

    slugs = [entry["slug"] for entry in svc.catalog(db, user.id)]

    # The recipes are used automatically as every default is, so offered like the rest.
    assert {"post-from-youtube-link", "post-from-link", "viral-post", "fix-format", "mine"} <= set(slugs)
    assert "post-from-thoughts" not in slugs  # off
    assert "writing-style" not in slugs and "stuck" not in slugs  # always: attached by code, never chosen
    assert all({"id", "slug", "name", "kind", "description"} <= set(e) for e in svc.catalog(db, user.id))


def test_a_default_with_parts_lists_their_topics_and_no_text(db, monkeypatch):
    _patch(monkeypatch, "viral-post", parts=PARTS)
    user = _seeded(db)
    viral = next(e for e in svc.catalog(db, user.id) if e["slug"] == "viral-post")
    assert viral["parts"] == [{"key": p["key"], "title": p["title"], "when": p["when"]} for p in PARTS]
    block = turn_skills.catalog_block({turn_skills.SKILL_CATALOG_KEY: [viral]})
    assert "Parts: hooks, proof." in block and "HOOK PART TEXT" not in block


# --- the defaults follow the code -------------------------------------------------------------------- #
def test_an_unedited_default_takes_the_codes_new_text_and_an_edited_one_keeps_the_users(db, monkeypatch):
    user = _seeded(db)
    rows = _listed(db, user)
    edited = svc.update_skill(db, user.id, rows["post-from-link"].id, UpdateSkillRequest(instructions="My rules."))
    off = svc.update_skill(db, user.id, rows["post-from-thoughts"].id, UpdateSkillRequest(enabled=False))
    assert (edited.customized, off.customized) == (True, False)

    _patch(monkeypatch, "viral-post", instructions="New viral rules.", description="New when.")
    _patch(monkeypatch, "post-from-link", instructions="New link rules.")
    _patch(monkeypatch, "post-from-thoughts", name="Post from notes")

    rows = _listed(db, user)
    assert (rows["viral-post"].instructions, rows["viral-post"].description) == ("New viral rules.", "New when.")
    assert not rows["viral-post"].customized
    assert (rows["post-from-link"].instructions, rows["post-from-link"].customized) == ("My rules.", True)
    assert (rows["post-from-thoughts"].name, rows["post-from-thoughts"].enabled) == ("Post from notes", False)
    db.refresh(user)
    assert user.skill_defaults_version == defaults_version()
    before = {slug: (r.id, r.instructions) for slug, r in rows.items()}
    assert {slug: (r.id, r.instructions) for slug, r in _listed(db, user).items()} == before  # once per version


def test_a_first_sync_keeps_a_default_edited_before_customized_existed(db):
    """A user seeded by an older release (``skill_defaults_version`` never set): a default row carrying none of the
    texts its default shipped with was edited, so it is marked customized and kept; one carrying a former text is
    untouched and comes to the code's text."""
    user = make_user(db)
    viral, link = default_by_slug("viral-post"), default_by_slug("post-from-link")
    former = FORMER_DEFAULTS["post-from-link"][0][1]
    mine = Skill(id=uuid.uuid4(), user_id=user.id, slug="viral-post", name=viral["name"], kind="general",
                 description=viral["description"], instructions="Edited by the user.", is_default=True, order=0)
    old = Skill(id=uuid.uuid4(), user_id=user.id, slug="post-from-link", name=former.name, kind="general",
                description=former.description, instructions=former.instructions, is_default=True, order=1)
    db.add_all([mine, old])
    user.skills_seeded_at = datetime.now(timezone.utc)
    db.commit()

    rows = _listed(db, user)

    assert (rows["viral-post"].id, rows["viral-post"].instructions, rows["viral-post"].customized) == (
        mine.id, "Edited by the user.", True)
    assert (rows["post-from-link"].id, rows["post-from-link"].description, rows["post-from-link"].instructions,
            rows["post-from-link"].customized) == (old.id, link["description"], link["instructions"], False)
    assert set(rows) == {d["slug"] for d in DEFAULT_SKILLS}  # the missing ones added after them


def test_a_new_default_reaches_a_user_seeded_before_it(db, monkeypatch):
    user = _seeded(db)
    last = max(s.order for s in svc.list_user_skills(db, user.id))
    new = {"name": "Brand voice", "slug": "brand-voice", "kind": "general", "description": "Use for brand posts.",
           "instructions": "Write as the brand.", "always": False}
    monkeypatch.setattr(skill_defaults, "DEFAULT_SKILLS", [*DEFAULT_SKILLS, new])

    listed = svc.list_user_skills(db, user.id)

    assert [s.slug for s in listed] == [*(d["slug"] for d in DEFAULT_SKILLS), "brand-voice"]
    added = listed[-1]
    assert (added.is_default, added.enabled, added.customized, added.order, added.instructions) == (
        True, True, False, last + 1, "Write as the brand.")


# --- customized ------------------------------------------------------------------------------------- #
def test_an_edit_marks_a_default_customized_and_its_codes_text_again_unmarks_it(db):
    user = _seeded(db)
    row = svc.get_user_skill(db, user.id, "viral-post")
    shipped = default_by_slug("viral-post")

    assert svc.update_skill(db, user.id, row.id, UpdateSkillRequest(instructions="Mine.")).customized is True
    back = svc.update_skill(db, user.id, row.id, UpdateSkillRequest(instructions=shipped["instructions"]))
    assert back.customized is False
    assert svc.update_skill(db, user.id, row.id, UpdateSkillRequest(enabled=False)).customized is False  # on/off
    assert svc.update_skill(db, user.id, row.id, UpdateSkillRequest(always=True)).customized is True
    assert svc.update_skill(db, user.id, row.id, UpdateSkillRequest(always=False)).customized is False
    own = svc.create_skill(db, user.id, CreateSkillRequest(name="Own", instructions="Do."))
    assert svc.update_skill(db, user.id, own.id, UpdateSkillRequest(instructions="Other.")).customized is False


# --- Writing style ---------------------------------------------------------------------------------- #
def test_writing_style_is_none_as_shipped_empty_off_and_the_users_text_edited(db):
    assert svc.writing_style(db, make_user(db).id) is None  # no row: the default rules

    user = _seeded(db)
    row = svc.get_user_skill(db, user.id, "writing-style")
    assert (row.always, svc.writing_style(db, user.id)) == (True, None)
    svc.update_skill(db, user.id, row.id, UpdateSkillRequest(enabled=False))
    assert svc.writing_style(db, user.id) == ""
    svc.update_skill(db, user.id, row.id, UpdateSkillRequest(enabled=True, instructions="  Short lines only.  "))
    assert svc.writing_style(db, user.id) == "Short lines only."
    svc.update_skill(db, user.id, row.id, UpdateSkillRequest(always=False))  # made a chosen skill
    assert svc.writing_style(db, user.id) == ""


@pytest.mark.parametrize("kind", list(post_guidelines.WRITER_RULES))
def test_writer_rules_are_byte_identical_as_shipped_and_lose_only_the_style_when_off(kind):
    shipped = post_guidelines.WRITER_RULES[kind]
    assert post_guidelines.writer_rules(kind) == post_guidelines.writer_rules(kind, None) == shipped
    off = post_guidelines.writer_rules(kind, "")
    for style in ("em dash", "→", "Emoji and hashtags", "Stock frames"):
        assert style not in off, style
    assert "No markdown" in off
    assert ("Never invent" in off) == ("Never invent" in shipped)  # the facts stay whatever is turned off
    edited = post_guidelines.writer_rules(kind, "Use emoji freely.")
    assert "Use emoji freely." in edited and "No markdown" in edited


# --- Fix & Format off -------------------------------------------------------------------------------- #
def test_fix_and_format_off_fixes_alone(db):
    assert post_format.user_format(db, make_user(db)).rules == post_format.POST_FORMAT_INSTRUCTIONS  # no row
    user = _seeded(db)
    assert post_format.user_format(db, user).rules == post_format.POST_FORMAT_INSTRUCTIONS
    row = svc.get_user_skill(db, user.id, "fix-format")
    svc.update_skill(db, user.id, row.id, UpdateSkillRequest(enabled=False))
    off = post_format.user_format(db, user)
    assert (off.rules, off.skill) == (post_format.FIX_ONLY_INSTRUCTIONS, None)


# --- parts in the chat -------------------------------------------------------------------------------- #
@pytest.fixture
def _no_stamp(monkeypatch):
    """``last_used_at`` is stamped from a thread the tool never awaits: the tests' one connection has no second user."""
    monkeypatch.setattr(turn_skills, "_stamp_used", lambda ids: None)


def _turn(db, user, message="write a viral post") -> dict:
    from app.schemas.session import SendMessageRequest
    from app.services.sessions.turn_skills import turn_skills_delta

    delta = turn_skills_delta(db, user, SimpleNamespace(state={}), SendMessageRequest(message=message))
    return {"_user_id": str(user.id), "_turn_message": message, TURN_RECORD_KEY: {"task_id": "t1"}, **delta}


async def test_use_skill_with_a_part_joins_its_text_and_an_unknown_part_is_no_part(db, monkeypatch, _no_stamp):
    _patch(monkeypatch, "viral-post", parts=PARTS)
    user = _seeded(db)
    state = _turn(db, user)

    outcome, entry = await turn_skills.take_skill(state, "viral-post", "hooks")
    assert outcome == "taken" and entry["part_read"]["text"] == "HOOK PART TEXT"
    [active] = turn_skills.active_skills(state)
    assert active["parts"] == ["hooks"] and "HOOK PART TEXT" in active["instructions"]
    assert "PROOF PART TEXT" not in active["instructions"]
    assert "HOOK PART TEXT" in turn_skills.writer_skills_section(state)  # a writer of the turn reads it too

    assert await turn_skills.take_skill(state, "viral-post", "nope") == ("no_part", None)
    out = await use_skill(SimpleNamespace(state=state), "viral-post", part="nope")
    assert (out["success"], out["error"]) == (False, "skill_no_part")
    read = await use_skill(SimpleNamespace(state=state), "viral-post", part="proof")
    assert read["success"] and read["part"] == "proof" and "PROOF PART TEXT" in read["instructions"]
    [active] = turn_skills.active_skills(state)
    assert active["parts"] == ["hooks", "proof"] and active["instructions"].count("HOOK PART TEXT") == 1


# --- parts in an AI video's pick ---------------------------------------------------------------------- #
def test_the_video_pick_reads_slug_slash_part_names_into_its_parts(monkeypatch):
    seen = []

    async def ask(text, *_):
        seen.append(text)
        return SimpleNamespace(content={"skill_names": ["Cinematic/Lighting", "plain", "made-up/x", "other/unknown"]},
                               cost_usd=0.0004)

    monkeypatch.setattr(video_skills, "_ask", ask)
    skills = [
        {"slug": "cinematic", "description": "Calm cinematic clips.",
         "parts": [{"key": "lighting", "title": "Lighting", "when": "light matters"},
                   {"key": "moves", "title": "Moves", "when": "camera moves"}]},
        {"slug": "plain", "description": "Plain clips."},
        {"slug": "other", "description": "Other clips.", "parts": [{"key": "k", "title": "K", "when": "k"}]},
    ]

    picked = video_skills.pick("a calm clip of a desk", skills, room=5)

    assert picked.slugs == ["cinematic", "plain"]  # a part named takes its skill; an unknown name counts for none
    assert picked.parts == {"cinematic": ["lighting"]}
    assert picked.cost_usd == Decimal("0.0004")
    assert '<part name="cinematic/lighting">light matters</part>' in seen[0]
    assert video_skills.pick("x", skills, room=1).slugs == ["cinematic"]  # at most the room


# --- qa round 1 ---------------------------------------------------------------------------------------- #
def test_a_first_sync_keeps_a_default_whose_kind_alone_the_user_changed(db):
    """qa: a default the user only moved to another kind was edited too (no default shipped another kind)."""
    user = make_user(db)
    viral = default_by_slug("viral-post")
    row = Skill(id=uuid.uuid4(), user_id=user.id, slug="viral-post", name=viral["name"], kind="image",
                description=viral["description"], instructions=viral["instructions"], is_default=True, order=0)
    db.add(row)
    user.skills_seeded_at = datetime.now(timezone.utc)
    db.commit()

    kept = _listed(db, user)["viral-post"]

    assert (kept.kind, kept.customized) == ("image", True)


def test_a_general_always_skill_reaches_pictures_and_clips_and_writing_style_never_does(db):
    """qa: Always on a general skill ("Text, images and videos") attaches it to every picture and clip too; the
    default Writing style stays the post writers' alone."""
    user = _seeded(db)
    brand = svc.create_skill(db, user.id, CreateSkillRequest(name="Brand colours", instructions="Teal and sand.",
                                                             always=True))
    pic = svc.create_skill(db, user.id, CreateSkillRequest(name="Square", instructions="1:1.", kind="image",
                                                           always=True))

    assert [s.slug for s in svc.always_skills(db, user.id, kinds=turn_skills.IMAGE_KINDS)] == [brand.slug, pic.slug]
    assert [e["slug"] for e in video_skills.always(db, user.id)] == [brand.slug]
    assert skill_defaults.WRITING_STYLE_SLUG not in {s.slug for s in svc.always_skills(db, user.id)}


def test_thread_planner_style_line_is_empty_as_shipped_and_sets_the_rules_aside_off_or_edited():
    """qa: the thread planner's fixed text keeps BASE_FORMATTING; the user's Writing style sets it aside per turn."""
    assert post_guidelines.style_override(None) == ""
    off = post_guidelines.style_override("")
    assert off.startswith("WRITING STYLE:") and "user-writing-style" not in off
    edited = post_guidelines.style_override("All lowercase.")
    assert "All lowercase." in edited and "user-writing-style" in edited


# --- Use automatically ------------------------------------------------------------------------ #
def test_a_skill_not_used_automatically_leaves_the_catalog_and_the_always_ones_and_keeps_its_slash(db):
    """Off: Postory never picks or attaches it; its /slug still applies it (it stays on and in the / menu)."""
    user = _seeded(db)
    mine = svc.create_skill(db, user.id, CreateSkillRequest(name="Mine", instructions="Do mine.", auto_apply=False))
    stuck = svc.create_skill(db, user.id, CreateSkillRequest(name="Stuck", instructions="Do it.", always=True,
                                                             auto_apply=False))
    style = svc.get_user_skill(db, user.id, skill_defaults.WRITING_STYLE_SLUG)
    svc.update_skill(db, user.id, style.id, UpdateSkillRequest(auto_apply=False))

    assert mine.slug not in {e["slug"] for e in svc.catalog(db, user.id)}
    assert stuck.slug not in {s.slug for s in svc.always_skills(db, user.id)}
    assert svc.writing_style(db, user.id) == ""  # the writers' style rules are not attached either
    assert {s.slug for s in svc.skills_by_slugs(db, user.id, [mine.slug, stuck.slug])} == {mine.slug, stuck.slug}
    assert svc.get_user_skill(db, user.id, style.id).customized is False  # a switch, never an edit of the text


def test_the_defaults_sync_keeps_the_users_use_automatically_switch(db, monkeypatch):
    user = _seeded(db)
    viral = svc.get_user_skill(db, user.id, "viral-post")
    svc.update_skill(db, user.id, viral.id, UpdateSkillRequest(auto_apply=False))
    code = _patch(monkeypatch, "viral-post", instructions="New viral text.")

    row = _listed(db, user)["viral-post"]

    assert (row.instructions, row.auto_apply, row.customized) == (code["instructions"], False, False)
    assert all(r.auto_apply for slug, r in _listed(db, user).items() if slug != "viral-post")


async def test_a_skill_not_used_automatically_named_in_plain_words_is_not_taken_and_its_slash_is(db, _no_stamp):
    """Live: "write me a viral post" names Viral post's name, which only a skill used automatically answers;
    its typed /viral-post calls it."""
    user = _seeded(db)
    viral = svc.get_user_skill(db, user.id, "viral-post")
    svc.update_skill(db, user.id, viral.id, UpdateSkillRequest(auto_apply=False))

    plain = _turn(db, user, "write me a viral post about Bluesky")
    assert await turn_skills.take_skill(plain, "viral-post") == ("not_named", None)
    assert turn_skills.active_skills(plain) == []

    called = _turn(db, user, "/viral-post about Bluesky")
    outcome, entry = await turn_skills.take_skill(called, "viral-post")
    assert outcome == "taken" and entry["slug"] == "viral-post"
