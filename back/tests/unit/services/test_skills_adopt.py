"""A default skill is never duplicated. A row of the user's own on a
default's slug, now or former, that carries a text we shipped IS that default and becomes it in
place; a different skill of their own keeps the behaviour."""

from __future__ import annotations

import hashlib
import threading
import uuid

import pytest
from sqlalchemy.orm import sessionmaker

from app.models.skill import Skill
from app.models.user import User
from app.services import skills as svc
from app.services.post_format import format_rules
from app.services.skill_defaults import DEFAULT_SKILLS, FORMER_DEFAULTS, default_slugs, shipped_texts
from tests.factories import make_user

BY_SLUG = {d["slug"]: d for d in DEFAULT_SKILLS}
RENAMED = [d["slug"] for d in DEFAULT_SKILLS if len(default_slugs(d)) > 1]
FORMER = [(now, slug, text) for now, texts in FORMER_DEFAULTS.items() if now in BY_SLUG for slug, text in texts]
YOUTUBE = "post-from-youtube-link"
LINK = "post-from-link"


def _row(db, user, slug: str, *, text=None, order: int = 0, is_default: bool = False, **fields) -> Skill:
    """A skill row of ``user`` on ``slug``: the shipped ``text`` (a ShippedText) or a text of their own."""
    name, description, instructions = text or ("My own", "Mine.", "My own rules.")
    row = Skill(id=uuid.uuid4(), user_id=user.id, slug=slug, kind="general", order=order, is_default=is_default,
                **{"name": name, "description": description, "instructions": instructions,
                   "enabled": True, **fields})
    db.add(row)
    db.commit()
    return row


def _now(slug: str) -> tuple[str, str, str]:
    d = BY_SLUG[slug]
    return d["name"], d["description"], d["instructions"]


def _text(row: Skill) -> tuple[str, str, str]:
    return row.name, row.description, row.instructions


def _seed(db, user) -> dict[str, Skill]:
    return {s.slug: s for s in svc.list_user_skills(db, user.id)}


@pytest.mark.parametrize("slug", list(BY_SLUG))
def test_the_current_text_on_its_slug_is_the_default_in_place(db, slug):
    user = make_user(db)
    mine = _row(db, user, slug, text=_now(slug), order=7, enabled=False, always=not BY_SLUG[slug]["always"])
    listed = _seed(db, user)
    assert sorted(listed) == sorted(BY_SLUG)  # no -2, no second
    got = listed[slug]
    # Untouched, it follows the code: its ``always`` too; on/off and its place stay the user's.
    assert (got.id, got.is_default, got.order, got.enabled, got.always, got.customized, _text(got)) == (
        mine.id, True, 7, False, BY_SLUG[slug]["always"], False, _now(slug))
    db.refresh(user)
    assert user.skills_seeded_at is not None
    with pytest.raises(svc.SkillIsDefault):
        svc.delete_skill(db, user.id, mine.id)


@pytest.mark.parametrize(("now", "old_slug", "text"), FORMER)
@pytest.mark.parametrize("on_old_slug", [True, False])
def test_a_former_text_is_the_default_and_comes_to_the_current_text_and_slug(db, now, old_slug, text, on_old_slug):
    user = make_user(db)
    mine = _row(db, user, old_slug if on_old_slug else now, text=text, order=3, enabled=False)
    listed = _seed(db, user)
    assert sorted(listed) == sorted(BY_SLUG)
    got = listed[now]
    assert (got.id, got.is_default, got.order, got.enabled, got.always, got.customized, _text(got)) == (
        mine.id, True, 3, False, BY_SLUG[now]["always"], False, _now(now))


