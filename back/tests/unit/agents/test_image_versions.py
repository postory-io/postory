"""A redraw or change of an image is a new VERSION of it. No place named: it stays in the chat, its card
puts it in place of the other version wherever that stands; posts named (words, Where, a post
card's Edit with AI, a slide's deck): there at once, on every one, one draw."""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

import pytest

from app.agents.graph.pipeline import post_media
from app.agents.graph.pipeline.image_place import IMAGE_PLACE_KEY
from app.agents.graph.pipeline.image_planner import ImagePlan, offer_cards
from app.agents.graph.pipeline.image_run import reply_line
from app.agents.shared.constants import ACTION_CARDS_LOG_KEY, TURN_IMAGE_DEFAULTS_KEY, TURN_IMAGE_KEY
from app.schemas.session import ActionCard, ImageTurnRequest
from app.services.chat_attachments import post_replace, registry
from app.services.images import chat_turn, versions
from tests.factories import make_post, make_post_media, make_scheduled_post, make_thread_post, make_x_connection
from tests.factories.adk_sessions import make_session_post
from tests.unit.agents.test_image_run import NANO, SID, _media, _run, _state, _text, _user, provider  # noqa: F401
from tests.unit.mcp._media_support import store  # noqa: F401  (fixture import)


def _entry(n, **extra) -> dict:
    return {"n": n, "id": str(uuid.uuid4()), "url": f"u{n}", "r2_key": f"k{n}", "generated": True, "prompt": "a cat", **extra}


def _log(*cards) -> list[dict]:
    return [{"ts": 1.0, "cards": [{"kind": "image", **c} for c in cards]}]


# ─── the family ───────────────────────────────────────────────────────────────
def test_a_family_is_the_union_of_its_links():
    one, two, three, other = (_entry(n) for n in (1, 2, 3, 4))
    two["version_of"], three["version_of"] = one["id"], two["id"]
    state = {registry.REGISTRY_KEY: [one, two, three, other]}
    known = versions.families(state)
    assert known[one["id"]] == known[three["id"]] == {one["id"], two["id"], three["id"]}
    assert known[other["id"]] == {other["id"]}
    # Two chat photos of one library file, or of one post media, are one image; a drawn photo's own copy too.
    sent, again, media = _entry(5, source_asset_id="a1"), _entry(6), _entry(7, source_media_id="m1")
    media["version_of"] = sent["id"]
    known = versions.families({registry.REGISTRY_KEY: [sent, again, media]}, assets={again["id"]: "a1"})
    assert known[sent["id"]] == {sent["id"], again["id"], media["id"]}


def test_an_older_chats_family_comes_from_what_each_image_replaced():
    """A user's chat: photo 2 replaced 1 on post 1, photo 3 replaced 2 there; no ``version_of`` anywhere."""
    one, two, three, four = (_entry(n) for n in (1, 2, 3, 4))
    key = lambda e: e["id"].replace("-", "")[:12]  # noqa: E731
    state = {registry.REGISTRY_KEY: [one, two, three, four], ACTION_CARDS_LOG_KEY: _log(
        {"chat_photo_id": one["id"], "generation": {"id": "g1"}, "placed": {"media_id": "m1"}},
        {"chat_photo_id": two["id"], "generation": {"id": "g2"}, "placed": {"replaced_photo_key": key(one)}},
        {"chat_photo_id": three["id"], "generation": {"id": "g3"}, "placed": {"replaced_photo_key": key(two)}},
        # A card says itself it is a new picture: what it replaced is no version of it.
        {"chat_photo_id": four["id"], "generation": {"id": "g4"}, "version_of": None, "placed": {"replaced_photo_key": key(three)}},
    )}
    assert versions.parents(state) == {two["id"]: one["id"], three["id"]: two["id"]}
    assert versions.families(state)[one["id"]] == {one["id"], two["id"], three["id"]}


def test_the_agent_sees_which_photo_is_a_version_of_which():
    from app.agents.graph.pipeline.photo_notes import photos_block

    one, two = _entry(1), _entry(2)
    two["version_of"] = one["id"]
    assert "Photo 2 (newest) (a version of photo 1)" in photos_block({registry.REGISTRY_KEY: [one, two]})


def test_the_newest_other_version_of_each_part_gives_its_place():
    one, two = "1", "2"
    items = [{"id": "a", "part": 1, "chat_ids": [one]}, {"id": "b", "part": 1, "chat_ids": [two]},
             {"id": "c", "part": 2, "chat_ids": [one]}, {"id": "d", "part": 2, "chat_ids": ["9"]}]
    of, numbers = frozenset({"1", "2", "3"}), {"1": 1, "2": 2, "3": 3}
    assert [m["id"] for m in versions.to_replace(items, of, numbers, photo_id="3")] == ["b", "c"]
    assert [m["id"] for m in versions.to_replace(items, of, numbers, photo_id="3", part=2)] == ["c"]
    assert versions.to_replace(items, of, numbers, photo_id="2") == []  # it stands there already


