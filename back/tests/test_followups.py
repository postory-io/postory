"""The follow-ups found while was built and QA'd.

1. ``quote_numbers`` read "1,000" as {1, 0}: "make post 1 1,000 characters long" lost its length,
   the refusal never ran and the reply claimed 1,000 characters for a 277-character post.
2. "Updated post 1: longer post" for a post that went 268 -> 262: the planner's note, written before
   the writer ran — a length asked for is said as the real numbers.
3. A chat archive then "Restore it" (SCHEDULE's restore) brought the card back without its shadow.
4. A card's Remove refused for a delivery out right now said "Cancel it in Calendar": its own code.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.agents.shared.turn_quotes import quote_numbers
from tests.factories import make_post, make_publish_task, make_scheduled_post, make_x_connection
from tests.factories.adk_sessions import fake_adk, make_session_post, make_session_state  # noqa: F401
from tests.factories.credits import make_credit_purchase
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)


# --- 1 ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("quote, numbers", [
    ("1,000 characters", {1000}),
    ("make post 1 1,000 characters long", {1, 1000}),
    ("12,500 chars", {12500}),
    ("1 000 characters", {1000}),       # a no-break space groups
    ("1,000,000", {1000000}),
    ("under 200", {200}),
    ("posts 1,2,3", {1, 2, 3}),               # a list stays a list
    ("1, 2 and 3", {1, 2, 3}),
    ("posts 10,11,120", {10, 11, 120}),       # a group run that continues a list
    ("post 1 280 characters", {1, 280}),      # a plain space never groups
    ("1,00", {1, 0}),
])
def test_a_thousands_group_is_one_number_and_a_list_stays_a_list(quote, numbers):
    assert quote_numbers(quote) == numbers


def test_a_length_written_with_a_comma_reaches_the_refusal():
    from app.agents.graph.pipeline.length_cap import unreachable_length
    from app.agents.graph.pipeline.planner import char_limit_quoted

    message = "Make post 1 1,000 characters long"
    state = {"social_connection_platform": "bluesky", "_turn_message": message,
             "posts": [{"id": "p1", "post": "x" * 280, "parts": None, "content_platform": "bluesky"}]}

    assert char_limit_quoted(state, 1000, "1,000 characters long")  # kept: before, dropped as {1, 0}
    assert unreachable_length(state, 1000, ["p1"]).startswith("Bluesky allows 300 characters per post")


# --- 2 ---------------------------------------------------------------------------------------------

def test_an_edit_that_asked_a_length_says_the_real_lengths_not_the_planners_guess():
    from app.agents.graph.pipeline.schemas import EditOperation
    from app.agents.graph.pipeline.turn_headline import edit_done, edit_headline

    state = {"posts": [{"id": "a", "post": "a", "parts": None}]}
    op = EditOperation(post_id="a", op="rewrite", instruction="Make it about 295 characters",
                       change_note="longer post")

    shrank = [{"success": True, "kind": "updated", "post_id": "a", "lengths": [268, 262]}]
    assert edit_headline(state, edit_done(state, [op], shrank)) == "Updated post 1: now 262 characters (was 268)."
    no_length = [{"success": True, "kind": "updated", "post_id": "a"}]
    assert edit_headline(state, edit_done(state, [op], no_length)) == "Updated post 1: longer post."


# --- 3, 4: the calendar ------------------------------------------------------------------------------

LATER = timedelta(days=1)


def _scheduled_card(db, user):
    """A card whose saved draft has one queued delivery, with its own shadow (``db_post_id``)."""
    x = make_x_connection(db, user)
    make_credit_purchase(db, user, credits=50)
    draft = make_post(db, user, content="hello", status="scheduled", social_connection_id=x.id)
    shadow = make_post(db, user, content="hello", status="session_shadow", social_connection_id=x.id)
    row = make_scheduled_post(db, user, draft, x, status="pending", scheduled_at=datetime.now(timezone.utc) + LATER)
    db.commit()
    card = make_session_post(post="hello", social_connection_id=str(x.id), saved_draft_id=str(draft.id),
                             db_post_id=str(shadow.id))
    return card, draft, shadow, row, x


@pytest.mark.integration
def test_a_chat_archive_then_restore_it_keeps_the_cards_shadow(db, user, fake_redis):
    from app.agents.graph.pipeline.manage_archive import archive_with_deliveries
    from app.agents.graph.pipeline.schedule_ops import _Run, take_board_posts
    from app.agents.graph.pipeline.schedule_schemas import ScheduleOp
    from app.models.scheduled_post import ScheduledPost

    card, draft, shadow, row, x = _scheduled_card(db, user)
    state = {"posts": [card], "archived_posts": [], "_user_id": str(user.id)}
    assert asyncio.run(archive_with_deliveries(state, card["id"]))["success"] is True
    assert state["archived_posts"][0]["cancelled_delivery_post_ids"] == [str(draft.id)]

    db.expire_all()
    run = _Run(db, user, state)  # "Restore it": SCHEDULE's restore of the archived calendar post
    run.op_restore(ScheduleOp(action="restore"), "calendar",
                   {"kind": "archived", "post_id": str(draft.id), "connection_ids": [str(x.id)]})

    [board] = take_board_posts(run.results)
    assert board["saved_draft_id"] == str(draft.id)
    assert board["db_post_id"] == str(shadow.id)  # was None: a later Remove missed the shadow's delivery
    assert state["archived_posts"] == []
    assert state["selected_post_id"] == board["id"] == run.results[0]["session_post_id"]  # Was None
    db.expire_all()
    assert db.get(ScheduledPost, row.id).status == "pending"


@pytest.mark.integration
def test_a_remove_during_a_publish_now_says_it_is_publishing_by_its_code(
        client, db, fake_adk, user, as_user, fake_redis):
    x = make_x_connection(db, user)
    draft = make_post(db, user, content="hello", status="draft", social_connection_id=x.id)
    make_publish_task(db, user, post=draft, connection=x, status="pending")
    db.commit()
    card = make_session_post(post="hello", social_connection_id=str(x.id), saved_draft_id=str(draft.id))
    sid = fake_adk.seed(user.id, state=make_session_state(posts=[card], _user_id=str(user.id)))

    resp = client.delete(f"/api/sessions/{sid}/posts/{card['id']}", headers=as_user)

    assert resp.status_code == 409, resp.text
    assert resp.json()["code"] == "delivery_publishing"  # was pending_delivery: "Cancel it in Calendar"


@pytest.mark.integration
def test_a_restore_by_words_keeps_the_cards_account_when_its_draft_has_none(db, user, fake_redis):
    """A post written on no account and scheduled by naming one has a draft with no account;
    restored by words it came back on no account, and the next archive offer named the chat's other one."""
    from app.agents.graph.pipeline.manage_archive import archive_with_deliveries
    from app.agents.graph.pipeline.schedule_ops import _Run, take_board_posts
    from app.agents.graph.pipeline.schedule_schemas import ScheduleOp

    card, draft, _shadow, _row, x = _scheduled_card(db, user)
    draft.social_connection_id = None
    db.commit()
    state = {"posts": [card], "archived_posts": [], "_user_id": str(user.id)}
    assert asyncio.run(archive_with_deliveries(state, card["id"]))["success"] is True

    db.expire_all()
    run = _Run(db, user, state)
    run.op_restore(ScheduleOp(action="restore"), "calendar",
                   {"kind": "archived", "post_id": str(draft.id), "connection_ids": [str(x.id)]})

    [board] = take_board_posts(run.results)
    assert board["social_connection_id"] == str(x.id)
    assert state["selected_post_id"] == board["id"]


