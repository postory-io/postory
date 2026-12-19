"""``@slug`` elements in a turn's words
(the token rule itself: test_at_tokens), the message and skill texts a turn reads, and the skills items bring."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.agents.shared import turn_skills
from app.models.element import Element
from app.models.skill import Skill
from app.schemas.session import CreateSessionRequest, SendMessageRequest
from app.services import elements, element_text, post_format
from app.services import skills as svc
from app.services.coded_http_error import CodedHTTPException
from app.services.sessions import messages
from app.services.sessions.chat import build_turn_state_delta
from app.services.sessions.create import build_initial_state
from tests.factories import make_user as _make_user
from tests.factories.skills import make_skills



def make_user(db):
    user = _make_user(db)
    svc.list_user_skills(db, user.id)
    make_skills(db, user.id)
    return user


def _item(db, user, slug, text="", name=None, asset_ids=()):
    item = Element(user_id=user.id, name=name or slug.title(), slug=slug, text=text, asset_ids=list(asset_ids))
    db.add(item)
    db.commit()
    return item


def _skill(db, user, slug, instructions="Do it.", kind="general", **kw):
    row = Skill(user_id=user.id, name=slug, slug=slug, description="", instructions=instructions, kind=kind,
                **kw)
    db.add(row)
    db.commit()
    return row


def _turn(db, user, message="", state=None, **kw):
    data = SendMessageRequest(message=message, **kw)
    delta = build_turn_state_delta(db, user, "sid", SimpleNamespace(state=state or {}), data)
    return data, delta


def _slugs(delta):
    return [s["slug"] for s in delta[turn_skills.TURN_SKILLS_KEY]]


def test_expand_puts_the_users_own_items_in_and_says_what_they_bring(db):
    user, other = make_user(db), make_user(db)
    logo_id, dead = str(uuid.uuid4()), str(uuid.uuid4())
    name = _item(db, user, "brand-name", "Acme /hook-first")
    logo = _item(db, user, "logo", name="Our logo", asset_ids=[logo_id, dead])
    _item(db, user, "voice", "Dry. @brand-name /no-such-skill /no-ai-isms /hook-first")
    _item(db, other, "theirs", "SECRET")

    found = element_text.expand(db, user.id, "@Brand-name, @logo @voice @logo @theirs $50 $TSLA")
    # An image-only item is its name; a `$` in an item is text; only the user's skills are cut.
    assert found.text == "Acme, Our logo Dry. @brand-name /no-such-skill Our logo @theirs $50 $TSLA"
    assert [i.slug for i in found.items] == ["brand-name", "logo", "voice"]
    hook, ai = (svc.get_user_skill(db, user.id, s) for s in ("hook-first", "no-ai-isms"))
    assert found.skill_ids == [str(hook.id), str(ai.id)]
    assert found.asset_ids == [logo_id, dead]
    assert found.refs()[0] == {"id": str(name.id), "slug": "brand-name", "name": "Brand-Name"}
    assert logo.id in {i.id for i in found.items}

    plain = element_text.expand(db, user.id, "$TSLA is $50")
    assert (plain.text, plain.items, plain.skill_ids, plain.asset_ids) == ("$TSLA is $50", [], [], [])


def test_a_turn_reads_the_value_and_the_chat_shows_the_message_as_typed(db):
    user = make_user(db)
    item = _item(db, user, "brand-name", "Acme")
    typed = "Post about @brand-name, for $50 not $TSLA"
    data, delta = _turn(db, user, typed)
    assert data.message == "Post about Acme, for $50 not $TSLA"
    assert delta[messages.PENDING_SHOWN_KEY] == typed
    assert delta["session_name"] == delta["last_message"] == "Post about Acme, for $50 not $TSLA"
    assert delta[messages.TURN_ELEMENT_KEY] == {"message": [{"id": str(item.id), "slug": "brand-name", "name": "Brand-Name"}]}

    # The user event keeps the items it named: the bubble colours them after a delete.
    event_delta = messages.user_event_delta(delta)
    evt = SimpleNamespace(actions=SimpleNamespace(state_delta=event_delta))
    from datetime import datetime, timezone

    message = messages._user_message(evt, data.message, datetime.now(timezone.utc))
    assert message.content == typed and [r.slug for r in message.elements_used] == ["brand-name"]

    # An edited item applies to the next turn; a turn that names none keeps none.
    item.text = "Acme 2"
    db.commit()
    data, _ = _turn(db, user, typed)
    assert data.message.startswith("Post about Acme 2,")
    data, delta = _turn(db, user, "plain $TSLA")
    assert data.message == "plain $TSLA" and delta[messages.TURN_ELEMENT_KEY] is None
    assert messages.PENDING_SHOWN_KEY not in delta


def test_a_title_shows_a_long_items_name(db):
    user = make_user(db)
    _item(db, user, "voice", "We write short lines.\n" * 10, name="Our voice")
    _, delta = _turn(db, user, "Post in @voice about tea")
    assert delta["session_name"] == "Post in Our voice about tea"
    state = build_initial_state(db, CreateSessionRequest(message="Post in @voice about tea"), user, "sid")
    assert state["session_name"] == "Post in Our voice about tea"
    assert state["_unsent_message"] == "Post in @voice about tea"


def test_a_message_grown_past_the_limit_is_refused_before_anything(db):
    user = make_user(db)
    _item(db, user, "long", "x" * 2000)
    typed = "@long " * 26
    for refused in (
        lambda: _turn(db, user, typed),
        lambda: build_initial_state(db, CreateSessionRequest(message=typed), user, "sid"),
    ):
        with pytest.raises(CodedHTTPException) as exc:
            refused()
        assert exc.value.status_code == 422 and exc.value.code == "element_message_too_long"
        assert exc.value.fields["limit"] == 50_000 and exc.value.fields["length"] > 50_000
    # Text that is not the user's own is never read for items.
    state = build_initial_state(db, CreateSessionRequest(message=typed), user, "sid", elements=False)
    data = SendMessageRequest(message=typed)
    build_turn_state_delta(db, user, "sid", SimpleNamespace(state=state), data, elements=False)
    assert data.message == typed


def test_an_items_skills_join_the_chips_under_the_cap(db):
    user = make_user(db)
    mine = [_skill(db, user, f"s{n}") for n in range(6)]
    off = _skill(db, user, "off", enabled=False)
    _item(db, user, "two", "Tea /s1 /s2 /off")
    data, delta = _turn(db, user, "About @two", skill_ids=[mine[0].id, mine[1].id])
    # /off is no skill of this turn: its slug stays text, as a typed one does.
    assert data.message == "About Tea /off" and _slugs(delta) == ["s0", "s1", "s2"]
    assert off.slug not in _slugs(delta)
    # A chip, an item's alike: no `source`, so the reply's skills_used lists both the same.
    assert all("source" not in s and s["auto"] is False for s in delta[turn_skills.TURN_SKILLS_KEY])

    _item(db, user, "many", "/s3 /s4 /s5")
    _, delta = _turn(db, user, "About @two @many")
    assert _slugs(delta) == ["s1", "s2", "s3", "s4", "s5"]
    with pytest.raises(CodedHTTPException) as exc:
        _turn(db, user, "About @two @many", skill_ids=[mine[0].id])
    assert exc.value.code == "skill_limit_reached"
    assert exc.value.fields == {"limit": 5}
    with pytest.raises(CodedHTTPException):
        build_initial_state(db, CreateSessionRequest(message="@two @many", skill_ids=[mine[0].id]), user, "sid")

    # An item of `/slug`s alone: the words as typed stay, its skills apply.
    _item(db, user, "only", "/s3")
    data, delta = _turn(db, user, "@only")
    assert data.message == "@only" and _slugs(delta) == ["s3"]


def test_a_skills_items_are_put_in_and_their_slash_is_never_followed(db):
    user = make_user(db)
    item = _item(db, user, "brand-name", "Acme /hook-first")
    named = _skill(db, user, "namer", "Always name @brand-name, never $TSLA.")
    _, delta = _turn(db, user, "tea", skill_ids=[named.id])
    entry = delta[turn_skills.TURN_SKILLS_KEY][0]
    assert entry["instructions"] == "Always name Acme, never $TSLA."
    assert entry["elements"] == [str(item.id)]
    assert _slugs(delta) == ["namer"]

    picked = turn_skills.user_entries(db, user.id, [named], auto=True)
    assert picked[0]["instructions"] == "Always name Acme, never $TSLA." and picked[0]["auto"] is True

    default = svc.get_user_skill(db, user.id, "fix-format")
    default.instructions = "Keep @brand-name as it is. $TSLA too."
    db.commit()
    assert post_format.format_rules(db, user) == "Keep Acme as it is. $TSLA too."


def test_a_saved_texts_growth_stops_at_its_limit():
    assert element_text.replace_tokens("@a @a", {"a": "x" * 8}, limit=12) == "xxxxxxxx @a"
    assert element_text.replace_tokens("@a @a", {"a": "x"}, limit=3) == "x x"


def test_an_image_turns_prompt_is_expanded_at_its_request(db):
    user = make_user(db)
    _item(db, user, "brand-name", "Acme")
    _item(db, user, "logo", name="Acme logo", asset_ids=[str(uuid.uuid4())])
    prompt = "Draw @logo on a @brand-name mug for $50"
    data, delta = _turn(db, user, prompt, intent="generate_image", image={
        "prompt": prompt, "model": "m", "aspect": "1:1", "target": {"kind": "chat"},
        "idempotency_key": str(uuid.uuid4()),
    })
    assert data.message == "Draw Acme logo on a Acme mug for $50" and data.image.prompt == prompt
    assert delta[messages.PENDING_SHOWN_KEY] == prompt
    # Its image is gone, so the item is its name alone (with one: test_element_photos.py).
    from app.services.chat_attachments.element_photos import for_image

    asked = for_image(db, user, "sid", {}, data.image.prompt, [], 3)
    assert (asked.prompt, asked.references) == (data.message, [])


def test_the_items_a_turn_used_are_stamped(db):
    user = make_user(db)
    item = _item(db, user, "brand-name", "Acme")
    assert item.last_used_at is None
    before = item.updated_at
    elements.mark_used(db, [str(item.id), "not-an-id"])
    db.refresh(item)
    assert item.last_used_at is not None and item.updated_at == before


def test_record_used_stamps_the_items_of_the_skills_it_logs(monkeypatch):
    stamped: list = []
    monkeypatch.setattr(elements, "stamp_used", lambda ids: stamped.append(list(ids)))
    monkeypatch.setattr(turn_skills, "_stamp_used", lambda ids: None)
    monkeypatch.setattr("app.services.loop_safe_locks.run_soon_off_loop", lambda fn, *args: fn(*args))
    entry = {"id": "a", "slug": "a", "name": "A", "kind": "general", "instructions": "x", "auto": False,
             "elements": ["i1"]}
    turn_skills.record_used({turn_skills.ACTIVE_SKILLS_KEY: [entry]}, turn_skills.TEXT_KINDS)
    assert stamped == [["i1"]]


@pytest.mark.parametrize("bad", ["a\x00b", "a\ud800b"])
def test_a_skills_text_drops_what_postgres_cannot_store(bad):
    from app.schemas.skill import CreateSkillRequest, UpdateSkillRequest

    made = CreateSkillRequest(name=bad, description=bad, instructions=bad)
    assert (made.name, made.description, made.instructions) == ("ab", "ab", "ab")
    assert UpdateSkillRequest(instructions=bad).instructions == "ab"
    assert UpdateSkillRequest().instructions is None


def test_an_image_prompt_names_each_elements_role_by_its_category(db):
    """The image model reads what each element's pictures are — a character, a prop kept exactly, a
    place, a brand to follow as a style (never an object put in)."""
    user = make_user(db)
    files = {slug: str(uuid.uuid4()) for slug in ("mia", "mug", "cafe", "acme", "note")}
    for slug, category in (("mia", "character"), ("mug", "prop"), ("cafe", "location"), ("acme", "brand"),
                           ("note", "other")):
        db.add(Element(user_id=user.id, name=slug.title(), slug=slug, category=category, text="",
                       asset_ids=[files[slug]]))
    db.commit()
    places = {asset: n for n, asset in enumerate(files.values(), 1)}
    found = element_text.expand(db, user.id, "@mia @mug @cafe @acme @note", references=places)
    assert found.text == (
        "Mia (reference image 1 — the character) Mug (reference image 2 — the prop, keep its exact shape, label and "
        "markings) Cafe (reference image 3 — the location/background) Acme (reference image 4 — the brand: use this "
        "logo where a logo fits, follow these colors and look (a style to follow, not an object to place)) "
        "Note (reference image 5)")