# ─── where a chat v2 image goes ───────────────────────────────────────────────
def _image(chat_id=None, part=1) -> dict:
    return {"id": str(uuid.uuid4()), "type": "image", "url": "https://cdn.test/m.jpg", "chat_id": chat_id,
            "chat_ids": [chat_id] if chat_id else [], "prompt": None, "part": part}


def _board(photo, held=("a", "b", "c"), posts=("a", "b", "c"), where=None, defaults=None, **extra) -> dict:
    return {"posts": [{"id": p, "post": f"Post {p}."} for p in posts], "_turn_message": "redo it",
            registry.REGISTRY_KEY: [photo],
            post_media.POST_MEDIA_KEY: {p: [_image(photo["id"])] if p in held else [] for p in posts},
            TURN_IMAGE_DEFAULTS_KEY: {"model": None, "aspect": None, "target": where, **(defaults or {})}, **extra}


def _draw(state, post_ids=(), **fields):
    from app.agents.graph.agent_v2.actions import ImageAction
    from app.agents.graph.agent_v2.calendar_adapters import image_place, image_plan

    action = ImageAction.model_validate({"kind": "image", "prompt": "A cat, anew.", "quote": "redo it",
                                         "targets": [str(i) for i, _ in enumerate(post_ids, 1)], **fields})
    view = {**state, IMAGE_PLACE_KEY: image_place(state, action, list(post_ids))}
    return offer_cards(view, ImagePlan.model_validate(image_plan(view, action, post_ids[0] if post_ids else "")))


def _places(card) -> list[tuple]:
    return [(p["post_id"], p["replace_media_id"], p["part"]) for p in card["places"]]


def test_a_redraw_with_no_post_named_stays_in_the_chat():
    photo = _entry(1)
    [card], lines = _draw(_board(photo), redo_of=1)
    assert (card["target"], card["replace_media_id"], card["version_of"], lines) == ({"kind": "chat"}, None, photo["id"], [])
    # Only a post: still the chat.
    [card], _ = _draw(_board(photo, posts=("a",)), redo_of=1)
    assert card["target"] == {"kind": "chat"}
    # A selected post too, holding a version or not: the agent selects the newest itself, it is no place named.
    for held in (("a",), ("a", "b", "c")):
        [card], _ = _draw(_board(photo, held=held, selected_post_id="b"), redo_of=1)
        assert card["target"] == {"kind": "chat"} and not card.get("places")


def test_every_post_named_takes_it_in_its_versions_place_one_draw():
    state = _board(_entry(1), held=("a", "b"))
    [card], _ = _draw(state, ("a", "b", "c"), redo_of=1)
    held = state[post_media.POST_MEDIA_KEY]
    assert _places(card) == [("a", held["a"][0]["id"], 1), ("b", held["b"][0]["id"], 1), ("c", None, 1)]
    assert (card["session_post_id"], card["replace_media_id"]) == ("a", held["a"][0]["id"])


def test_this_post_where_and_a_later_part_take_it_in_place():
    photo = _entry(1)
    # "The image on this post": the words name it, so the action's target does.
    state = _board(photo, selected_post_id="b")
    [card], _ = _draw(state, ("b",), redo_of=1)
    assert _places(card) == [("b", state[post_media.POST_MEDIA_KEY]["b"][0]["id"], 1)]
    where = _board(photo, where={"kind": "post", "post_id": "c"})
    [card], _ = _draw(where, redo_of=1)
    assert _places(card) == [("c", where[post_media.POST_MEDIA_KEY]["c"][0]["id"], 1)]
    chat = _board(photo, where={"kind": "chat"}, selected_post_id="b")
    assert _draw(chat, redo_of=1)[0][0]["target"] == {"kind": "chat"}
    thread = _board(photo)
    later = _image(photo["id"], part=3)
    thread[post_media.POST_MEDIA_KEY]["a"] = [later]
    [card], _ = _draw(thread, ("a",), redo_of=1)
    assert _places(card) == [("a", later["id"], 3)]


