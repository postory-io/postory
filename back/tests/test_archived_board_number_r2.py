"""Round 2: "restore post N" names the card that was board post N on every archive path.

1. A card archived while its publish was queued is no ARCHIVED IN THIS CHAT line: its saved draft is archived
   in the calendar, so its line is the calendar's. That line now carries the board number too, once per post.
2. ``settle_board`` archiving several posts in one turn read each place after the earlier removals, so every
   card past the first was one number off (its "was board post N" and where restore put it).
"""

from __future__ import annotations

import asyncio

import pytest

from tests.factories import make_x_connection
from tests.factories.adk_sessions import make_session_post
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)


def _numbered(listing: list[dict]) -> dict[int, str]:
    from app.agents.graph.pipeline.schedule_targets import _calendar_block

    lines = _calendar_block(listing, {}).splitlines()
    return {n: next(line for line in lines if line.startswith(f"[{n}]")) for n in range(1, len(listing) + 1)}


def test_an_archived_calendar_line_of_a_card_names_the_board_post_it_was_once():
    from app.agents.graph.pipeline.schedule_more_ops import CHAT_ARCHIVED
    from app.agents.graph.pipeline.schedule_targets import mark_archived_board_numbers

    state = {"archived_posts": [
        {"id": "card2", "saved_draft_id": "d2", "cancelled_delivery_post_ids": ["d2", "shadow2"], "restore_index": 1},
        {"id": "card9", "saved_draft_id": "d9", "restore_index": 0, "original_post_id": "snap"},  # an edit's history
        {"id": "card7", "saved_draft_id": "d7"},  # archived before places were kept
    ]}
    listing = [
        {"post_id": "d2", "kind": "draft", "at": None, "preview": "still a draft line"},
        {"found": True, "post_id": "d2", "kind": "archived", "at": "2026-11-30T10:00:00+00:00", "preview": "Tea"},
        {"found": True, "post_id": "d2", "kind": "archived", "at": "2026-12-01T10:00:00+00:00", "preview": "Tea"},
        {"found": True, "post_id": "shadow2", "kind": "archived", "at": None, "preview": "Tea"},
        {"found": True, "post_id": "d9", "kind": "archived", "at": None, "preview": "Snap"},
        {"found": True, "post_id": "d7", "kind": "archived", "at": None, "preview": "Old"},
        {"post_id": "c1", "kind": "archived", CHAT_ARCHIVED: True, "at": None, "preview": "Roses", "was_board_n": 1},
    ]
    marked = mark_archived_board_numbers(state, listing)
    assert [i.get("was_board_n") for i in marked] == [None, 2, None, None, None, None, 1]
    lines = _numbered(marked)
    assert "post_id=d2 (was board post 2):" in lines[2] and "ARCHIVED" in lines[2]
    assert sum("was board post 2" in line for line in lines.values()) == 1
    assert "post_id=c1 (was board post 1):" in lines[7]
    # A second pass (a search extended the list) neither doubles nor moves a mark.
    assert mark_archived_board_numbers(state, marked) == marked


def test_settle_board_takes_every_place_from_the_board_before_any_card_leaves():
    from app.agents.graph.pipeline.schedule_board import settle_board
    from app.services.post_restore_order import insert_restored_post

    posts = [make_session_post(id=f"s{n}", saved_draft_id=f"d{n}") for n in (1, 2, 3, 4)]
    state = {"posts": posts, "archived_posts": []}
    settle_board(state, [{"op": "delete", "ok": True, "code": "archived", "post_id": pid,
                          "params": {"cancelled": [], "cancelled_post_ids": [pid]}} for pid in ("d2", "d3")])
    assert [p["id"] for p in state["posts"]] == ["s1", "s4"]
    cards = {c["id"]: c for c in state["archived_posts"]}
    assert (cards["s2"]["restore_index"], cards["s3"]["restore_index"]) == (1, 2)
    assert (cards["s2"]["restore_before_id"], cards["s3"]["restore_before_id"]) == ("s3", "s4")

    board = list(state["posts"])
    insert_restored_post(board, dict(cards["s3"]))
    insert_restored_post(board, dict(cards["s2"]))
    assert [p["id"] for p in board] == ["s1", "s2", "s3", "s4"]