@pytest.mark.parametrize("field", ["name", "description"])
@pytest.mark.parametrize("slug", ["post-from-youtube", YOUTUBE, LINK])
def test_a_changed_name_or_description_stays_the_users(db, field, slug):
    """Its slug and instructions stay too: an edited copy is moved nowhere but Fix & Format."""
    user = make_user(db)
    now = YOUTUBE if slug.startswith(YOUTUBE[:-5]) else LINK
    text = next(t for s, t in FORMER_DEFAULTS[YOUTUBE] if s == "post-from-youtube") if now == YOUTUBE else _now(LINK)
    mine = _row(db, user, slug, text=text, **{field: "Theirs"})
    listed = _seed(db, user)
    assert sorted(listed) == sorted((set(BY_SLUG) - {now}) | {slug})
    got = listed[slug]
    assert (got.id, got.is_default, getattr(got, field), got.instructions) == (mine.id, True, "Theirs", text[2])
    assert got.customized  # edited: it keeps the user's text from now on


@pytest.mark.parametrize("field", ["name", "description"])
def test_a_changed_fix_format_on_its_old_slug_takes_the_current_one(db, field):
    """Its readers know that slug alone (/post-format works no more)."""
    user = make_user(db)
    text = FORMER_DEFAULTS["fix-format"][0][1]
    mine = _row(db, user, "post-format", text=text, **{field: "Theirs"})
    listed = _seed(db, user)
    assert sorted(listed) == sorted(BY_SLUG)
    got = listed["fix-format"]
    assert (got.id, got.is_default, getattr(got, field), got.instructions, got.customized) == (
        mine.id, True, "Theirs", text[2], True)
    assert format_rules(db, user.id) == text[2]


@pytest.mark.parametrize("slug", list(BY_SLUG))
def test_changed_instructions_are_the_users_own_skill_and_move_as_before(db, slug):
    user = make_user(db)
    name, description, instructions = _now(slug)
    mine = _row(db, user, slug, text=(name, description, instructions + " And more."))
    listed = _seed(db, user)
    assert sorted(listed) == sorted([*BY_SLUG, f"{slug}-2"])
    own = listed[f"{slug}-2"]
    assert (own.id, own.is_default, _text(own)) == (mine.id, False, (name, description, instructions + " And more."))
    assert listed[slug].is_default and listed[slug].id != mine.id


def test_a_default_text_on_an_unrelated_slug_stays_the_users_own(db):
    user = make_user(db)
    mine = _row(db, user, f"{LINK}-copy", text=_now(LINK))
    listed = _seed(db, user)
    assert sorted(listed) == sorted([*BY_SLUG, f"{LINK}-copy"])
    assert not listed[f"{LINK}-copy"].is_default and listed[f"{LINK}-copy"].id == mine.id


def test_adoption_needs_no_room_under_the_cap(db, monkeypatch):
    user = make_user(db)
    mine = _row(db, user, "post-from-youtube", text=FORMER_DEFAULTS[YOUTUBE][0][1])
    _row(db, user, "other", order=1)
    monkeypatch.setattr(svc, "MAX_SKILLS_PER_USER", 2)
    listed = _seed(db, user)
    assert {s: r.is_default for s, r in listed.items()} == {YOUTUBE: True, "other": False}
    assert listed[YOUTUBE].id == mine.id
    db.refresh(user)
    assert user.skill_defaults_version is None  # the rest wait for room (the version stays unmarked)

    monkeypatch.setattr(svc, "default_skills", lambda: [BY_SLUG[YOUTUBE]])
    assert len(_seed(db, user)) == 2
    db.refresh(user)
    assert user.skill_defaults_version is not None  # at the cap, and nothing is missing


STATES = ["none", "own", "shipped", "default"]