def test_kept_in_chat_by_the_words_beats_everything_and_one_more_beside_never_swaps():
    photo = _entry(1)
    state = _board(photo, where={"kind": "post", "post_id": "a"}, selected_post_id="a")
    [card], _ = _draw(state, ("a",), redo_of=1, chat_only=True)
    assert card["target"] == {"kind": "chat"}
    [card], _ = _draw(_board(photo), ("a", "b"), redo_of=1, add=True)
    assert _places(card) == [("a", None, 1), ("b", None, 1)] and "version_of" not in card
    # A brand-new picture for two named posts: one draw, beside their media.
    [card], _ = _draw(_board(photo), ("a", "c"))
    assert _places(card) == [("a", None, 1), ("c", None, 1)]


def test_a_post_cards_edit_goes_back_to_its_own_post_and_a_held_regenerate_stays_in_the_chat():
    photo = _entry(1)
    state = _board(photo, where={"kind": "chat"})
    mine = state[post_media.POST_MEDIA_KEY]["b"][0]["id"]
    state[TURN_IMAGE_DEFAULTS_KEY]["replace_media_id"] = mine
    [card], _ = _draw(state, redo_of=1)
    assert _places(card) == [("b", mine, 1)]
    held = _board(photo, where={"kind": "chat"}, defaults={"version_of": photo["id"]})
    [card], _ = _draw(held)
    assert (card["target"], card["version_of"]) == ({"kind": "chat"}, photo["id"])
    # A photo id that is none of this chat's is no version.
    [card], _ = _draw(_board(photo, where={"kind": "chat"}, defaults={"version_of": str(uuid.uuid4())}))
    assert "version_of" not in card


def test_fresh_is_not_made_from_the_image_it_redoes_and_a_change_is():
    photo, example = _entry(1), _entry(2)
    base = lambda card: [(r["kind"], r["id"], r.get("role")) for r in card["references"]]  # noqa: E731
    own = [("chat_photo", photo["id"], None)]
    # A regenerated look, another subject: no base, still a version of it, its examples kept.
    state = _board(photo)
    state[registry.REGISTRY_KEY].append(example)
    [card], _ = _draw(state, redo_of=1, fresh=True, example_photos=[2])
    assert base(card) == [("chat_photo", example["id"], "example")]
    assert (card["version_of"], card["target"]) == (photo["id"], {"kind": "chat"})
    # A change starts from it.
    [card], _ = _draw(_board(photo), redo_of=1, from_photos=[1])
    assert base(card) == own
    # A replace of an image on one post: its place either way, its base only for a change; chat_only keeps both off it.
    for fields, refs, places in (({}, own, 1), ({"fresh": True}, [], 1), ({"fresh": True, "chat_only": True}, [], 0),
                                 ({"chat_only": True}, own, 0)):
        state = _board(photo)
        [card], _ = _draw(state, ("b",), replace=1, **fields)
        assert base(card) == refs and len(card.get("places") or []) == places
        if places:
            assert _places(card) == [("b", state[post_media.POST_MEDIA_KEY]["b"][0]["id"], 1)]


def test_a_fresh_edit_goes_back_to_its_place_with_no_base_unless_named():
    photo = _entry(1)
    state = _board(photo)
    state[registry.TURN_META_KEY] = {"photos": [photo["id"]]}
    mine = state[post_media.POST_MEDIA_KEY]["b"][0]["id"]
    state[TURN_IMAGE_DEFAULTS_KEY] |= {"replace_media_id": mine, "edit_photo_id": photo["id"]}
    for fields, base in (({}, 1), ({"fresh": True}, 0), ({"fresh": True, "from_photos": [1]}, 1)):
        [card], _ = _draw(state, **fields)
        assert (len(card["references"]), _places(card)) == (base, [("b", mine, 1)])
    # A result card's Edit: a version of its photo in the chat, the photo its base only for a change.
    state[TURN_IMAGE_DEFAULTS_KEY]["replace_media_id"] = None
    for fields, base in (({}, 1), ({"fresh": True}, 0)):
        [card], _ = _draw(state, **fields)
        assert (len(card["references"]), card["version_of"], card["target"]) == (base, photo["id"], {"kind": "chat"})


def test_a_slide_redo_goes_back_to_its_own_decks_post():
    from app.agents.graph.pipeline.carousel import SLIDES_KEY

    photo = _entry(1, generation_id="g1")
    state = _board(photo, **{SLIDES_KEY: {"g1": {"carousel_id": "deck", "slide": 2}},
                             ACTION_CARDS_LOG_KEY: _log({"carousel_id": "deck", "carousel_post_id": "c", "generation": {"id": "g1"}})})
    for selected in (None, "a"):  # another post selected does not take it from its deck
        [card], _ = _draw({**state, "selected_post_id": selected}, redo_of=1)
        assert _places(card) == [("c", state[post_media.POST_MEDIA_KEY]["c"][0]["id"], 1)]


