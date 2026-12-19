"""Which photo an unnumbered reference means — one rule in every photo list a
model reads, and the newest live photo marked by code (a fact; the model resolves the words)."""

from __future__ import annotations

from app.agents.graph.pipeline import photo_notes
from app.agents.graph.pipeline.photo_notes import WHICH_PHOTO


def _state(numbers=(1, 2), *, sent=(), removed=()):
    return {
        "chat_photos": [{"n": n, "id": f"id-{n}", "url": f"https://cdn/{n}.png", "mime": "image/png",
                         "r2_key": f"u/{n}.png"} for n in numbers],
        "chat_photos_removed": [f"id-{n}" for n in removed],
        "_turn_meta": {"photos": [f"id-{n}" for n in sent]},
        "_chat_photo_notes": {f"id-{n}": {"summary": f"a mug ({n})", "failed": False} for n in numbers},
    }


def _blocks(state):
    return {
        "photos_block": photo_notes.photos_block(state),
        "router": photo_notes.photos_router_lines(state),
        "planner": photo_notes.photos_planner_block(state),
    }


def test_every_list_carries_the_rule_once_and_marks_the_newest():
    for name, text in _blocks(_state((1, 2, 3))).items():
        assert text.count(WHICH_PHOTO) == 1, name
        assert text.count("(newest)") == 1 + WHICH_PHOTO.count("(newest)"), name
        assert "3 (newest)" in text and "2 (newest)" not in text, name


def test_the_newest_is_the_highest_live_number_and_sent_now_stays_first():
    state = _state((1, 2, 3), sent=(2,), removed=(3,))
    assert photo_notes.newest_number(state) == 2
    for name, text in _blocks(state).items():
        assert "2 (SENT NOW with this message) (newest)" in text, name
    assert photo_notes.newest_number(_state(())) is None
    assert all(text == "" for text in _blocks(_state(())).values())
