""""…"
the planner read ``drafts`` and the posts were saved undated, the week
dropped; the English twin read ``free_slots`` and dated them. A first day the user
named (``placement_from``, its words this turn's) makes plain drafts dated slot drafts,
whichever the planner chose: the period is held by code, not by one model's reading.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.agents.graph.pipeline.create_place import placement_lines
from app.services.studio_placement import resolve

UK = "Сплануй 3 пости на наступний тиждень про поїздку до Львова і збережи їх як чернетки в календарі"


def _state(message: str) -> dict:
    return {"_turn_message": message, "_timezone": "Europe/Kyiv", "posts": []}


def test_drafts_for_a_named_week_are_dated_drafts():
    got = resolve(_state(UK), {"placement": "drafts", "placement_quote": "збережи їх як чернетки в календарі",
                               "placement_from": "2030-11-25", "placement_from_quote": "на наступний тиждень"})
    assert got["kind"] == "free_slots" and got["after"] is not None and got["from_ok"] is True
    assert "before" not in got  # an open start: no end


def test_a_named_week_ends_on_its_sunday():
    """The English twin spread "next week" to Mon Nov 30 – Dec 4 once the week filled up."""
    got = resolve(_state(UK), {"placement": "drafts", "placement_quote": "збережи їх як чернетки в календарі",
                               "placement_from": "2030-11-25", "placement_until": "2030-12-01",
                               "placement_from_quote": "на наступний тиждень"})
    assert got["before"] == datetime(2030, 12, 1, 22, 0, tzinfo=timezone.utc)  # Dec 2, 00:00 Kyiv
    late = resolve(_state(UK), {"placement": "free_slots", "placement_quote": "збережи їх як чернетки в календарі",
                                "placement_from": "2030-11-25", "placement_until": "2030-11-20",
                                "placement_from_quote": "на наступний тиждень"})
    assert "before" not in late  # an end before the start is no end


def test_the_reply_names_the_week_and_what_did_not_fit():
    state = _state(UK)
    since = {"from": "2030-11-24T22:00:00+00:00", "until": "2030-11-30T22:00:00+00:00"}
    lines = placement_lines(state, [
        {"op": "place", "code": "no_free_slot", "params": {"count": 1, **since}},
        {"op": "place", "code": "draft_saved", "at": "2030-11-26T10:00:00+00:00", "board_n": 1,
         "params": {"slot": True, **since}},
        {"op": "place", "code": "draft_saved", "board_n": 2, "params": since},
    ])
    assert lines[0].startswith("Placed 1 draft in your free slots from Nov 25, 2030 to Dec 1, 2030:")
    assert "No free slot from Nov 25, 2030 to Dec 1, 2030 for 1 of them" in " ".join(lines)
    assert not any(line.startswith("Saved") for line in lines)  # said once, by the no-slot line


def test_drafts_with_no_day_stay_plain_drafts():
    msg = "Write 3 posts and save them to drafts"
    got = resolve(_state(msg), {"placement": "drafts", "placement_quote": "save them to drafts"})
    assert got["kind"] == "drafts" and got["after"] is None


def test_a_day_not_in_this_turn_does_not_date_them():
    msg = "Write 3 posts and save them to drafts"
    got = resolve(_state(msg), {"placement": "drafts", "placement_quote": "save them to drafts",
                                "placement_from": "2030-11-25", "placement_from_quote": "for next week"})
    assert got["kind"] == "drafts"
