"""Several posts redone at once: each new version takes its own target's calendar entry, media, place and
restore anchor.

"Recreate posts 1 and 2" with post 1 unsaved and post 2 scheduled for Monday wrote post 1's new text onto post
2's draft, to go out at post 2's time; a photo moved to another post's new version the same way.
"""

import uuid
from types import SimpleNamespace

import pytest

from app.agents.graph.pipeline import carousel, regeneration
from app.agents.graph.pipeline.regeneration import (
    KEPT_ENTRIES_KEY, carry_archived_entries, carry_media, pair_targets, settle_regeneration,
)
from app.agents.tools.post_core_manage import restore_last_archived_core
from app.agents.tools.post_language import language_stamp
from app.agents.tools.post_order import place_pending_posts
from tests.factories.adk_sessions import make_session_post

MONDAY = "2030-01-07T09:00:00+00:00"
FRIDAY = "2030-01-11T09:00:00+00:00"


def _post(pid: str, language: str = "", **extra) -> dict:
    text = f"text of {pid}"
    return make_session_post(id=pid, post=text, **language_stamp(text, language), **extra)


def _state(targets: list[dict], new: list[dict], **extra) -> dict:
    return {"posts": targets, "_turn_archived_count": 0, **extra,
            **{f"_pending_post:{p['id']}": {**p, "planned_ordinal": n} for n, p in enumerate(new)}}


def _settle(state: dict, new: list[dict], by_index: bool = False) -> dict:
    ids = [p["id"] for p in state["posts"]]
    results = [{"success": True, "post_id": p["id"]} for p in new]
    assert settle_regeneration(state, ids, results, len(results), by_index) is False
    return {p["id"]: state[f"_pending_post:{p['id']}"] for p in new}


@pytest.mark.parametrize("by_index", [False, True])
def test_a_scheduled_posts_time_stays_with_its_own_new_version(by_index):
    new = [_post("n1"), _post("n2")]
    state = _state([_post("p1"), _post("p2", saved_draft_id="d2", placed_at=MONDAY)], new)
    made = _settle(state, new, by_index)
    assert "saved_draft_id" not in made["n1"]
    assert made["n2"]["saved_draft_id"] == "d2" and made["n2"]["placed_at"] == MONDAY
    assert state[KEPT_ENTRIES_KEY] == []


def test_a_published_first_post_shifts_no_later_slot(monkeypatch):
    monkeypatch.setattr(regeneration, "_settled_entries", lambda state, targets: ["p1"])
    new = [_post("n1"), _post("n2"), _post("n3")]
    state = _state([_post("p1", saved_draft_id="d1"), _post("p2", saved_draft_id="d2", placed_at=MONDAY),
                    _post("p3", saved_draft_id="d3", placed_at=FRIDAY)], new)
    made = _settle(state, new)
    assert "saved_draft_id" not in made["n1"]
    assert [made[n]["saved_draft_id"] for n in ("n2", "n3")] == ["d2", "d3"]
    assert [made[n]["placed_at"] for n in ("n2", "n3")] == [MONDAY, FRIDAY]


def test_the_recreate_button_pairs_the_same_way():
    """The button archives its board first (``carry_archived_entries``)."""
    archived = [{**p, "archived_at": MONDAY} for p in (_post("p1"), _post("p2", saved_draft_id="d2"))]
    state = _state([], [_post("n1"), _post("n2")], archived_posts=archived)
    left = carry_archived_entries(state, ["p1", "p2"], [{"success": True, "post_id": n} for n in ("n1", "n2")], True)
    assert left == []
    assert "saved_draft_id" not in state["_pending_post:n1"]
    assert state["_pending_post:n2"]["saved_draft_id"] == "d2"


