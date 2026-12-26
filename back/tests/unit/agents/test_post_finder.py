"""The agent reaches every post by words, on the real database.

``post_finder.find_posts`` narrows the user's posts by account, status, dates and topic words
(none matching: the same filters' latest posts, ``matched`` False); a post's standing is read
from its deliveries — one that went out is ``published`` though its row says ``archived``.
``schedule.run_search`` appends the candidates to the numbered CALENDAR list, where the next
plan acts on them: a restore brings an archived post back, and a post that went out answers
when and where it did instead of moving. No model is called.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.agents.graph.pipeline.schedule import run_search
from app.agents.graph.pipeline.schedule_ops import SCHEDULE_FOUND_KEY, SCHEDULE_LIST_KEY, run_plan
from app.agents.graph.pipeline.schedule_schemas import PostSearch, SchedulePlan
from app.models.post import Post
from app.services.post_finder import find_posts
from tests.factories import make_credit_purchase, make_post, make_scheduled_post, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from app.agents.graph.reply_language import unmark  # code's quote marks

pytestmark = pytest.mark.db


@pytest.fixture()
def chat(db, fake_redis):  # noqa: F811
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    connection = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    db.commit()
    return user, connection


def _published(db, user, connection, content: str) -> Post:
    post = make_post(db, user, social_connection_id=connection.id, content=content, status="archived")
    when = datetime.now(timezone.utc) - timedelta(days=3)
    make_scheduled_post(db, user, post, connection, scheduled_at=when, status="published", published_at=when)
    return post


def _state(connection, message: str) -> dict:
    return {"_turn_message": message, "_timezone": "UTC", "social_connection_id": str(connection.id),
            "posts": [], SCHEDULE_LIST_KEY: []}


def test_the_finder_reads_deliveries_and_falls_back_from_unmatched_words(db, chat):
    user, connection = chat
    gone = _published(db, user, connection, "Coffee tips for mornings")
    shelved = make_post(db, user, social_connection_id=connection.id, content="Tea notes", status="archived")
    far = make_post(db, user, social_connection_id=connection.id, content="Coffee launch plan",
                    event_date=datetime.now(timezone.utc) + timedelta(days=60))
    db.commit()

    items, matched = find_posts(db, user, keywords=["coffee"])
    assert matched and {i["post_id"]: i["kind"] for i in items} == {str(gone.id): "published", str(far.id): "draft"}
    published = next(i for i in items if i["post_id"] == str(gone.id))
    assert published["connection_ids"] == [str(connection.id)] and published["at"]

    items, _ = find_posts(db, user, statuses=["archived"])
    assert [i["post_id"] for i in items] == [str(shelved.id)]  # archived by hand; the one that went out is not

    items, matched = find_posts(db, user, statuses=["draft"], keywords=["zebra"])
    assert not matched and [i["post_id"] for i in items] == [str(far.id)]


def test_a_failed_publish_now_is_found_as_failed(db, chat):
    """A Publish now that missed an account (and one that missed all) is a ``failed``
    find, the account it missed named, its kind still what went out."""
    from tests.factories import make_publish_task
    from tests.factories.connections import make_connection

    user, connection = chat
    threads = make_connection(db, user, platform="threads")
    partly = _published(db, user, connection, "Three networks launch")
    make_publish_task(db, user, post=partly, connection=threads, platform="threads", status="failed")
    none_out = make_post(db, user, social_connection_id=connection.id, content="Nothing went out")
    make_publish_task(db, user, post=none_out, connection=connection, status="failed")
    make_post(db, user, social_connection_id=connection.id, content="A plain draft")
    db.commit()

    items, matched = find_posts(db, user, statuses=["failed"])
    found = {i["post_id"]: i for i in items}
    assert matched and set(found) == {str(partly.id), str(none_out.id)}
    assert found[str(partly.id)]["kind"] == "published"
    assert found[str(partly.id)]["failed_connection_ids"] == [str(threads.id)]
    assert found[str(none_out.id)]["kind"] == "draft"


@pytest.mark.parametrize("other", ["pending", "published"])
def test_a_scheduled_post_that_failed_on_one_account_is_found_as_failed(db, chat, other):
    """Failed on X, still queued (or out) on Bluesky: a new chat said it "isn't failed"."""
    from tests.factories.connections import make_connection

    user, connection = chat
    bluesky = make_connection(db, user, platform="bluesky")
    now = datetime.now(timezone.utc)
    post = make_post(db, user, social_connection_id=connection.id, content="Half went out")
    make_scheduled_post(db, user, post, connection, scheduled_at=now - timedelta(hours=2), status="failed")
    when = now + timedelta(days=1) if other == "pending" else now - timedelta(hours=1)
    make_scheduled_post(db, user, post, bluesky, scheduled_at=when, status=other,
                        **({"published_at": when} if other == "published" else {}))
    db.commit()

    items, matched = find_posts(db, user, statuses=["failed"])
    assert matched and [i["post_id"] for i in items] == [str(post.id)]
    assert items[0]["failed_connection_ids"] == [str(connection.id)]
    assert items[0]["connection_ids"] == [str(bluesky.id)]  # what a move or cancel acts on stays the queued one


def test_a_found_archived_post_is_restored(db, chat):
    user, connection = chat
    shelved = make_post(db, user, social_connection_id=connection.id, content="Tea notes", status="archived")
    db.commit()
    state = _state(connection, "restore my tea post from the archive")

    assert run_search(str(user.id), state, PostSearch(statuses=["archived"], keywords=["tea"])) is True
    [n] = state[SCHEDULE_FOUND_KEY]["numbers"]

    results, _ = run_plan(str(user.id), state, SchedulePlan.model_validate(
        {"operations": [{"action": "restore", "list": "calendar", "position": n}]}))

    assert [r["code"] for r in results] == ["restored"], results
    db.expire_all()
    assert db.get(Post, shelved.id).status == "draft"


def test_a_post_that_went_out_says_when_and_where_and_stays(db, chat):
    user, connection = chat
    gone = _published(db, user, connection, "Coffee tips for mornings")
    db.commit()
    state = _state(connection, "move my coffee post to tomorrow")

    assert run_search(str(user.id), state, PostSearch(keywords=["coffee"])) is True
    [n] = state[SCHEDULE_FOUND_KEY]["numbers"]

    results, _ = run_plan(str(user.id), state, SchedulePlan.model_validate({"operations": [
        {"action": "move", "list": "calendar", "position": n, "at_local": "2030-01-01T09:00", "at_quote": "tomorrow"},
        {"action": "restore", "list": "calendar", "position": n},
        {"action": "delete", "list": "calendar", "position": n},
    ]}))

    assert [r["code"] for r in results] == ["went_out", "went_out", "published_stays"], results
    assert results[0]["connection_ids"] == [str(connection.id)] and results[0]["at"]
    db.expire_all()
    assert db.get(Post, gone.id).status == "archived"


def test_a_search_finding_nothing_says_so(db, chat):
    user, connection = chat
    state = _state(connection, "move my zebra post")

    assert run_search(str(user.id), state, PostSearch(keywords=["zebra"])) is False
    assert SCHEDULE_FOUND_KEY not in state


def test_days_that_hold_nothing_fall_back_to_the_topic(db, chat):
    # "move my coffee post to Dec 21": the planner set the new day as where the post is; the
    # search still finds the coffee post on its own day.
    user, connection = chat
    post = make_post(db, user, social_connection_id=connection.id, content="Coffee brewing guide",
                     event_date=datetime.now(timezone.utc) + timedelta(days=40))
    db.commit()
    state = _state(connection, "move my coffee post to Dec 21 at 10:00")
    day = (datetime.now(timezone.utc) + timedelta(days=50)).date().isoformat()

    assert run_search(str(user.id), state, PostSearch(date_from=day, date_to=day, keywords=["coffee"])) is True
    [n] = state[SCHEDULE_FOUND_KEY]["numbers"]
    assert state[SCHEDULE_LIST_KEY][n - 1]["post_id"] == str(post.id)


def test_a_published_post_is_found_whatever_status_the_planner_guessed(db, chat):
    # "Reschedule my marathon post": the planner asked for scheduled posts; the one that went out is
    # found anyway, so the answer says it went out.
    user, connection = chat
    gone = _published(db, user, connection, "Marathon training week 12")
    db.commit()

    items, matched = find_posts(db, user, statuses=["scheduled"], keywords=["marathon"])
    assert matched and [(i["post_id"], i["kind"]) for i in items] == [(str(gone.id), "published")]


def test_a_calendar_post_archived_by_the_offer_comes_back_with_its_publish(db, chat):
    """The chat's archive card of a calendar post archived through the offer carries what
    the archive cancelled, so a MANAGE restore makes it scheduled again in the calendar."""
    import asyncio

    from app.agents.graph.pipeline.archive_offer import _archive_calendar
    from app.agents.graph.pipeline.manage_archive import restore_saved
    from app.models.scheduled_post import ScheduledPost

    user, connection = chat
    post = make_post(db, user, social_connection_id=connection.id, content="Tea notes", status="scheduled")
    row = make_scheduled_post(db, user, post, connection, scheduled_at=datetime.now(timezone.utc) + timedelta(days=5),
                              status="pending")
    db.commit()

    results, [card] = _archive_calendar(str(user.id), [str(post.id)])
    assert results[0]["code"] == "archived" and card["cancelled_delivery_ids"] == [str(row.id)]
    db.expire_all()
    assert db.get(Post, post.id).status == "archived"

    state = {"_user_id": str(user.id), "_timezone": "UTC", "posts": [card]}
    asyncio.run(restore_saved(state, [card["id"]]))
    db.expire_all()
    assert db.get(Post, post.id).status == "scheduled" and db.get(ScheduledPost, row.id).status == "pending"


def test_a_search_the_planner_then_did_nothing_with_names_the_words(fake_redis):  # noqa: F811
    """QA: a search whose candidates the planner left alone ended in "I couldn't tell what to do in
    your calendar"; it says what it looked for."""
    import asyncio

    from app.agents.graph.pipeline.schedule import schedule_apply_node
    from tests.support.fakes.graph import FakeCtx

    state = {"_user_id": "u1", "posts": [], SCHEDULE_LIST_KEY: [],
             SCHEDULE_FOUND_KEY: {"numbers": [1], "matched": False, "keywords": ["marathon", "training"]}}
    summary = asyncio.run(schedule_apply_node(FakeCtx(state), SchedulePlan.model_validate({"operations": []}))).output
    assert summary["error_code"] == "post_not_found"
    assert unmark(summary["error"]) == "I couldn't find a post with “marathon training” on any of your accounts."