@pytest.mark.parametrize("now", RENAMED)
@pytest.mark.parametrize("on_now", STATES)
@pytest.mark.parametrize("on_old", STATES)
@pytest.mark.parametrize("old_first", [True, False])
def test_both_slugs_in_every_state_give_one_default(db, now, on_now, on_old, old_first):
    """Fix & Format (fix-format, post-format) and YouTube: never two defaults, and no row lost or
    rewritten but the one adopted. The default row wins, then the current slug's."""
    if (on_now, on_old) == ("default", "default"):
        pytest.skip("two defaults already: no seeding makes it, none is taken away")
    old = default_slugs(BY_SLUG[now])[1]
    user = make_user(db)
    rows = {}
    for order, (slug, state) in enumerate([(old, on_old), (now, on_now)][:: 1 if old_first else -1]):
        if state != "none":
            text = {"own": None, "shipped": FORMER_DEFAULTS[now][0][1], "default": ("D", "d", "Edited.")}[state]
            rows[slug] = _row(db, user, slug, text=text, order=order, is_default=state == "default")
    before = {slug: (row.id, _text(row)) for slug, row in rows.items()}

    listed = _seed(db, user)

    family = [s for s in listed.values() if s.is_default and s.slug in (now, old)]
    assert len(family) == 1
    default = family[0]
    states = {now: on_now, old: on_old}
    winner = next((s for want in ("default", "shipped") for s in (now, old) if states[s] == want), None)
    assert default.id == (before[winner][0] if winner else default.id)
    if winner is None:
        assert default.slug == now and default.id not in {i for i, _ in before.values()}
    elif states[winner] == "shipped":
        assert _text(default) == _now(now)
        taken = winner == old and on_now != "none"
        assert default.slug == (old if taken and now != "fix-format" else now)
    else:
        assert (default.slug, _text(default)) == (winner, before[winner][1])
    for slug, (row_id, text) in before.items():  # every other row is the user's own, as it was
        row = db.get(Skill, row_id)
        if slug != winner:
            # Fix & Format always has its current slug: the own row on it moves.
            moved = slug == now and (winner is None or (now == "fix-format" and winner == old and states[old] == "shipped"))
            assert (row.slug, row.is_default, _text(row)) == (f"{now}-2" if moved else slug, False, text)
    # Every seeded default is there once, and nothing else.
    assert len(listed) == len(DEFAULT_SKILLS) + len(before) - (1 if winner else 0)
    assert [s.slug for s in svc.list_user_skills(db, user.id)] == list(listed)  # a later read changes nothing


def test_the_formatter_reads_an_adopted_default(db):
    """format_rules takes the user's enabled default copy: an adopted row with a changed name is it."""
    slug = DEFAULT_SKILLS[0]["slug"]
    user = make_user(db)
    _row(db, user, slug, text=_now(slug), name="My format", enabled=False)
    _seed(db, user)
    svc.update_skill(db, user.id, svc.get_user_skill(db, user.id, slug).id,
                     svc.UpdateSkillRequest(instructions="Two lines.", enabled=True))
    assert format_rules(db, user.id) == "Two lines."


def test_a_seeded_user_is_left_as_is(db):
    """Adoption is the seeding's: a user already marked keeps a copy they made of a default."""
    user = make_user(db)
    _seed(db, user)
    mine = _row(db, user, "post-from-youtube", text=FORMER_DEFAULTS[YOUTUBE][0][1])
    assert not _seed(db, user)["post-from-youtube"].is_default
    assert _text(db.get(Skill, mine.id)) == tuple(FORMER_DEFAULTS[YOUTUBE][0][1])


def test_a_copy_beside_the_default_is_never_taken(db):
    """Duplicate makes a copy beside the default; moved by hand onto a former slug, in an
    unmarked user (the cap), it still stays theirs: the default row wins."""
    user = make_user(db)
    _seed(db, user)
    copy = svc.create_skill(db, user.id, svc.CreateSkillRequest(
        name="Post from YouTube link Copy", description=_now(YOUTUBE)[1], instructions=_now(YOUTUBE)[2]))
    assert copy.slug not in default_slugs(BY_SLUG[YOUTUBE])
    svc.update_skill(db, user.id, copy.id, svc.UpdateSkillRequest(slug="post-from-youtube"))
    user.skills_seeded_at = None
    db.commit()
    listed = _seed(db, user)
    assert (listed["post-from-youtube"].id, listed["post-from-youtube"].is_default) == (copy.id, False)
    assert listed[YOUTUBE].is_default and len(listed) == len(DEFAULT_SKILLS) + 1