@pytest.fixture
def copied(monkeypatch):
    """The media copy with no database: every shadow holds a photo; a copy's id names the shadow it came from."""
    from app import database
    from app.services import media, studio_actions

    copies = {}

    def duplicate(db, user, shadow_id, shadow):
        copies[shadow_id] = SimpleNamespace(id=f"copy of {shadow_id}")
        return None, copies[shadow_id]

    monkeypatch.setattr(database, "SessionLocal", lambda: SimpleNamespace(get=lambda *a: object(), close=lambda: None))
    monkeypatch.setattr(media, "get_post_media", lambda db, post_id: ["photo"])
    monkeypatch.setattr(studio_actions, "duplicate", duplicate)
    return copies


@pytest.mark.parametrize("first", [{}, {"saved_draft_id": "d1"}])
def test_a_photo_stays_with_its_own_new_version(copied, first):
    shadow, new = str(uuid.uuid4()), [_post("n1"), _post("n2")]
    state = _state([_post("p1", **first), _post("p2", db_post_id=shadow)], new, _user_id=str(uuid.uuid4()))
    made = _settle(state, new)
    assert not made["n1"].get("db_post_id")
    assert made["n2"]["db_post_id"] == f"copy of {shadow}"
    assert state["_thread_shadow_sync"] == ["n2"]


def _mixed() -> tuple[dict, list[dict]]:
    """Posts in English, Ukrainian, English; a shared plan writes them language by language."""
    new = [_post("en1", "English"), _post("en2", "English"), _post("uk1", "Ukrainian")]
    targets = [_post("p1", "English"), _post("p2", "Ukrainian", saved_draft_id="d2"),
               _post("p3", "English", saved_draft_id="d3")]
    return _state(targets, new), new


def test_mixed_languages_keep_their_entry_and_their_place():
    state, new = _mixed()
    made = _settle(state, new)
    assert "saved_draft_id" not in made["en1"]
    assert made["uk1"]["saved_draft_id"] == "d2" and made["en2"]["saved_draft_id"] == "d3"
    board = place_pending_posts(state["posts"], [state.pop(f"_pending_post:{p['id']}") for p in new])
    assert [p["id"] for p in board] == ["en1", "uk1", "en2"]


@pytest.mark.parametrize("old, own", [("p1", "en1"), ("p2", "uk1"), ("p3", "en2")])
def test_each_restore_puts_the_old_post_before_its_own_new_version(old, own):
    state, new = _mixed()
    _settle(state, new)
    state["posts"] = place_pending_posts(state["posts"], [state.pop(f"_pending_post:{p['id']}") for p in new])
    assert restore_last_archived_core(state, [old])["restored_count"] == 1
    board = [p["id"] for p in state["posts"]]
    assert board.index(old) + 1 == board.index(own) and len(board) == 4


def test_a_new_carousel_deck_uses_up_its_own_target(copied):
    """The deck takes neither an entry nor a photo, and the next post's stay its own."""
    new = [_post("deck"), _post("n2")]
    stage = {carousel.STAGE_KEY: {"deck": {"mode": "draw"}}}
    state = _state([_post("p1", saved_draft_id="d1"), _post("p2", saved_draft_id="d2")], new, **stage)
    made = _settle(state, new)
    assert "saved_draft_id" not in made["deck"] and made["n2"]["saved_draft_id"] == "d2"
    assert state[KEPT_ENTRIES_KEY] == ["p1"] and [p["id"] for p in state["posts"]] == ["p1"]
    first, second = str(uuid.uuid4()), str(uuid.uuid4())
    targets = [_post("p1", db_post_id=first), _post("p2", db_post_id=second)]
    state = _state(targets, new, _user_id=str(uuid.uuid4()), **stage)
    assert carry_media(state, targets, ["deck", "n2"], pair_targets(state, targets, ["deck", "n2"])) == ["n2"]
    assert state["_pending_post:n2"]["db_post_id"] == f"copy of {second}"


def test_other_counts_pair_none():
    """Three made one, or one made three: nothing says whose each new post is; the saved target's entry still
    finds a new post (``test_saved_entry_and_network_edit``)."""
    targets = [_post("p1"), _post("p2", saved_draft_id="d2")]
    state = _state(targets, [_post("n1")])
    assert pair_targets(state, targets, ["n1"]) == {}
    assert _settle(state, [_post("n1")])["n1"]["saved_draft_id"] == "d2"