def test_the_open_receipt_shows_the_post_as_the_edit_left_it():
    """QA: "find my draft and make it shorter" — the open's receipt card kept the text from before the edit."""
    from app.agents.graph.pipeline.edit_first import EDIT_AFTER_KEY, edit_reply
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY

    receipt = {"kind": "receipt", "action": "opened", "session_post_id": "b1", "preview": "A long text before"}
    state = {EDIT_AFTER_KEY: {"selected": None}, "selected_post_id": "b1", "posts": [{"id": "b1", "post": "Short now"}],
             ACTION_CARDS_LOG_KEY: [{"ts": 1, "cards": [receipt]}]}
    edit_reply(state, "Updated post 1.", True)
    assert state[ACTION_CARDS_LOG_KEY][-1]["cards"][0]["preview"] == "Short now"

    # The edit's text is still staged at the reply (the runner merges it after the turn): that is the text.
    state.update({EDIT_AFTER_KEY: {"selected": None}, "selected_post_id": "b1",
                  "posts": [{"id": "b1", "post": "A long text before"}], "_pending_update:b1": {"content": "Staged short"},
                  ACTION_CARDS_LOG_KEY: [{"ts": 1, "cards": [receipt]}]})
    edit_reply(state, "Updated post 1.", True)
    assert state[ACTION_CARDS_LOG_KEY][-1]["cards"][0]["preview"] == "Staged short"


