"""The races of seconds on the agent's card write path.

Each test puts the other writer between two steps of ``card_change``'s contract — the scheduler claiming a
delivery, a delivery of an unsaved card's shadow starting, a Calendar save of the draft — and checks the
agent's change neither touches what that writer holds nor overwrites what it wrote.

* a delivery claimed (``publishing``) between (b) and the cancel is left as it is — no cancel request
  stamped — and the change is refused (``studio_actions.cancel_delivery(refuse_publishing=True)``).
* R2-03: the undo record's ``mode`` is the locked row's, not the (b) snapshot's.
* an unsaved card's shadow mid-publish is refused ``publishing`` in (b) and again at (d).
* a Calendar save between (a) and (d) is never overwritten: ``card_changed``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY, run_plan
from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
from app.agents.graph.pipeline.setup_undo import TURN_SETUP_UNDO_KEY
from app.models.scheduled_post import ScheduledPost
from app.schemas.session import UpdateSessionPostRequest
from app.services.post_variants import draft_target_ids
from app.services.sessions import card_change
from tests.factories import make_post, make_scheduled_post, make_user, make_x_connection
from tests.factories.connections import make_threads_connection

pytestmark = pytest.mark.db

LATER = (datetime.now(timezone.utc) + timedelta(days=8)).replace(microsecond=0)


@pytest.fixture()
def user(db):
    u = make_user(db)
    db.commit()
    return u


def _state(main, post, *conns, message="") -> dict:
    return {"_turn_message": message, "_timezone": "UTC", "social_connection_id": str(main.id),
            "posts": [post], "selected_post_id": post["id"],
            "_connected_accounts": [{"id": str(c.id), "platform": c.platform, "username": c.platform_username}
                                    for c in conns],
            SCHEDULE_ACCOUNTS_KEY: {str(c.id): c.platform for c in conns}}


def _card(main, *targets, draft=None, **extra) -> dict:
    card = {"id": "p1", "post": "hello", "parts": None, "social_connection_id": str(main.id),
            "accounts_set": True, "updated_at": "2026-11-27T08:00:00+00:00",
            "per_connection_settings": {str(t.id): {"target": True} for t in targets}, **extra}
    if draft is not None:
        card.update(saved_draft_id=str(draft.id), saved_revision=card["updated_at"])
    return card


def _run(user, state, *ops):
    state["_user_id"] = str(user.id)
    return run_plan(str(user.id), state, SchedulePlan.model_validate({"operations": list(ops)}))[0]


def _line(state, r) -> str:
    from app.agents.graph.schedule_finalize import result_line

    return result_line(state, {**r, "board_n": 1}, False)


def _after_validate(monkeypatch, then):
    """The other writer runs right after (b) passed — between the dry run and the cancel / write — and
    commits (on the op's own session: the test database is one connection)."""
    real = card_change.validate_card_change

    def validate(op_db, *args, **kwargs):
        verdict = real(op_db, *args, **kwargs)
        if verdict.ok:
            then(op_db)
        return verdict

    monkeypatch.setattr(card_change, "validate_card_change", validate)


def _queued_x_and_threads(db, user, **threads_row):
    x, threads = make_x_connection(db, user), make_threads_connection(db, user, platform_username="me_th")
    draft = make_post(db, user, content="hello", status="scheduled", social_connection_id=x.id,
                      per_connection_settings={str(threads.id): {"target": True}})
    make_scheduled_post(db, user, draft, x, status="pending", scheduled_at=LATER)
    th_row = make_scheduled_post(db, user, draft, threads, status="pending", scheduled_at=LATER, **threads_row)
    db.commit()
    return x, threads, draft, th_row


def _set_row(db, row_id, **values):
    db.query(ScheduledPost).filter(ScheduledPost.id == row_id).update(values)
    db.commit()


REMOVE_THREADS = {"action": "set_accounts", "accounts_mode": "remove", "list": "board", "position": 1,
                  "network": "threads", "network_quote": "Threads"}


def test_r7_a_delivery_the_scheduler_claims_before_the_cancel_is_left_untouched(db, user, monkeypatch):
    x, threads, draft, th_row = _queued_x_and_threads(db, user)
    state = _state(x, _card(x, threads, draft=draft), x, threads, message="remove Threads")
    _after_validate(monkeypatch, lambda op_db: _set_row(op_db, th_row.id, status="publishing"))

    [r] = _run(user, state, REMOVE_THREADS)

    assert (r["code"], r["ok"], r["connection_ids"]) == ("cancel_failed", False, [str(threads.id)]), r
    db.expire_all()
    assert th_row.status == "publishing" and th_row.cancel_requested_at is None  # the publisher goes on
    assert draft_target_ids(draft) == [str(x.id), str(threads.id)]
    assert not state.get(TURN_SETUP_UNDO_KEY)
    assert _line(state, r) == ("Post 1 is publishing on Threads right now, so I left its accounts as they were — "
                               "ask me again in a minute.")


def test_r7_every_other_cancel_keeps_its_publishing_branch(db, user):
    """The default (web, MCP, the schedule op's cancel): a publishing row still records the request."""
    from app.services import studio_actions

    _x, _threads, _draft, th_row = _queued_x_and_threads(db, user)
    _set_row(db, th_row.id, status="publishing")

    done = studio_actions.cancel_delivery(db, user, th_row.id)

    assert done.code == "cancel_requested"
    db.expire_all()
    assert th_row.cancel_requested_at is not None


def test_r2_03_the_undo_keeps_the_mode_of_the_row_it_cancelled(db, user, monkeypatch):
    x, threads, draft, th_row = _queued_x_and_threads(db, user)
    state = _state(x, _card(x, threads, draft=draft), x, threads, message="remove Threads")
    _after_validate(monkeypatch, lambda op_db: _set_row(op_db, th_row.id, mode="reminder"))

    [r] = _run(user, state, REMOVE_THREADS)

    assert r["code"] == "accounts_set", r
    [undo] = state[TURN_SETUP_UNDO_KEY]
    assert undo["cancelled"] == [{"connection_id": str(threads.id), "scheduled_at": LATER.isoformat(),
                                  "mode": "reminder", "scheduled_post_id": str(th_row.id)}]


def _unsaved(db, user):
    x, threads = make_x_connection(db, user), make_threads_connection(db, user)
    shadow = make_post(db, user, content="hello", status="session_shadow", social_connection_id=x.id)
    db.commit()
    post = _card(x, db_post_id=str(shadow.id))
    return x, threads, shadow, post, _state(x, post, x, threads)


def test_r5_an_unsaved_cards_shadow_mid_publish_is_refused(db, user):
    x, threads, shadow, post, state = _unsaved(db, user)
    make_scheduled_post(db, user, shadow, x, status="publishing", scheduled_at=LATER)
    db.commit()

    result = card_change.apply_card_change(db, user, state, post["id"],
                                           UpdateSessionPostRequest(target_connection_ids=[x.id, threads.id]))

    assert result.code == card_change.PUBLISHING
    db.expire_all()
    assert draft_target_ids(shadow) == [str(x.id)]


def test_r5_a_shadow_delivery_that_starts_after_the_check_is_refused_at_the_write(db, user):
    x, threads, shadow, post, state = _unsaved(db, user)
    change = card_change.build_card_change(db, user, state, post["id"],
                                           UpdateSessionPostRequest(target_connection_ids=[x.id, threads.id]))
    assert card_change.validate_card_change(db, user, state, change).ok
    make_scheduled_post(db, user, shadow, x, status="publishing", scheduled_at=LATER)
    db.commit()

    result = card_change.write_card_change(db, user, state, change)

    assert result.code == card_change.PUBLISHING
    db.expire_all()
    assert draft_target_ids(shadow) == [str(x.id)]


def _calendar_save(db, user, draft_id, content):
    from app.schemas.post import UpdatePostRequest
    from app.services.posts.update import update_post

    update_post(db, user, draft_id, UpdatePostRequest(content=content))


def test_r6_a_calendar_save_between_build_and_write_is_not_overwritten(db, user):
    x, threads = make_x_connection(db, user), make_threads_connection(db, user)
    draft = make_post(db, user, content="hello", status="draft", social_connection_id=x.id)
    db.commit()
    post = _card(x, draft=draft)
    state = _state(x, post, x, threads)
    change = card_change.build_card_change(db, user, state, post["id"],
                                           UpdateSessionPostRequest(target_connection_ids=[x.id, threads.id]))
    _calendar_save(db, user, draft.id, "edited in the Calendar")
    assert card_change.validate_card_change(db, user, state, change).ok

    result = card_change.write_card_change(db, user, state, change)

    assert result.code == card_change.CARD_CHANGED and result.post is None
    db.expire_all()
    assert draft.content == "edited in the Calendar" and draft_target_ids(draft) == [str(x.id)]


def test_r6_the_setup_op_says_the_post_changed_in_the_calendar(db, user, monkeypatch):
    x, threads = make_x_connection(db, user), make_threads_connection(db, user)
    draft = make_post(db, user, content="hello", status="draft", social_connection_id=x.id)
    db.commit()
    state = _state(x, _card(x, draft=draft), x, threads, message="add Threads")
    _after_validate(monkeypatch, lambda op_db: _calendar_save(op_db, op_db.merge(user), draft.id, "edited in the Calendar"))

    [r] = _run(user, state, {"action": "set_accounts", "accounts_mode": "add", "list": "board", "position": 1,
                             "connection_ids": [str(threads.id)]})

    # The post owns its accounts: the op changes it alone, refused as the Calendar changed it since.
    assert (r["code"], r["ok"]) == ("card_changed", False), r
    db.expire_all()
    assert draft.content == "edited in the Calendar" and draft_target_ids(draft) == [str(x.id)]
    assert _line(state, r) == "Post 1 changed in the Calendar just now, so I left it as it was — ask me again."


def test_r6_an_unchanged_draft_still_takes_the_change(db, user):
    x, threads = make_x_connection(db, user), make_threads_connection(db, user)
    draft = make_post(db, user, content="hello", status="draft", social_connection_id=x.id)
    db.commit()
    state = _state(x, _card(x, draft=draft), x, threads, message="add Threads")

    [r] = _run(user, state, {"action": "set_accounts", "accounts_mode": "add", "list": "board", "position": 1,
                             "connection_ids": [str(threads.id)]})

    assert r["code"] == "accounts_set", r  # that post alone
    db.expire_all()
    assert draft_target_ids(draft) == [str(x.id), str(threads.id)]


def test_r7_the_undo_leaves_a_delivery_the_scheduler_claims_before_its_cancel(db, user, monkeypatch):
    """The undo's own cancel (``setup_restore``): "add Threads" then queued, the undo takes Threads off — the
    scheduler claims Threads' delivery after the dry run: it goes on unstamped, the undo says why."""
    import asyncio

    from app.agents.graph.pipeline.manage_undo import run_undo
    from app.agents.graph.pipeline.setup_undo import setup_before
    from app.agents.tools.post_undo import LAST_CHANGE_KEY

    x, threads, draft, th_row = _queued_x_and_threads(db, user)
    card = _card(x, threads, draft=draft)
    state = _state(x, card, x, threads)
    state["_user_id"] = str(user.id)
    state[LAST_CHANGE_KEY] = {"added": [], "edited": [], "removed": [], "setup": [
        {"post_id": "p1", "before": setup_before(_card(x, draft=draft)), "cancelled": []}]}
    _after_validate(monkeypatch, lambda op_db: _set_row(op_db, th_row.id, status="publishing"))

    result = asyncio.run(run_undo(state))

    assert "already going out on Threads" in (result.get("note") or result.get("error") or ""), result
    db.expire_all()
    assert th_row.status == "publishing" and th_row.cancel_requested_at is None
    assert draft_target_ids(draft) == [str(x.id), str(threads.id)]


# --: the refusal goes by the cancel's code; the undo keeps the locked row's time ----------
def test_a_delivery_gone_before_the_cancel_says_the_post_changed_in_the_calendar(db, user, monkeypatch):
    """The user cancelled the delivery in the Calendar between (b) and the cancel: ``not_found``, not
    "publishing right now"."""
    x, threads, draft, th_row = _queued_x_and_threads(db, user)
    state = _state(x, _card(x, threads, draft=draft), x, threads, message="remove Threads")
    from app.services import studio_actions

    def calendar_cancel(op_db):  # the Calendar's cancel returns the post to a draft: the row is deleted
        op_db.query(ScheduledPost).filter(ScheduledPost.id == th_row.id).delete()
        op_db.commit()

    _after_validate(monkeypatch, calendar_cancel)
    real = studio_actions.cancel_delivery
    codes = []
    monkeypatch.setattr(studio_actions, "cancel_delivery",
                        lambda *a, **k: codes.append((done := real(*a, **k)).code) or done)

    [r] = _run(user, state, REMOVE_THREADS)

    assert codes == ["not_found"]
    assert (r["code"], r["ok"], r["connection_ids"]) == ("card_changed", False, [str(threads.id)]), r
    assert not state.get(TURN_SETUP_UNDO_KEY)
    assert _line(state, r) == "Post 1 changed in the Calendar just now, so I left it as it was — ask me again."


def test_the_undo_keeps_the_time_of_the_row_it_cancelled(db, user, monkeypatch):
    x, threads, draft, th_row = _queued_x_and_threads(db, user)
    state = _state(x, _card(x, threads, draft=draft), x, threads, message="remove Threads")
    moved = LATER + timedelta(hours=3)
    _after_validate(monkeypatch, lambda op_db: _set_row(op_db, th_row.id, scheduled_at=moved))

    [r] = _run(user, state, REMOVE_THREADS)

    assert r["code"] == "accounts_set", r
    [undo] = state[TURN_SETUP_UNDO_KEY]
    assert undo["cancelled"] == [{"connection_id": str(threads.id), "scheduled_at": moved.isoformat(),
                                  "mode": "auto", "scheduled_post_id": str(th_row.id)}]


def test_a_delivery_cancelled_in_the_calendar_while_another_stays_queued_is_no_cancel_of_ours(
        db, user, monkeypatch):
    """Only Threads' delivery cancelled in the Calendar (its row stays ``cancelled``, X still queued) between
    (b) and the cancel: not counted as our cancel, so no undo re-queues what the user cancelled."""
    x, threads, draft, th_row = _queued_x_and_threads(db, user)
    state = _state(x, _card(x, threads, draft=draft), x, threads, message="remove Threads")
    _after_validate(monkeypatch, lambda op_db: _set_row(op_db, th_row.id, status="cancelled"))

    [r] = _run(user, state, REMOVE_THREADS)

    assert (r["code"], r["ok"], r["connection_ids"]) == ("card_changed", False, [str(threads.id)]), r
    assert not state.get(TURN_SETUP_UNDO_KEY)
    db.expire_all()
    assert th_row.status == "cancelled" and draft_target_ids(draft) == [str(x.id), str(threads.id)]


def _undo_taking_threads_off(db, user):
    from app.agents.graph.pipeline.setup_undo import setup_before
    from app.agents.tools.post_undo import LAST_CHANGE_KEY

    x, threads, draft, th_row = _queued_x_and_threads(db, user)
    state = _state(x, _card(x, threads, draft=draft), x, threads)
    state["_user_id"] = str(user.id)
    state[LAST_CHANGE_KEY] = {"added": [], "edited": [], "removed": [], "setup": [
        {"post_id": "p1", "before": setup_before(_card(x, draft=draft)), "cancelled": []}]}
    return x, threads, draft, th_row, state


def _delete_row(row_id):
    def gone(op_db):  # the Calendar's cancel of the last delivery returns the post to a draft: the row is deleted
        op_db.query(ScheduledPost).filter(ScheduledPost.id == row_id).delete()
        op_db.commit()
    return gone


@pytest.mark.parametrize("calendar", ["deleted", "cancelled"])
def test_the_undo_says_the_post_changed_when_its_cancel_finds_no_queued_delivery(db, user, monkeypatch, calendar):
    import asyncio

    from app.agents.graph.pipeline.manage_undo import run_undo

    x, threads, draft, th_row, state = _undo_taking_threads_off(db, user)
    _after_validate(monkeypatch, _delete_row(th_row.id) if calendar == "deleted"
                    else lambda op_db: _set_row(op_db, th_row.id, status="cancelled"))

    result = asyncio.run(run_undo(state))

    said = result.get("note") or result.get("error") or ""
    assert "it changed since" in said and "already going out" not in said, result
    assert not state.get(TURN_SETUP_UNDO_KEY)


def test_the_undo_keeps_the_time_of_the_row_it_cancels(db, user, monkeypatch):
    import asyncio

    from app.agents.graph.pipeline.manage_undo import run_undo

    x, threads, draft, th_row, state = _undo_taking_threads_off(db, user)
    moved = LATER + timedelta(hours=3)
    _after_validate(monkeypatch, lambda op_db: _set_row(op_db, th_row.id, scheduled_at=moved))

    asyncio.run(run_undo(state))

    [redo] = state[TURN_SETUP_UNDO_KEY]
    assert redo["cancelled"] == [{"connection_id": str(threads.id), "scheduled_at": moved.isoformat(),
                                  "mode": "auto", "scheduled_post_id": str(th_row.id)}]
