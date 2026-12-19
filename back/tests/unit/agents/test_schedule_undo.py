"""One "undo" takes back the whole turn — the deliveries it queued too.

"Shorten post 1 and schedule it tomorrow at 10:00", then "undo", put the old text back and left both deliveries
queued. The turn's schedule undo record (``pipeline/schedule_undo``) is folded into the undo record as its
``scheduled`` half; ``manage_undo.run_undo`` cancels each row still queued, the post a draft again, and a second
undo queues them again. And the receipt's account names stay as they are in a translated reply.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.agents.graph.pipeline import schedule_undo
from app.agents.graph.pipeline.schedule_undo import TURN_SCHEDULED_KEY, record_scheduled
from app.agents.graph.pipeline.setup_undo import TURN_SETUP_UNDO_KEY
from app.agents.tools.post_undo import LAST_CHANGE_KEY, change_delta, undo_targets
from app.models.scheduled_post import ScheduledPost
from tests.factories import make_post, make_scheduled_post, make_user, make_x_connection
from tests.factories.connections import make_threads_connection

LATER = (datetime.now(timezone.utc) + timedelta(days=2)).replace(microsecond=0)


def _ok(post_id="p1", ids=("s1",), code="scheduled") -> dict:
    return {"op": "schedule", "ok": True, "code": code, "session_post_id": post_id, "scheduled_post_ids": list(ids)}


def test_a_turns_queued_rows_are_its_undo_records_scheduled_half():
    state = {"posts": [{"id": "p1", "post": "short"}], "archived_posts": []}
    record_scheduled(state, _ok(ids=("s1",)))
    record_scheduled(state, _ok(ids=("s2",), code="queued"))
    record_scheduled(state, {"ok": False, "code": "slots_off", "session_post_id": "p1", "scheduled_post_ids": ["x"]})
    record_scheduled(state, {"ok": True, "code": "scheduled", "post_id": "cal", "scheduled_post_ids": ["c1"]})  # calendar
    assert state[TURN_SCHEDULED_KEY] == [{"post_id": "p1", "scheduled_post_ids": ["s1", "s2"]}]

    start = {"posts": [{"id": "p1", "post": "short"}], "archived_posts": []}
    record = change_delta(start, state["posts"], [], scheduled=state[TURN_SCHEDULED_KEY])[LAST_CHANGE_KEY]
    assert record["scheduled"] == [{"post_id": "p1", "scheduled_post_ids": ["s1", "s2"]}]
    assert undo_targets({**state, LAST_CHANGE_KEY: record})["scheduled"] == record["scheduled"]
    assert undo_targets({**state, LAST_CHANGE_KEY: record}, "p1")["scheduled"] == record["scheduled"]
    # A record the turn started with (never folded) is not this turn's; a post off the board has none.
    assert change_delta({**start, TURN_SCHEDULED_KEY: state[TURN_SCHEDULED_KEY]}, state["posts"], [],
                        scheduled=state[TURN_SCHEDULED_KEY]) == {}
    assert change_delta(start, [], [], scheduled=state[TURN_SCHEDULED_KEY]).get(LAST_CHANGE_KEY, {}).get("scheduled") \
        is None


def test_an_edit_and_a_schedule_come_back_together(monkeypatch):
    """The prod turn: text edited and post 1 queued on two accounts; one undo says both and does both."""
    from app.agents.graph.pipeline import manage_undo

    reverted = []
    monkeypatch.setattr(manage_undo, "stage_revert", lambda state, pid, version: reverted.append(pid) or True)
    calls = []

    async def cancel(state, entries):
        calls.append(entries)
        return [{"post_id": "p1", "kept": [],
                 "cancelled": [{"connection_id": "c1", "scheduled_at": "2026-11-30T10:00:00+00:00", "mode": "auto",
                                "scheduled_post_id": "s1"}]}]

    monkeypatch.setattr(schedule_undo, "cancel_scheduled", cancel)
    state = {"_user_id": "u1", "posts": [{"id": "p1", "post": "short", "social_connection_id": "c1"}],
             "archived_posts": [{"id": "v1", "original_post_id": "p1", "post": "long"}],
             LAST_CHANGE_KEY: {"added": [], "removed": [], "edited": [{"post_id": "p1", "version_id": "v1"}],
                               "scheduled": [{"post_id": "p1", "scheduled_post_ids": ["s1", "s2"]}]}}

    result = asyncio.run(manage_undo.run_undo(state))

    assert result["success"] and calls == [[{"post_id": "p1", "scheduled_post_ids": ["s1", "s2"]}]]
    assert reverted == ["p1"]
    assert result["line"] == "Undone: post 1 is no longer scheduled; post 1 is back to its previous version."
    # The cancels go on this turn's setup record: a second undo queues them again.
    [entry] = state[TURN_SETUP_UNDO_KEY]
    assert entry["post_id"] == "p1" and [c["scheduled_post_id"] for c in entry["cancelled"]] == ["s1"]


def test_a_row_publishing_is_kept_and_said(monkeypatch):
    from app.agents.graph.pipeline import manage_undo

    async def cancel(state, entries):
        return [{"post_id": "p1", "cancelled": [], "kept": [{"connection_id": "c1", "code": "publishing"}]}]

    monkeypatch.setattr(schedule_undo, "cancel_scheduled", cancel)
    state = {"_user_id": "u1", "posts": [{"id": "p1"}], "archived_posts": [],
             LAST_CHANGE_KEY: {"added": [], "removed": [], "edited": [],
                               "scheduled": [{"post_id": "p1", "scheduled_post_ids": ["s1"]}]}}
    result = asyncio.run(manage_undo.run_undo(state))
    assert not result["success"] and "couldn't unschedule post 1" in result["error"]
    assert not state.get(TURN_SETUP_UNDO_KEY)


@pytest.mark.db
def test_the_undo_cancels_the_rows_still_queued_and_the_post_is_a_draft_again(db):
    user = make_user(db)
    x, threads = make_x_connection(db, user), make_threads_connection(db, user)
    draft = make_post(db, user, content="short", status="scheduled", social_connection_id=x.id)
    rows = [make_scheduled_post(db, user, draft, c, scheduled_at=LATER) for c in (x, threads)]
    gone = make_scheduled_post(db, user, draft, x, scheduled_at=LATER, status="cancelled")
    db.commit()

    outcomes = schedule_undo._cancel_all(str(user.id), [
        {"post_id": "p1", "scheduled_post_ids": [str(r.id) for r in rows] + [str(gone.id)]}])

    [outcome] = outcomes
    assert sorted(c["connection_id"] for c in outcome["cancelled"]) == sorted([str(x.id), str(threads.id)])
    assert outcome["kept"] == [] and all(c["mode"] for c in outcome["cancelled"])
    db.expire_all()
    # Unscheduled as the web does it (cancel_delivery, return to draft): no row of the post is queued any more.
    assert db.query(ScheduledPost).filter(ScheduledPost.post_id == draft.id,
                                          ScheduledPost.status.in_(("pending", "reminded"))).count() == 0
    assert db.get(type(draft), draft.id).status == "draft"


def test_a_translated_reply_keeps_account_names_as_they_are(monkeypatch):
    from app.agents.graph import reply_language

    seen = {}

    async def translate(language, text, usable):
        seen["text"] = text
        out = text.replace("Added your LinkedIn account", "Додано акаунт LinkedIn")
        return out if usable(out) else None

    async def nothing(*_a, **_k):
        return None

    monkeypatch.setattr(reply_language, "_translate", translate)
    monkeypatch.setattr(reply_language, "_cached", nothing)
    monkeypatch.setattr(reply_language, "_remember", nothing)
    state = {"_reply_language": "Ukrainian", "_connected_accounts": [
        {"id": "a", "platform": "linkedin", "username": "Janet Roe"},
        {"id": "b", "platform": "x", "username": "me"}]}
    monkeypatch.setattr(reply_language, "reply_language", lambda _s: "Ukrainian")

    out = asyncio.run(reply_language.localize_reply(
        state, "Added your LinkedIn account Janet Roe. X @me stays; meet me."))

    assert "Janet Roe" not in seen["text"] and "@me" not in seen["text"]
    assert "meet" in seen["text"]  # a word holding a handle is no handle
    assert out == "Додано акаунт LinkedIn Janet Roe. X @me stays; meet me."


def test_a_second_undo_queues_them_again_and_says_only_that(monkeypatch):
    """The undo's record: the post's setup as it is, its cancels. The redo restores no field: no setup line."""
    from app.agents.graph.pipeline import manage_undo, setup_restore
    from app.agents.graph.pipeline.setup_undo import setup_before

    post = {"id": "p1", "post": "short", "social_connection_id": "c1", "accounts_set": True}

    async def restore(state, entries, baselines=None):
        return [{"post_id": "p1", "code": "ok", "requeued": [
            {"connection_id": "c1", "at": "2026-11-30T08:00:00+00:00", "slot": False, "scheduled_post_id": "s9"}]}]

    monkeypatch.setattr(setup_restore, "restore_setup", restore)
    monkeypatch.setattr(manage_undo, "_setup_lines", lambda *a: [])
    state = {"_user_id": "u1", "_timezone": "UTC", "posts": [post], "_connected_accounts": [
        {"id": "c1", "platform": "x", "username": "me"}]}
    entry = {"post_id": "p1", "before": setup_before(post), "cancelled": [{"connection_id": "c1"}]}

    lines, notes = asyncio.run(manage_undo._undo_setup(state, [entry], []))

    assert not any("back as they were" in line for line in lines), lines
    assert any(line.startswith("post 1 is queued again on") for line in lines) and notes == []