def test_a_restore_by_words_of_a_post_that_went_out_says_when_and_where(db, chat):
    """QA round 3: "restore my archived marathon post" found the published post (statuses=[archived]
    retried on all), the planner planned nothing and the reply said it found no such post. Every
    post the words matched went out: the answer is when and where, never "couldn't find"."""
    import asyncio

    from app.agents.graph.pipeline.schedule import schedule_apply_node
    from app.agents.graph.schedule_finalize import result_line
    from app.agents.graph.pipeline.schedule_ops import TURN_ACTIONS_KEY
    from tests.support.fakes.graph import FakeCtx

    user, connection = chat
    gone = _published(db, user, connection, "Marathon training week 12")
    db.commit()
    state = {**_state(connection, "restore my archived marathon post"), "_user_id": str(user.id)}
    assert run_search(str(user.id), state, PostSearch(statuses=["archived"], keywords=["marathon"])) is True

    for plan in ({"operations": [], "error_code": "post_not_found", "error": "I couldn't find that post."},
                 {"operations": []}):
        asyncio.run(schedule_apply_node(FakeCtx(state), SchedulePlan.model_validate(plan)))
        [r] = state[TURN_ACTIONS_KEY]
        assert (r["code"], r["post_id"]) == ("went_out", str(gone.id))
        line = result_line(state, r, False)
        assert "already went out on X" in line and "I can make a copy" in line, line

    # Words that also fit a post still to go out: the planner's own answer stands.
    make_post(db, user, social_connection_id=connection.id, content="Marathon playlist", status="draft")
    db.commit()
    state = {**_state(connection, "restore my marathon post"), "_user_id": str(user.id)}
    run_search(str(user.id), state, PostSearch(keywords=["marathon"]))
    out = asyncio.run(schedule_apply_node(FakeCtx(state), SchedulePlan.model_validate(
        {"operations": [], "error_code": "needs_post", "calendar_candidates": state[SCHEDULE_FOUND_KEY]["numbers"]})))
    assert out.output["error_code"] == "needs_post"