def test_a_full_post_is_left_out_and_all_full_is_refused():
    photo = _entry(1)
    state = _board(photo, held=("a",), social_connection_platform="x")
    state[post_media.POST_MEDIA_KEY]["b"] = [_image() for _ in range(20)]
    [card], _ = _draw(state, ("a", "b"), redo_of=1)
    assert [p[0] for p in _places(card)] == ["a"] and card["no_room"] == ["b"]
    cards, lines = _draw(state, ("b",), redo_of=1)
    assert cards == [] and "post 2 can't take more" in lines[0]


def test_the_action_takes_one_target_or_several_and_checks_its_numbers(monkeypatch):
    from app.agents.graph.agent_v2.actions import ImageAction, MediaAction
    from app.agents.graph.agent_v2.validate import check_image, check_media

    assert ImageAction.model_validate({"kind": "image", "prompt": "x", "quote": "x", "target": "2"}).targets == ["2"]
    state = {"posts": [{"id": "a"}, {"id": "b"}], registry.REGISTRY_KEY: [_entry(1)], "_turn_message": "x"}
    bad = ImageAction.model_validate({"kind": "image", "prompt": "x", "quote": "x", "targets": ["1", "2"], "replace": 1, "redo_of": 7})
    codes = {(e["field"], e["code"]) for e in check_image(state, 1, bad, [bad])}
    assert {("replace", "replace_one_post"), ("redo_of", "no_such_photo")} <= codes
    use = MediaAction.model_validate({"kind": "media", "op": "use_version", "photo": 7})
    assert [e["code"] for e in check_media(state, 1, use, [use], [])] == ["no_such_photo"]
    url = MediaAction.model_validate({"kind": "media", "op": "attach_url", "url": "https://a.b/c.png"})
    assert [e["code"] for e in check_media(state, 1, url, [url], [])] == ["needs_target"]


def test_the_line_names_every_post():
    card = {"generation": {"status": "succeeded"}, "photo_n": 3, "placed": {"number": 1, "replaced_media_id": "m"}}
    three = [{"number": n, "replaced_media_id": "m"} for n in (1, 2, 3)]
    assert reply_line({**card, "placed_on": three}) == (
        "Here's your image — photo 3. It took the earlier image's place on posts 1, 2, 3.")
    mixed = [three[0], {"number": 2, "replaced_media_id": None}]
    assert reply_line({**card, "placed_on": mixed, "missed_on": [{"number": 4, "reason": "post_full"}]}) == (
        "Here's your image — photo 3. It took the earlier image's place on post 1. Added it to post 2. "
        "Post 4 can't take more, so it isn't on it.")
    chat = {**card, "placed": None, "reason_code": "no_target", "version_on": [1, 2, 3]}
    assert reply_line(chat) == "Here's the new version — photo 3. Posts 1, 2, 3 keep theirs until you replace it."
    assert reply_line({**chat, "version_on": [2]}) == (
        "Here's the new version — photo 3. Post 2 keeps the one it has until you replace it.")


# ─── drawn, placed, swapped (DB) ──────────────────────────────────────────────
def _turn(db, user, state, *, targets=(), version_of=None):
    """One drawn image: on every place of ``targets`` (``{post_id, replace_media_id, part}``), else in the chat."""
    first = targets[0] if targets else None
    image = ImageTurnRequest(
        prompt="a cat", model=NANO.id, aspect="1:1", idempotency_key=uuid.uuid4(),
        target={"kind": "post", "post_id": first["post_id"]} if first else {"kind": "chat"},
        replace_media_id=(first or {}).get("replace_media_id"),
    )
    row, _created, _bases = chat_turn.request(db, user, SID, state, image)
    state[TURN_IMAGE_KEY] = chat_turn.turn_state(row, image, version_of=version_of, also=list(targets[1:]))
    events = _run(state)
    card = state[ACTION_CARDS_LOG_KEY][-1]["cards"][-1]
    ActionCard.model_validate(card)
    return card, _text(events[-1])


def _three_posts(db, user, n=3):
    """A user's board: one drawn photo on every post."""
    shadows = [make_post(db, user, content=f"p{i}", status="session_shadow") for i in range(n)]
    db.commit()
    state = _state(user, [make_session_post(id=f"p{i + 1}", db_post_id=str(s.id)) for i, s in enumerate(shadows)])
    card, _line = _turn(db, user, state, targets=[{"post_id": f"p{i + 1}", "replace_media_id": None, "part": 1} for i in range(n)])
    return shadows, state, card