@pytest.mark.integration
def test_the_list_step_lists_a_cards_archived_draft_with_its_board_number(db, user, fake_redis):
    from app.agents.graph.pipeline.schedule import _accounts
    from tests.factories.posts import make_post

    x = make_x_connection(db, user)
    draft = make_post(db, user, content="Tea brewing at dawn", status="archived", social_connection_id=x.id)
    card = make_session_post(post="Tea brewing at dawn", social_connection_id=str(x.id), saved_draft_id=str(draft.id),
                             cancelled_delivery_ids=[], cancelled_delivery_post_ids=[str(draft.id)], restore_index=2,
                             archived_at="2026-11-24T01:00:00+00:00")
    state = {"_user_id": str(user.id), "posts": [], "archived_posts": [card],
             "_connected_accounts": [{"id": str(x.id), "platform": x.platform, "username": x.platform_username}]}
    listing, _names = _accounts(str(user.id), state)  # not last acted, never searched: listed still
    lines = [i for i in listing if i.get("post_id") == str(draft.id)]
    assert len(lines) == 1 and lines[0]["kind"] == "archived" and lines[0]["was_board_n"] == 3
    assert not [i for i in listing if i.get("post_id") == card["id"]]  # no second, ARCHIVED IN THIS CHAT line


@pytest.mark.integration
def test_restore_post_n_of_a_queued_cards_archived_draft_puts_it_back_in_its_place(db, user, fake_redis):
    """The walk's case: board post 2 queued, archived (its draft archived, its publish cancelled), then "restore
    post 2" — the calendar line says it was board post 2 and the restore puts the card back as post 2, re-armed."""
    from datetime import datetime, timedelta, timezone

    from app.agents.graph.pipeline.manage_archive import archive_with_deliveries
    from app.agents.graph.pipeline.schedule import _accounts
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY, _Run, take_board_posts
    from app.agents.graph.pipeline.schedule_schemas import ScheduleOp
    from app.services.post_restore_order import insert_restored_post
    from tests.factories import make_post, make_scheduled_post
    from tests.factories.credits import make_credit_purchase

    x = make_x_connection(db, user)
    make_credit_purchase(db, user, credits=50)
    draft = make_post(db, user, content="Black tea, strong", status="scheduled", social_connection_id=x.id)
    make_scheduled_post(db, user, draft, x, status="pending", scheduled_at=datetime.now(timezone.utc) + timedelta(days=3))
    db.commit()
    a, c = (make_session_post(post=t, social_connection_id=str(x.id)) for t in ("Green tea", "Oolong"))
    card = make_session_post(post="Black tea, strong", social_connection_id=str(x.id), saved_draft_id=str(draft.id))
    state = {"posts": [a, card, c], "archived_posts": [], "_user_id": str(user.id),
             "_connected_accounts": [{"id": str(x.id), "platform": x.platform, "username": x.platform_username}]}
    assert asyncio.run(archive_with_deliveries(state, card["id"]))["success"] is True

    listing, _names = _accounts(str(user.id), state)
    [n] = [n for n, i in enumerate(listing, 1) if i.get("was_board_n") == 2]
    assert listing[n - 1]["post_id"] == str(draft.id) and listing[n - 1]["kind"] == "archived"

    state[SCHEDULE_LIST_KEY] = listing
    db.expire_all()  # the archive ran on its own session
    run = _Run(db, user, state)
    run.run(ScheduleOp(action="restore", list="calendar", position=n))
    [result] = run.results
    assert (result["code"], result["ok"]) == ("restored", True)
    posts = list(state["posts"])
    for post in take_board_posts(run.results):  # schedule_apply_node's merge
        insert_restored_post(posts, post)
    assert [p["post"] for p in posts] == ["Green tea", "Black tea, strong", "Oolong"]
    assert posts[1]["saved_draft_id"] == str(draft.id) and posts[1]["placement"]["state"] == "scheduled"