def _offer_archived(db, user, connection, content: str, days: float):
    """A scheduled calendar post archived through the chat's archive offer: its card in the chat's archive."""
    from app.agents.graph.pipeline.archive_offer import _archive_calendar

    post = make_post(db, user, social_connection_id=connection.id, content=content, status="scheduled")
    row = make_scheduled_post(db, user, post, connection, scheduled_at=datetime.now(timezone.utc) + timedelta(days=days),
                              status="pending")
    db.commit()
    _, [card] = _archive_calendar(str(user.id), [str(post.id)])
    return post, row, {**card, "archived_at": "2026-11-23T10:00:00"}


def test_restore_it_after_an_offer_archive_schedules_it_again(db, chat):
    """QA round 3: "restore it" after the offer archived a scheduled post went to SCHEDULE's restore,
    which brought a draft back and left its publish cancelled (undo re-armed it). The chat's archive
    card names what the archive cancelled: the restore re-arms it; one archived on the Calendar page
    still comes back as a draft."""
    from app.models.scheduled_post import ScheduledPost
    from app.agents.graph.schedule_finalize import result_line

    user, connection = chat
    post, row, card = _offer_archived(db, user, connection, "Tea notes for Friday", days=5)
    elsewhere = make_post(db, user, social_connection_id=connection.id, content="Tea history", status="archived")
    db.commit()
    state = {**_state(connection, "restore it"), "archived_posts": [card]}
    run_search(str(user.id), state, PostSearch(statuses=["archived"], keywords=["tea"]))
    numbers = {i["post_id"]: n for n, i in enumerate(state[SCHEDULE_LIST_KEY], 1)}

    results, _ = run_plan(str(user.id), state, SchedulePlan.model_validate({"operations": [
        {"action": "restore", "list": "calendar", "position": numbers[str(post.id)]},
        {"action": "restore", "list": "calendar", "position": numbers[str(elsewhere.id)]}]}))

    assert [r["code"] for r in results] == ["restored", "restored"], results
    db.expire_all()
    assert db.get(Post, post.id).status == "scheduled" and db.get(ScheduledPost, row.id).status == "pending"
    assert db.get(Post, elsewhere.id).status == "draft"
    assert state["archived_posts"] == []  # the card left the chat's archive; the post is on the board
    assert "is back and scheduled again" in result_line(state, results[0], False)
    assert result_line(state, results[1], False).endswith("is back in your drafts.")