def _names(db, post) -> list[str]:
    return [m.file_name.split("-")[2] for m in _media(db, post.id)]


def _read(state) -> list:
    from datetime import datetime, timezone

    from app.schemas.session import ChatMessage, MessageType
    from app.services.sessions.image_offers import apply_image_offers, read_image_offers

    logged = [c for e in state[ACTION_CARDS_LOG_KEY] for c in e["cards"]]
    message = ChatMessage(type=MessageType.agent, content="x", timestamp=datetime.now(timezone.utc), cards=[ActionCard.model_validate(c) for c in logged])
    [out] = apply_image_offers([message], read_image_offers(state))
    return out.cards


@pytest.mark.db
def test_one_draw_goes_on_every_post_and_a_regenerate_waits_for_replace(db, provider, store):
    user = _user(db)
    shadows, state, first = _three_posts(db, user)
    assert provider["calls"] == 1 and [p["number"] for p in first["placed_on"]] == [1, 2, 3]
    assert [p["media_rev"] for p in state["posts"]] == [1, 1, 1]

    second, line = _turn(db, user, state, version_of=first["chat_photo_id"])
    assert line == "Here's the new version — photo 2. Posts 1, 2, 3 keep theirs until you replace it."
    assert [_names(db, s) for s in shadows] == [["1"]] * 3
    assert state[registry.REGISTRY_KEY][-1]["version_of"] == first["chat_photo_id"]

    one, two = _read(state)
    assert [p.number for p in one.placed_on] == [1, 2, 3] and one.replaces_on == []
    assert two.placed is None and [p.number for p in two.replaces_on] == [1, 2, 3]
    assert two.version_of == one.chat_photo_id and set(two.versions) == {one.chat_photo_id, two.chat_photo_id}

    number, done = post_replace.swap(db, user, SID, state, two.chat_photo_id, None)
    assert number == 2 and [(d.number, len(d.swaps), d.code) for d in done] == [(1, 1, None), (2, 1, None), (3, 1, None)]
    state.update(post_replace.swapped_delta(state, two.chat_photo_id, done))
    assert [_names(db, s) for s in shadows] == [["2"]] * 3 and [p["media_rev"] for p in state["posts"]] == [2, 2, 2]
    one, two = _read(state)
    assert [p.number for p in one.replaces_on] == [1, 2, 3] and two.replaces_on == []
    assert [p.number for p in two.placed_on] == [1, 2, 3] and one.placed_on == []

    # Back on one post only.
    _n, done = post_replace.swap(db, user, SID, state, one.chat_photo_id, ["p2"])
    assert [(d.post_id, len(d.swaps)) for d in done] == [("p2", 1)]
    assert [_names(db, s) for s in shadows] == [["2"], ["1"], ["2"]]


@pytest.mark.db
def test_redo_on_all_swaps_every_post_and_keeps_position_and_part(db, provider, store):
    user = _user(db)
    thread = make_thread_post(db, user, parts=["one", "two", "three"], status="session_shadow")
    plain = make_post(db, user, content="x", status="session_shadow")
    before = make_post_media(db, plain, position=0)
    db.commit()
    state = _state(user, [make_session_post(id="p1", db_post_id=str(plain.id)),
                          make_session_post(id="p2", db_post_id=str(thread.id), parts=["one", "two", "three"])])
    first, _ = _turn(db, user, state, targets=[{"post_id": "p1", "replace_media_id": None, "part": 1},
                                                {"post_id": "p2", "replace_media_id": None, "part": 2}])
    assert [p["part"] for p in first["placed_on"]] == [None, 2]
    second, line = _turn(db, user, state, version_of=first["chat_photo_id"], targets=[
        {"post_id": p["session_post_id"], "replace_media_id": p["media_id"], "part": 1} for p in first["placed_on"]])
    assert line == "Here's your image — photo 2. It took the earlier image's place on posts 1, 2."
    assert [m.id == before.id or m.file_name.split("-")[2] for m in _media(db, plain.id)] == [True, "2"]
    [on_part] = _media(db, thread.id)
    assert on_part.file_name.startswith("chat-photo-2-") and on_part.segment_id is not None
    assert second["placed_on"][1]["part"] == 2
    assert [p["replaced_photo_key"] for p in second["placed_on"]] == [first["chat_photo_id"].replace("-", "")[:12]] * 2
    one, two = _read(state)
    assert one.replaced_on is not None and [p.number for p in two.placed_on] == [1, 2]


