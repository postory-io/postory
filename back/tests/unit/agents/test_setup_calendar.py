"""A card's setup on a calendar post that is not on this chat's board.

The setup ops' post is resolved like any schedule op's (the numbered calendar list); a calendar post not on the
board is opened onto it by the ``open`` op's own path and the change applies there through the card's write path,
in the same turn — one writer for calendar posts. A day naming several posts asks which; a post that went out is
refused with its reason and nothing opens; the undo of such a turn puts the setup back and keeps the card on the
board (no archive offer for a post the user had before the turn).
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.agents.graph.pipeline.manage_undo import run_undo
from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY, SCHEDULE_LIST_KEY, run_plan, take_board_posts
from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
from app.agents.graph.pipeline.schedule_setup_ops import OPENED_FOR_SETUP
from app.agents.graph.pipeline.schedule_targets import day_choices
from app.agents.graph.pipeline.setup_undo import TURN_SETUP_UNDO_KEY
from app.agents.tools.post_undo import LAST_CHANGE_KEY, change_delta, undo_targets
from app.models.scheduled_post import ScheduledPost
from app.services.post_variants import draft_target_ids
from tests.factories import make_post, make_scheduled_post, make_user, make_x_connection
from tests.factories.connections import make_threads_connection

pytestmark = pytest.mark.db

LATER = (datetime.now(timezone.utc) + timedelta(days=8)).replace(hour=10, minute=0, second=0, microsecond=0)


@pytest.fixture()
def user(db):
    u = make_user(db)
    db.commit()
    return u


def _accounts(*conns) -> list[dict]:
    return [{"id": str(c.id), "platform": c.platform, "username": c.platform_username} for c in conns]


def _item(post, conn, kind="scheduled", row=None, at=LATER, preview="hello") -> dict:
    return {"kind": kind, "post_id": str(post.id), "scheduled_post_id": str(row.id) if row else None,
            "connection_id": str(conn.id), "connection_ids": [str(conn.id)], "at": at.isoformat(),
            "status": "pending" if kind == "scheduled" else None, "preview": preview}


def _state(user, main, listing, *conns, posts=None, message="") -> dict:
    return {"_turn_message": message, "_timezone": "UTC", "social_connection_id": str(main.id),
            "_user_id": str(user.id), "posts": list(posts or []), "_connected_accounts": _accounts(*conns),
            SCHEDULE_ACCOUNTS_KEY: {str(c.id): c.platform for c in conns}, SCHEDULE_LIST_KEY: listing}


def _run(user, state, *ops):
    return run_plan(str(user.id), state, SchedulePlan.model_validate({"operations": list(ops)}))[0]


def _scheduled_x_post(db, user, x, th=None):
    settings = {str(th.id): {"target": True}} if th else {}
    post = make_post(db, user, content="hello", status="scheduled", social_connection_id=x.id,
                     per_connection_settings=settings)
    row = make_scheduled_post(db, user, post, x, status="pending", scheduled_at=LATER)
    db.commit()
    return post, row


def test_a_calendar_post_is_opened_and_its_setting_set_in_one_turn(db, user):
    """"Only people I follow can reply on my Friday X post" from another chat: the post opens onto the board,
    the setting lands on that card and its saved draft, the queued delivery stays — and the board gains it once."""
    x = make_x_connection(db, user, platform_username="me_x")
    post, row = _scheduled_x_post(db, user, x)
    msg = "only people I follow can reply on my Friday X post"
    state = _state(user, x, [_item(post, x, row=row)], x, message=msg)

    results = _run(user, state, {"action": "set_settings", "list": "calendar", "position": 1, "settings": [
        {"key": "reply_settings", "value": '"following"', "value_quote": "only people I follow can reply",
         "network": "x"}]})

    assert [(r["op"], r["code"]) for r in results] == [("open", "opened"), ("set_settings", "setting_set")]
    [board] = state["posts"]
    assert board["saved_draft_id"] == str(post.id) and board[OPENED_FOR_SETUP] is True
    assert board["per_connection_settings"][str(x.id)]["reply_settings"] == "following"
    assert results[1]["session_post_id"] == board["id"] == results[0]["session_post_id"]
    assert take_board_posts(results) == []  # already on the board: the apply node adds it no second time
    db.expire_all()
    assert post.per_connection_settings[str(x.id)]["reply_settings"] == "following"
    assert db.get(ScheduledPost, row.id).status == "pending"
    [undo] = state[TURN_SETUP_UNDO_KEY]
    assert undo["post_id"] == board["id"]


def test_an_open_op_then_a_setup_op_on_the_same_calendar_post_changes_the_one_card(db, user):
    """The planner may emit ``open`` first: the setup op finds that card, never opens a second one."""
    x = make_x_connection(db, user, platform_username="me_x")
    th = make_threads_connection(db, user, platform_username="me_th")
    post, row = _scheduled_x_post(db, user, x)
    state = _state(user, x, [_item(post, x, row=row)], x, th, message="open my Friday post and add Threads")

    results = _run(user, state, {"action": "open", "list": "calendar", "position": 1},
                   {"action": "set_accounts", "accounts_mode": "add", "list": "calendar", "position": 1,
                    "connection_ids": [str(th.id)]})

    assert [(r["op"], r["code"]) for r in results][-1] == ("set_accounts", "accounts_set")
    assert len(state["posts"]) == 1 and take_board_posts(results) == []
    db.expire_all()
    assert draft_target_ids(post) == [str(x.id), str(th.id)]


def test_a_day_with_two_posts_asks_which_for_a_setup_op(db, user):
    """"Set the topic on my Friday post" with two on Friday: which one, nothing changed."""
    x = make_x_connection(db, user)
    one, row1 = _scheduled_x_post(db, user, x)
    two, row2 = _scheduled_x_post(db, user, x)
    listing = [_item(one, x, row=row1), _item(two, x, row=row2, at=LATER + timedelta(hours=3), preview="other")]
    state = _state(user, x, listing, x)
    op = SchedulePlan.model_validate({"operations": [{
        "action": "set_settings", "list": "calendar", "position": 1, "ref_date": LATER.date().isoformat(),
        "named_by": "kind", "settings": [{"key": "reply_settings", "value": '"following"', "network": "x"}]}]})

    assert len(day_choices(state, op.operations)) == 2


def test_a_published_calendar_post_is_refused_with_its_reason_and_nothing_opens(db, user):
    x = make_x_connection(db, user, platform_username="me_x")
    post = make_post(db, user, content="hello", status="published", social_connection_id=x.id)
    db.commit()
    state = _state(user, x, [_item(post, x, kind="published", at=LATER - timedelta(days=10))], x,
                   message="remove X from my last post")

    results = _run(user, state, {"action": "set_accounts", "accounts_mode": "remove", "list": "calendar",
                                 "position": 1, "connection_ids": [str(x.id)]},
                   {"action": "schedule_next_slot", "list": "calendar", "position": 1})

    assert (results[0]["op"], results[0]["code"]) == ("change", "went_out")
    assert state["posts"] == [] and not state.get(TURN_SETUP_UNDO_KEY)
    from app.agents.graph.schedule_refusals import refusal_line

    line = refusal_line(state, results[0], False)
    assert "already went out" in line and "can't be changed" in line, line


def test_the_undo_of_open_plus_setup_restores_the_setup_and_keeps_the_card(db, user):
    """The turn's record folds the setup beside the open; undo puts the setting back on the card and the draft,
    and offers no archive of the post the user had before the turn."""
    x = make_x_connection(db, user, platform_username="me_x")
    post, row = _scheduled_x_post(db, user, x)
    state = _state(user, x, [_item(post, x, row=row)], x, message="only people I follow can reply")
    _run(user, state, {"action": "set_settings", "list": "calendar", "position": 1, "settings": [
        {"key": "reply_settings", "value": '"following"', "value_quote": "only people I follow can reply",
         "network": "x"}]})
    [board] = state["posts"]

    delta = change_delta({"posts": [], "archived_posts": []}, state["posts"], state.get("archived_posts") or [],
                         setup=state[TURN_SETUP_UNDO_KEY])
    record = delta[LAST_CHANGE_KEY]
    assert record["added"] == [] and [e["post_id"] for e in record["setup"]] == [board["id"]]
    state[LAST_CHANGE_KEY] = record
    assert undo_targets(state)["archive"] == []

    result = asyncio.run(run_undo(state))

    assert result["success"], result
    assert result["to_archive"] == []
    [card] = state["posts"]
    assert card["id"] == board["id"]
    assert "reply_settings" not in (card["per_connection_settings"].get(str(x.id)) or {})
    db.expire_all()
    assert "reply_settings" not in ((post.per_connection_settings or {}).get(str(x.id)) or {})
    assert db.get(ScheduledPost, row.id).status == "pending"


def test_a_plain_open_keeps_its_archive_offer_on_undo():
    """Only a setup op's open is kept: a plain "open it" then "undo" is unchanged (the added card's offer)."""
    posts = [{"id": "c1", "saved_draft_id": "d1"}]
    delta = change_delta({"posts": []}, posts, [], setup=[])
    assert delta[LAST_CHANGE_KEY]["added"] == ["c1"]