def test_restore_it_after_an_offer_archive_whose_time_passed_says_so(db, chat):
    user, connection = chat
    post, row, card = _offer_archived(db, user, connection, "Tea notes for Friday", days=5)
    db.query(type(row)).filter(type(row).id == row.id).update({"scheduled_at": datetime.now(timezone.utc) - timedelta(hours=1)})
    db.commit()
    state = {**_state(connection, "restore it"), "archived_posts": [card]}
    run_search(str(user.id), state, PostSearch(statuses=["archived"], keywords=["tea"]))
    [n] = state[SCHEDULE_FOUND_KEY]["numbers"]

    from app.agents.graph.schedule_finalize import result_line

    [r], _ = run_plan(str(user.id), state, SchedulePlan.model_validate(
        {"operations": [{"action": "restore", "list": "calendar", "position": n}]}))
    assert r["code"] == "restored" and "has passed" in result_line(state, r, False)
    db.expire_all()
    assert db.get(Post, post.id).status == "draft"


def test_undo_right_after_an_archive_click_restores_that_post_not_an_older_edit(db, chat):
    """The click's calendar card joined the archive but the turn's record held only
    ids that were on the board, so "undo" after archiving calendar post B reverted an older edit of
    board post A. The record names B: undo brings B back (scheduled again) and A keeps its text."""
    import asyncio

    from app.agents.graph.pipeline.manage_archive import restore_saved
    from app.agents.graph.pipeline.manage_undo import run_undo
    from app.agents.tools.post_undo import LAST_CHANGE_KEY, turn_change, undo_targets
    from app.models.scheduled_post import ScheduledPost

    user, connection = chat
    board = [{"id": "a", "post": "Edited text"}]
    older = {"id": "v1", "post": "Text before", "original_post_id": "a", "archived_at": "2026-11-23T09:00:00"}
    post, row, card = _offer_archived(db, user, connection, "Calendar post B", days=4)

    record = turn_change(board, [older], board, [older, card])  # the click's turn, as the runner diffs it
    assert record == {"added": [], "edited": [], "removed": [card["id"]]}
    state = {"_user_id": str(user.id), "_timezone": "UTC", "posts": [dict(p) for p in board],
             "archived_posts": [older, card], LAST_CHANGE_KEY: record}
    assert undo_targets(state) == {"archive": [], "revert": [], "restore": [card["id"]]}

    result = asyncio.run(run_undo(state))
    assert result["success"] and result["restored_ids"] == [card["id"]] and "_pending_update:a" not in state
    asyncio.run(restore_saved(state, result["restored_ids"]))
    db.expire_all()
    assert db.get(Post, post.id).status == "scheduled" and db.get(ScheduledPost, row.id).status == "pending"


def test_an_offer_preview_is_cut_at_a_word_with_an_ellipsis():
    """QA: the archive offer's post text ended mid-word with no mark ("…and add d")."""
    from app.agents.graph.pipeline.archive_offer import PREVIEW_CHARS, _preview, calendar_entry
    from app.services import studio_plan

    long = "Morning routine: stretch, walk the dog, brew the coffee slowly, read ten pages, and add details later on"
    assert len(long) > PREVIEW_CHARS
    shown = _preview(long)
    assert shown.endswith("…") and long.startswith(shown[:-1]) and long[len(shown) - 1] == " "
    assert _preview("Short and whole.") == "Short and whole."

    # A calendar line's text is already cut hard (studio_plan.PREVIEW_CHARS): the offer ends it on a word.
    hard = studio_plan._preview(long)
    entry = calendar_entry({"post_id": "p", "preview": hard, "kind": "scheduled"})
    text = entry["preview"][:-1]
    assert entry["preview"].endswith("…") and long.startswith(text) and long[len(text)] == " "
    assert calendar_entry({"post_id": "p", "preview": "Tea notes"})["preview"] == "Tea notes"