@pytest.mark.db
def test_a_post_that_went_out_is_never_a_replace_target_and_a_named_one_gets_a_new_draft(db, provider, store):
    user = _user(db)
    shadows, state, first = _three_posts(db, user)
    second, _ = _turn(db, user, state, version_of=first["chat_photo_id"])
    make_scheduled_post(db, user, shadows[1], make_x_connection(db, user), status="published")
    shadows[1].status = "archived"
    db.commit()
    _one, two = _read(state)
    assert [p.number for p in two.replaces_on] == [1, 3]
    _n, done = post_replace.swap(db, user, SID, state, two.chat_photo_id, ["p1", "p2"])
    assert [(d.post_id, d.code) for d in done] == [("p1", None), ("p2", post_replace.POST_CLOSED)]
    assert _names(db, shadows[1]) == ["1"]
    third, line = _turn(db, user, state, version_of=first["chat_photo_id"], targets=[
        {"post_id": f"p{i}", "replace_media_id": str(_media(db, s.id)[0].id), "part": 1} for i, s in enumerate(shadows, 1)])
    assert "It took the earlier image's place on posts 1, 3." in line and "I made post 4" in line
    assert _names(db, shadows[1]) == ["1"]


@pytest.mark.db
def test_a_post_full_while_drawing_keeps_the_others(db, provider, store):
    user = _user(db)
    full, free = (make_post(db, user, content="x", status="session_shadow") for _ in range(2))
    db.commit()
    state = _state(user, [make_session_post(id="p1", db_post_id=str(full.id)), make_session_post(id="p2", db_post_id=str(free.id))])
    places = [{"post_id": "p1", "replace_media_id": None, "part": 1}, {"post_id": "p2", "replace_media_id": None, "part": 1}]
    image = ImageTurnRequest(prompt="a cat", model=NANO.id, aspect="1:1", idempotency_key=uuid.uuid4(),
                             target={"kind": "post", "post_id": "p1"})
    assert chat_turn.places_with_room(db, user, state, image, places) == (places, [])
    for i in range(20):
        make_post_media(db, full, position=i)
    db.commit()
    kept, out = chat_turn.places_with_room(db, user, state, image, places)
    assert ([p["post_id"] for p in kept], out) == (["p2"], ["p1"])
    with pytest.raises(chat_turn.CodedHTTPException) as refused:
        chat_turn.places_with_room(db, user, state, image, places[:1])
    assert refused.value.code == chat_turn.POST_NO_ROOM
    row, _c, _b = chat_turn.request(db, user, SID, state, image.model_copy(update={"target": image.target.model_copy(update={"post_id": "p2"})}))
    state[TURN_IMAGE_KEY] = chat_turn.turn_state(row, image, also=places[1:])
    line = _text(_run(state)[-1])
    card = state[ACTION_CARDS_LOG_KEY][-1]["cards"][-1]
    assert [p["number"] for p in versions.placements(card)] == [2] and card["missed_on"][0]["reason"] == "post_full"
    assert line.endswith("Added it to post 2. Post 1 can't take more, so it isn't on it.")


@pytest.mark.db
def test_a_stopped_version_stays_in_the_chat_with_its_replace_and_a_deleted_photo_offers_none(db, provider, store):
    user = _user(db)
    _shadows, state, first = _three_posts(db, user)
    image = ImageTurnRequest(prompt="a cat", model=NANO.id, aspect="1:1", idempotency_key=uuid.uuid4(),
                             target={"kind": "post", "post_id": "p1"})
    row, _c, _b = chat_turn.request(db, user, SID, state, image)
    turn = chat_turn.turn_state(row, image, version_of=first["chat_photo_id"], also=[{"post_id": "p2", "replace_media_id": None, "part": 1}])
    drawing = chat_turn.card(db, row, state, turn)  # what the rescue logs while it draws
    assert chat_turn.run(turn["generation_id"]) == "succeeded"
    result = chat_turn.rescue(str(user.id), state, turn)
    assert result.posts == [] and result.card["reason_code"] == "stopped"
    # Numbered by the next turn: its version is read off the logged card.
    log = [*state[ACTION_CARDS_LOG_KEY], {"ts": 2.0, "cards": [drawing]}]
    [late] = chat_turn.late(db, user.id, SID, {**state, ACTION_CARDS_LOG_KEY: log}).entries
    assert late["version_of"] == first["chat_photo_id"]
    state[ACTION_CARDS_LOG_KEY] = log
    _one, two = _read(chat_turn.late(db, user.id, SID, state).over(state))  # not numbered in the state yet
    assert [p.number for p in two.replaces_on] == [1, 2, 3]
    state[registry.REGISTRY_KEY] = [*state[registry.REGISTRY_KEY], late]
    state[registry.REMOVED_KEY] = [late["id"]]
    assert _read(state)[1].replaces_on == []
    with pytest.raises(post_replace.AttachRefused):
        post_replace.swap(db, user, SID, state, late["id"], None)