def test_a_slug_claimed_meanwhile_leaves_the_adopted_row_on_its_old_one(db, monkeypatch):
    """A rename takes no user lock: the current slug is claimed after the rows were read."""
    user = make_user(db)
    mine = _row(db, user, "post-from-youtube", text=FORMER_DEFAULTS[YOUTUBE][0][1])
    _row(db, user, YOUTUBE, order=1)
    real = svc.default_slugs
    # The read misses the row that is there by the write.
    monkeypatch.setattr(svc, "default_slugs", lambda d: tuple(s for s in real(d) if s != YOUTUBE))
    listed = _seed(db, user)
    got = listed["post-from-youtube"]
    assert (got.id, got.is_default, _text(got)) == (mine.id, True, _now(YOUTUBE))
    assert (listed[YOUTUBE].is_default, len(listed)) == (False, len(DEFAULT_SKILLS) + 1)


def test_two_reads_at_once_adopt_once(engine, db):
    """Two real connections: the second waits on the claim and finds the copy marked."""
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    setup = factory()
    user_id = None
    try:
        user = make_user(setup)
        mine = _row(setup, user, "post-from-youtube", text=FORMER_DEFAULTS[YOUTUBE][0][1])
        user_id, mine_id = user.id, mine.id
        start, got, errors = threading.Barrier(2), [], []

        def read():
            session = factory()
            try:
                start.wait(10)
                got.append([(s.id, s.slug, s.is_default) for s in svc.list_user_skills(session, user_id)])
            except Exception as exc:  # noqa: BLE001 - reported below
                errors.append(exc)
            finally:
                session.close()

        threads = [threading.Thread(target=read) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(20)
        assert not errors and len(got) == 2 and got[0] == got[1]
        assert (mine_id, YOUTUBE, True) in got[0]
        assert sorted(s for _, s, _ in got[0]) == sorted(BY_SLUG)
    finally:
        if user_id is not None:
            setup.query(Skill).filter(Skill.user_id == user_id).delete(synchronize_session=False)
            setup.query(User).filter(User.id == user_id).delete(synchronize_session=False)
            setup.commit()
        setup.close()


#: Each default's text as shipped now; ``post-format`` is Fix & Format's before.
KNOWN = {
    "fix-format": "9251f7587338",
    "post-format": "bb3e0d0fd550",
    "writing-style": "2327f0a7edf5",  # writer clichés; former: skill_defaults_former
    "post-from-thoughts": "8ac0923a1aef",  # Not for one post on several networks
    "post-from-youtube-link": "62502bf0b4bd",
    "post-from-link": "db1220de8b69",
    "viral-post": "0919747a58ac",  # Never a slogan closer
    "create-character": "b7ba3a95d179",  # with a photo, no face in words; former: skill_defaults_former
    "create-location": "8d13697de0cb",  # its shipped text without notes; former: skill_defaults_former
}


def test_a_changed_default_leaves_its_old_text_in_former_defaults():
    """Red: a default's slug, name, description or instructions changed. Add what it was to
    FORMER_DEFAULTS (frozen), then its new digest here."""
    digest = {d["slug"]: hashlib.sha256("\0".join([d["name"], d["description"], d["instructions"]]).encode())
              .hexdigest()[:12] for d in DEFAULT_SKILLS}
    assert digest == {slug: KNOWN.get(slug) for slug in digest}
    for now, texts in FORMER_DEFAULTS.items():
        if now in BY_SLUG:
            assert all(text in shipped_texts(BY_SLUG[now]) for _, text in texts)