@pytest.mark.integration
def test_a_restore_by_words_of_a_post_on_no_account_takes_its_deliverys_account(db, user, fake_redis):
    """A post written on no account and scheduled by naming X has no account on its card
    or its draft — only on its delivery. Restored by words it came back on none (content_platform None),
    and the next "delete it" offer named the chat's LinkedIn with no time."""
    from app.agents.graph.pipeline.archive_offer import board_entry
    from app.agents.graph.pipeline.manage_archive import archive_with_deliveries
    from app.agents.graph.pipeline.schedule_ops import _Run, take_board_posts
    from app.agents.graph.pipeline.schedule_schemas import ScheduleOp
    from tests.factories.connections import make_linkedin_connection

    card, draft, _shadow, row, x = _scheduled_card(db, user)
    linkedin = make_linkedin_connection(db, user)
    draft.social_connection_id = None
    db.commit()
    card["social_connection_id"] = None
    state = {"posts": [card], "archived_posts": [], "_user_id": str(user.id),
             "social_connection_id": str(linkedin.id)}  # the chat's own account is LinkedIn
    assert asyncio.run(archive_with_deliveries(state, card["id"]))["success"] is True

    db.expire_all()
    run = _Run(db, user, state)
    run.op_restore(ScheduleOp(action="restore"), "calendar",
                   {"kind": "archived", "post_id": str(draft.id), "connection_ids": []})

    [board] = take_board_posts(run.results)
    assert board["social_connection_id"] == str(x.id)  # was None
    assert board["content_platform"] == "x"  # was None
    entry = board_entry(state, board)  # the next "delete it" offer's line
    assert entry["connection_ids"] == [str(x.id)]  # was the chat's LinkedIn
    assert entry["status"] == "scheduled" and entry["at"] == run.results[0]["at"]  # was no time
    assert entry["at"] is not None


@pytest.mark.integration
def test_publish_now_of_a_post_on_no_account_queued_on_one_takes_that_account(db, user, fake_redis, monkeypatch):
    """Minor: "publish it now" on a board post with no account of its own, queued on one
    account, offers that account (the best guess), never "which X account?" nor the chat's own."""
    from app.agents.graph.pipeline.schedule_ops import _Run
    from app.agents.graph.pipeline.schedule_schemas import ScheduleOp
    from app.services import studio_publish
    from tests.factories.connections import make_linkedin_connection

    card, draft, _shadow, _row, x = _scheduled_card(db, user)
    linkedin = make_linkedin_connection(db, user)
    draft.social_connection_id = None
    db.commit()
    card["social_connection_id"] = None
    state = {"posts": [card], "_user_id": str(user.id), "social_connection_id": str(linkedin.id)}
    offered: list = []
    monkeypatch.setattr(studio_publish, "offer",
                        lambda db, user, post, accounts, **kw: offered.append(list(accounts)) or ([], None))

    _Run(db, user, state).op_publish_now(ScheduleOp(action="publish_now"), "board", card)

    assert offered == [[str(x.id)]]  # was [linkedin]: the chat's account, the post never queued there