@pytest.mark.db
def test_a_version_of_another_chats_photo_is_ignored(db, provider, store):
    user = _user(db)
    _shadows, state, first = _three_posts(db, user, 1)
    assert chat_turn.known_version(db, user, SID, uuid.UUID(first["chat_photo_id"])) == first["chat_photo_id"]
    assert chat_turn.known_version(db, user, "another", uuid.UUID(first["chat_photo_id"])) is None
    assert chat_turn.known_version(db, _user(db), SID, uuid.UUID(first["chat_photo_id"])) is None


@pytest.mark.db
def test_use_version_by_words_and_undo_take_back_every_post(db, provider, store, monkeypatch):
    from app.agents.graph.agent_v2 import media_data_adapters as adapters
    from app.agents.graph.agent_v2.actions import MediaAction
    from app.agents.graph.pipeline import media_undo

    async def said(_state, text):
        return text

    monkeypatch.setattr(adapters, "_said", said)
    user = _user(db)
    shadows, state, first = _three_posts(db, user)
    _turn(db, user, state, version_of=first["chat_photo_id"])
    state["_turn_message"] = "use the new one on posts 2 and 3"

    async def run(**fields):
        action = MediaAction.model_validate({"kind": "media", "op": "use_version", **fields})
        return [e async for e in adapters.run_media(SimpleNamespace(state=state), action, {})][-1]

    result = asyncio.run(run(photo=2, targets=["2", "3"]))
    assert result.ok and result.text == "Put photo 2 in place of the other version on posts 2, 3."
    assert [_names(db, s) for s in shadows] == [["1"], ["2"], ["2"]]
    entries = state[media_undo.TURN_MEDIA_UNDO_KEY]
    assert sorted(e["post_id"] for e in entries) == ["p2", "p3"]
    again = asyncio.run(run(photo=2))
    assert again.ok and again.text == "Put photo 2 in place of the other version on post 1."
    nothing = asyncio.run(run(photo=2))
    assert not nothing.ok and nothing.text == "No post here holds another version of photo 2."
    back = asyncio.run(run(photo=1, targets=["1"]))
    assert back.ok and _names(db, shadows[0]) == ["1"]


@pytest.mark.db
def test_undo_takes_back_every_posts_swap(db, provider, store):
    from app.agents.graph.agent_v2 import media_data_adapters as adapters
    from app.agents.graph.agent_v2.actions import MediaAction
    from app.agents.graph.pipeline import media_undo

    user = _user(db)
    shadows, state, first = _three_posts(db, user)
    _turn(db, user, state, version_of=first["chat_photo_id"])
    state["_turn_message"] = "use the new one everywhere"
    action = MediaAction.model_validate({"kind": "media", "op": "use_version", "photo": 2})

    async def run():
        return [e async for e in adapters.run_media(SimpleNamespace(state=state), action, {})][-1]

    result = asyncio.run(run())
    assert result.ok and [_names(db, s) for s in shadows] == [["2"]] * 3
    entries = state[media_undo.TURN_MEDIA_UNDO_KEY]
    assert sorted(e["post_id"] for e in entries) == ["p1", "p2", "p3"]
    asyncio.run(media_undo.restore_media(state, entries))
    db.expire_all()
    assert [len(_media(db, s.id)) for s in shadows] == [1, 1, 1]
    old = _media(db, shadows[0].id)[0].asset_id
    assert {_media(db, s.id)[0].asset_id for s in shadows} == {old}
    from app.models.media_asset import MediaAsset

    ids = {uuid.UUID(e["before"][0]["asset_id"]) for e in entries}
    assert ids == {old} and db.get(MediaAsset, old) is not None


# ─── a post that holds an image: the action says what becomes of it, before any draw ──────────────────────────────
def _apply(state, *images):
    from app.agents.graph.agent_v2.apply_tool import BATCH_KEY, apply_actions

    state = {"_user_id": "u", "_turn_message": "redo it", "selected_post_id": "b", **state}
    tc = SimpleNamespace(state=state, invocation_id="i", function_call_id="c", session=SimpleNamespace(events=[]))
    actions = [{"kind": "image", "prompt": "A blue circle.", "quote": "redo it", **i} for i in images]
    again = []

    def call(*fixed):
        out = asyncio.run(apply_actions(tc, actions=list(fixed or actions), message="On it.", reply_language="English"))
        again.append(BATCH_KEY in state)
        return out["status"], out.get("errors") or []

    return call, actions, again


@pytest.fixture
def held(monkeypatch):
    """The board's media as the DB would give it: the state's own stash."""
    monkeypatch.setattr(post_media, "read", lambda user_id, state: state[post_media.POST_MEDIA_KEY])


def test_a_target_that_holds_an_image_is_refused_until_the_action_says_which(held):
    call, actions, kept = _apply(_board(_entry(1), held=("b",)), {"targets": ["2"]})
    status, [refused] = call()
    assert (status, refused["code"], refused["posts"]) == (
        "error", "post_holds_image", [{"post": "2", "images": [{"redo_of": 1}]}])
    assert call({**actions[0], "redo_of": 1, "fresh": True}) == ("ok", [])
    assert kept == [False, True]
    # One more beside it is said too.
    call, actions, _ = _apply(_board(_entry(1), held=("b",)), {"targets": ["2"]})
    assert call({**actions[0], "add": True}) == ("ok", [])


def test_what_the_refusal_names_and_whom_it_spares(held):
    photo = _entry(1)
    # Several targets, one holding an image: that one named; an image no chat photo is by its place in its part.
    state = _board(photo, held=())
    own, video = _image(), {**_image(), "type": "video"}
    state[post_media.POST_MEDIA_KEY] |= {"a": [video], "b": [_image(part=1), own | {"part": 2}], "c": []}
    _status, [refused] = _apply(state, {"targets": ["1", "2", "3"]})[0]()
    assert refused["posts"] == [{"post": "2", "images": [{"replace": 1}, {"replace": 1, "part": 2}]}]
    # The part it goes on, when named, alone counts.
    _status, [*_no_part, refused] = _apply(state, {"targets": ["2"], "part": 2})[0]()
    assert refused["posts"] == [{"post": "2", "images": [{"replace": 1, "part": 2}]}]
    # No image, a video alone, kept in the chat, no post named, a place given, a post made in this batch.
    for spared in ({"targets": ["3"]}, {"targets": ["1"]}, {"targets": ["2"], "chat_only": True}, {},
                   {"targets": ["2"], "replace": 1}):
        assert _apply(state, spared)[0]() == ("ok", []), spared
    call, actions, _ = _apply(_board(photo))
    made = {"kind": "image", "prompt": "A cat.", "quote": "redo it", "targets": ["$1"]}
    assert call({"kind": "create", "brief": "x"}, made)[0] == "ok"
    # The request decides the version: Edit with AI, an edited Regenerate, a card's Edit.
    mine = _board(photo)
    for defaults in ({"replace_media_id": mine[post_media.POST_MEDIA_KEY]["b"][0]["id"]}, {"version_of": photo["id"]},
                     {"edit_photo_id": photo["id"]}):
        state = {**mine, registry.TURN_META_KEY: {"photos": [photo["id"]]}}
        state[TURN_IMAGE_DEFAULTS_KEY] = {**mine[TURN_IMAGE_DEFAULTS_KEY], **defaults}
        assert _apply(state, {"targets": ["2"]})[0]() == ("ok", []), defaults


@pytest.mark.db
def test_a_calendar_post_not_on_the_board_is_read_too(db, store):
    from app.agents.graph.agent_v2.actions import ImageAction
    from app.agents.graph.agent_v2.image_held import held_image_errors

    user, other = _user(db), _user(db)
    draft, theirs = make_post(db, user, content="x", status="draft"), make_post(db, other, content="y", status="draft")
    make_post_media(db, draft, position=0)
    make_post_media(db, theirs, position=0)
    db.commit()
    state = _state(user, [])
    image = lambda post: ImageAction(kind="image", prompt="A cat.", quote="x", targets=[f"cal:{post.id}"])  # noqa: E731
    [refused] = asyncio.run(held_image_errors(state, [image(draft)]))
    assert refused["posts"] == [{"post": f"cal:{draft.id}", "images": [{"replace": 1}]}]
    assert asyncio.run(held_image_errors(state, [image(theirs)])) == []


def test_the_v2_agent_is_told_the_photo_came_from_an_edit_button():
    """Ported to v2: only the old graph told the model the photo came from Edit."""
    from app.agents.graph.agent_v2.prompt import edit_photo_line

    photo = _entry(3)
    state = _board(photo)
    assert edit_photo_line(state) == ""
    state[registry.TURN_META_KEY] = {"photos": [photo["id"]]}
    state[TURN_IMAGE_DEFAULTS_KEY] |= {"edit_photo_id": photo["id"]}
    assert edit_photo_line(state).startswith("Photo 3 came from an image's Edit button") and "[3]" in edit_photo_line(state)
