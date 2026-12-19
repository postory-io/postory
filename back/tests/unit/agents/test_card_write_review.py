"""The card write paths' cases R1, R3, R4, R8, R9.

R1 a cancelled reminder comes back as a reminder (undo and a failed write's compensation), never as an
automatic publication; R3 a setup op later in the plan changes the draft an earlier op of the plan saved;
R4 the undo refuses to overwrite an account that went out since; R8 a draft on no account opens on no
account; R9 a main moved by the ticked accounts takes its own settings, not the old main's.
"""

from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest

from app.agents.graph.pipeline.manage_undo import run_undo
from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY, run_plan
from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
from app.agents.graph.pipeline.setup_undo import TURN_SETUP_UNDO_KEY
from app.agents.tools.post_undo import change_delta
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.services.post_variants import draft_target_ids
from tests.factories import make_credit_purchase, make_post, make_scheduled_post, make_user, make_x_connection
from tests.factories.connections import make_threads_connection

pytestmark = pytest.mark.db

LATER = (datetime.now(timezone.utc) + timedelta(days=8)).replace(microsecond=0)


@pytest.fixture()
def user(db):
    u = make_user(db)
    make_credit_purchase(db, u, credits=100)
    u.is_admin = True  # no plan cap on a second account
    db.commit()
    return u


def _accounts(*conns) -> list[dict]:
    return [{"id": str(c.id), "platform": c.platform, "username": c.platform_username} for c in conns]


def _state(main, post, *conns, **extra) -> dict:
    return {"_turn_message": "", "_timezone": "UTC", "social_connection_id": str(main.id), "posts": [post],
            "_connected_accounts": _accounts(*conns), SCHEDULE_ACCOUNTS_KEY: {str(c.id): c.platform for c in conns},
            **extra}


def _card(main, *targets, draft=None, **extra) -> dict:
    card = {"id": "p1", "post": "hello", "parts": None, "social_connection_id": str(main.id),
            "accounts_set": True, "updated_at": "2026-11-27T08:00:00+00:00",
            "per_connection_settings": {str(t.id): {"target": True} for t in targets}, **extra}
    if draft is not None:
        # a calendar post opened onto the board: its own accounts, the per-post write path
        card.update(saved_draft_id=str(draft.id), saved_revision=card["updated_at"], own_accounts=True)
    return card


def _run(user, state, *ops) -> list[dict]:
    state["_user_id"] = str(user.id)
    return run_plan(str(user.id), state, SchedulePlan.model_validate({"operations": list(ops)}))[0]


def _turn(user, state, *ops) -> list[dict]:
    start = deepcopy(state)
    results = _run(user, state, *ops)
    state.update(change_delta(start, state["posts"], state.get("archived_posts") or [],
                              setup=state.get(TURN_SETUP_UNDO_KEY) or []))
    state[TURN_SETUP_UNDO_KEY] = None
    return results


def _live(db, post_id, conn) -> list:
    return db.query(ScheduledPost).filter(ScheduledPost.post_id == post_id, ScheduledPost.social_connection_id == conn.id,
                                          ScheduledPost.status.in_(("pending", "reminded"))).all()


def _reminder_draft(db, user):
    x, threads = make_x_connection(db, user), make_threads_connection(db, user, platform_username="me_th")
    draft = make_post(db, user, content="hello", status="scheduled", social_connection_id=x.id,
                      per_connection_settings={str(threads.id): {"target": True}})
    make_scheduled_post(db, user, draft, x, status="pending", scheduled_at=LATER)
    make_scheduled_post(db, user, draft, threads, status="pending", mode="reminder", scheduled_at=LATER)
    db.commit()
    return x, threads, draft


# -- a reminder stays a reminder --------------------------------------------------------------------------

def test_undo_rearms_a_cancelled_reminder_as_a_reminder(db, user):
    x, threads, draft = _reminder_draft(db, user)
    state = _state(x, _card(x, threads, draft=draft), x, threads)
    _turn(user, state, {"action": "set_accounts", "accounts_mode": "remove", "list": "board", "position": 1,
                        "connection_ids": [str(threads.id)]})
    db.expire_all()
    assert not _live(db, draft.id, threads)

    result = asyncio.run(run_undo(state))

    assert result["success"], result
    db.expire_all()
    [again] = _live(db, draft.id, threads)
    assert again.mode == "reminder"
    assert again.scheduled_at.replace(tzinfo=timezone.utc) == LATER
    assert [r.mode for r in _live(db, draft.id, x)] == ["auto"]


def test_a_failed_write_requeues_a_cancelled_reminder_as_a_reminder(db, user, monkeypatch):
    from app.services.sessions import card_change

    x, threads, draft = _reminder_draft(db, user)
    state = _state(x, _card(x, threads, draft=draft), x, threads)
    monkeypatch.setattr(card_change, "write_card_change",
                        lambda *a, **k: card_change.CardChangeResult(card_change.SAVE_FAILED))

    [r] = _run(user, state, {"action": "set_accounts", "accounts_mode": "remove", "list": "board", "position": 1,
                             "connection_ids": [str(threads.id)]})

    assert (r["ok"], r["code"]) == (False, "save_failed")
    assert [q["connection_id"] for q in r["params"]["requeued"]] == [str(threads.id)]
    db.expire_all()
    [again] = _live(db, draft.id, threads)
    assert again.mode == "reminder"


# -- a setup op after a save earlier in the plan ----------------------------------------------------------

def _unsaved(db, user, x, *targets, **extra) -> dict:
    shadow = make_post(db, user, content="hello", status="session_shadow", social_connection_id=x.id)
    db.commit()
    return {**_card(x, *targets, **extra), "db_post_id": str(shadow.id)}


def test_use_shared_text_after_a_save_in_the_same_plan_changes_that_draft(db, user):
    """"save it as a draft and use the shared text for Threads" on an unsaved card."""
    x, threads = make_x_connection(db, user), make_threads_connection(db, user)
    card = _unsaved(db, user, x, threads)
    card["per_connection_settings"][str(threads.id)]["content_override"] = "my threads text"
    state = _state(x, card, x, threads)

    results = _run(user, state, {"action": "save_draft", "list": "board", "position": 1},
                   {"action": "use_shared_text", "list": "board", "position": 1, "connection_ids": [str(threads.id)]})

    assert [(r["op"], r["code"]) for r in results] == [("save_draft", "draft_saved"),
                                                       ("use_shared_text", "shared_text_used")]
    db.expire_all()
    draft = db.get(Post, UUID(results[0]["post_id"]))
    assert "content_override" not in (draft.per_connection_settings or {}).get(str(threads.id), {})
    board = state["posts"][0]
    assert board.get("saved_draft_id") == str(draft.id) and board["saved_revision"] == board["updated_at"]


def test_remove_after_a_queue_in_the_same_plan_cancels_the_fresh_delivery(db, user):
    """"queue it on X and Threads … remove Threads": Threads' new delivery cancelled, the draft for X alone."""
    x, threads = make_x_connection(db, user), make_threads_connection(db, user)
    state = _state(x, _unsaved(db, user, x, threads), x, threads)

    results = _run(user, state, {"action": "schedule_next_slot", "list": "board", "position": 1},
                   {"action": "set_accounts", "accounts_mode": "remove", "list": "board", "position": 1,
                    "connection_ids": [str(threads.id)]})

    queued = next(r for r in results if r["op"] == "schedule_next_slot" and r["ok"])
    [setup] = [r for r in results if r["op"] == "set_accounts"]
    assert (setup["code"], [c["connection_id"] for c in setup["params"]["cancelled"]]) == \
        ("accounts_set", [str(threads.id)])
    draft_id = queued["post_id"]
    assert state["posts"][0]["saved_draft_id"] == draft_id
    db.expire_all()
    draft = db.get(Post, UUID(draft_id))
    assert draft_target_ids(draft) == [str(x.id)]
    assert not _live(db, draft.id, threads) and len(_live(db, draft.id, x)) == 1


# -- the undo never overwrites an account that went out since ---------------------------------------------

def test_undo_is_refused_for_an_account_published_since(db, user):
    x, threads = make_x_connection(db, user), make_threads_connection(db, user, platform_username="me_th")
    draft = make_post(db, user, content="hello", status="draft", social_connection_id=x.id,
                      per_connection_settings={str(threads.id): {"target": True, "content_override": "mine"}})
    db.commit()
    card = _card(x, threads, draft=draft)
    card["per_connection_settings"][str(threads.id)]["content_override"] = "mine"
    state = _state(x, card, x, threads)
    _turn(user, state, {"action": "use_shared_text", "list": "board", "position": 1,
                        "connection_ids": [str(threads.id)]})
    db.expire_all()
    assert "content_override" not in draft.per_connection_settings[str(threads.id)]
    # Threads went out with the shared text after that change.
    make_scheduled_post(db, user, draft, threads, status="published", scheduled_at=LATER,
                        published_at=datetime.now(timezone.utc))
    db.commit()
    board = deepcopy(state["posts"])

    result = asyncio.run(run_undo(state))

    assert not result["success"]
    assert "its text already went out on Threads" in result["error"]
    assert state["posts"] == board
    db.expire_all()
    assert "content_override" not in draft.per_connection_settings[str(threads.id)]


# -- a draft on no account opens on no account ------------------------------------------------------------

def test_a_draft_on_no_account_opens_on_none(db, user):
    from app.agents.tools.post_limits import card_account_ids
    from app.services.studio_post_ops import board_accounts, board_post

    x, threads = make_x_connection(db, user), make_threads_connection(db, user)
    empty = make_post(db, user, content="hello", status="draft", social_connection_id=None)
    targeted = make_post(db, user, content="hi", status="draft", social_connection_id=None,
                         per_connection_settings={str(threads.id): {"target": True}})
    on_x = make_post(db, user, content="hi", status="draft", social_connection_id=x.id)
    db.commit()

    opened = board_post(empty)
    assert opened["accounts_cleared"] is True
    state = _state(x, opened, x, threads)
    assert card_account_ids(state, opened) == []
    assert "accounts_cleared" not in board_accounts(targeted) and "accounts_cleared" not in board_accounts(on_x)

    # its queue asks which account, never the chat's X
    [r] = _run(user, state, {"action": "schedule_next_slot", "list": "board", "position": 1})
    assert not r["ok"] and not db.query(ScheduledPost).filter(ScheduledPost.user_id == user.id).count()


# -- the main moved by the ticked accounts takes its own settings -----------------------------------------

def _threads_pair(db, user):
    a = make_threads_connection(db, user, platform_username="th_a")
    b = make_threads_connection(db, user, platform_username="th_b")
    db.commit()
    return a, b


def test_card_edit_target_change_syncs_the_new_mains_columns(db, user):
    from app.schemas.session import UpdateSessionPostRequest
    from app.services.sessions.card_edit import apply_card_edit

    a, b = _threads_pair(db, user)
    post = {"id": "p1", "post": "hi", "social_connection_id": str(a.id), "is_ghost": True, "topic_tag": "ai",
            "per_connection_settings": {str(a.id): {"is_ghost": True, "topic_tag": "ai"},
                                        str(b.id): {"target": True, "topic_tag": "news"}}}

    apply_card_edit(db, user, {"social_connection_id": str(a.id)}, post,
                    UpdateSessionPostRequest(target_connection_ids=[b.id]), now=datetime.now(timezone.utc))

    assert post["social_connection_id"] == str(b.id)
    assert (post["is_ghost"], post["topic_tag"], post["community_id"], post["share_with_followers"]) == \
        (False, "news", None, True)
    # a field the same request sets stays as set
    post2 = {"id": "p2", "post": "hi", "social_connection_id": str(a.id), "is_ghost": False,
             "per_connection_settings": {str(a.id): {}}}
    apply_card_edit(db, user, {}, post2, UpdateSessionPostRequest(target_connection_ids=[b.id], is_ghost=True),
                    now=datetime.now(timezone.utc))
    assert post2["is_ghost"] is True


def test_only_b_on_a_ghost_card_of_a_makes_no_ghost_post(db, user):
    """Agent path: a Threads card on A with ghost on, "only account B" → B is no ghost post."""
    a, b = _threads_pair(db, user)
    draft = make_post(db, user, content="hello", status="draft", social_connection_id=a.id, is_ghost=True,
                      per_connection_settings={str(a.id): {"is_ghost": True}})
    db.commit()
    card = _card(a, draft=draft, is_ghost=True, per_connection_settings={str(a.id): {"is_ghost": True}})
    state = _state(a, card, a, b, _turn_message="only th_b")

    [r] = _run(user, state, {"action": "set_accounts", "accounts_mode": "only", "list": "board", "position": 1,
                             "connection_ids": [str(b.id)], "accounts_quote": "th_b"})

    assert (r["code"], r["connection_ids"]) == ("accounts_set", [str(b.id)])
    board = state["posts"][0]
    assert board["social_connection_id"] == str(b.id) and board["is_ghost"] is False
    db.expire_all()
    assert str(draft.social_connection_id) == str(b.id) and not draft.is_ghost


def test_a_reminder_whose_time_passed_comes_back_as_a_reminder_at_the_next_slot(db, user):
    from app.agents.graph.pipeline.setup_restore import requeue

    x = make_x_connection(db, user)
    draft = make_post(db, user, content="hello", status="draft", social_connection_id=x.id)
    db.commit()
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()

    out = requeue(db, user, {"id": "p1", "saved_draft_id": str(draft.id)},
                  [{"connection_id": str(x.id), "scheduled_at": past, "mode": "reminder"}])

    assert [(r["connection_id"], r["slot"]) for r in out["requeued"]] == [(str(x.id), True)]
    db.expire_all()
    [row] = _live(db, draft.id, x)
    assert row.mode == "reminder" and row.scheduled_at.replace(tzinfo=timezone.utc) > datetime.now(timezone.utc)


# -- round 2 ----------------------------------------------------------------------------------------------------

def test_undo_is_refused_for_an_account_published_since_when_the_draft_went_out_everywhere(db, user):
    """R2-01: a saved draft that went out everywhere is no editable draft (``card_draft`` None); its deliveries
    are still read by the card's ``saved_draft_id``, so the undo never puts a version back on the board or shadow."""
    x, threads = make_x_connection(db, user), make_threads_connection(db, user, platform_username="me_th")
    shadow = make_post(db, user, content="hello", status="session_shadow", social_connection_id=x.id)
    draft = make_post(db, user, content="hello", status="draft", social_connection_id=x.id,
                      per_connection_settings={str(threads.id): {"target": True, "content_override": "mine"}})
    db.commit()
    card = _card(x, threads, draft=draft, db_post_id=str(shadow.id))
    card["per_connection_settings"][str(threads.id)]["content_override"] = "mine"
    state = _state(x, card, x, threads)
    _turn(user, state, {"action": "use_shared_text", "list": "board", "position": 1,
                        "connection_ids": [str(threads.id)]})
    now = datetime.now(timezone.utc)
    for conn in (x, threads):
        make_scheduled_post(db, user, draft, conn, status="published", scheduled_at=now, published_at=now)
    draft.status = "published"
    db.commit()
    board = deepcopy(state["posts"])

    result = asyncio.run(run_undo(state))

    assert not result["success"]
    assert "its text already went out on Threads" in result["error"]
    assert state["posts"] == board
    db.expire_all()
    assert "content_override" not in (db.get(Post, shadow.id).per_connection_settings or {}).get(str(threads.id), {})


def test_a_mixed_undo_is_checked_before_its_history_text_goes_on_the_board(db, user):
    """R2-02: "shorten it (Threads' own text too) and add LinkedIn", Threads goes out, "undo": the History copy
    would put Threads' old text back before the setup check saw it — refused whole, text and versions kept."""
    from app.agents.graph.pipeline.edit_first import apply_staged_edits
    from tests.factories.connections import make_linkedin_connection

    x, threads = make_x_connection(db, user), make_threads_connection(db, user, platform_username="me_th")
    li = make_linkedin_connection(db, user)
    long_pcs = {str(threads.id): {"target": True, "content_override": "long th"}}
    draft = make_post(db, user, content="the long text", status="draft", social_connection_id=x.id,
                      per_connection_settings=deepcopy(long_pcs))
    db.commit()
    state = _state(x, _card(x, draft=draft, post="the long text", per_connection_settings=deepcopy(long_pcs)),
                   x, threads, li)
    start = deepcopy(state)
    state["_pending_update:p1"] = {"post_id": "p1", "content": "short", "updated_at": "2026-11-27T09:00:00+00:00",
                                   "per_connection_settings": {str(threads.id): {"target": True,
                                                                                 "content_override": "short th"}}}
    apply_staged_edits(state)
    _run(user, state, {"action": "set_accounts", "accounts_mode": "add", "list": "board", "position": 1,
                       "connection_ids": [str(li.id)]})
    state.update(change_delta(start, state["posts"], state["archived_posts"], setup=state[TURN_SETUP_UNDO_KEY]))
    state[TURN_SETUP_UNDO_KEY] = None
    db.expire_all()
    assert draft.content == "short"
    assert draft.per_connection_settings[str(threads.id)]["content_override"] == "short th"
    now = datetime.now(timezone.utc)
    make_scheduled_post(db, user, draft, threads, status="published", scheduled_at=now, published_at=now)
    db.commit()
    board = deepcopy(state["posts"])

    result = asyncio.run(run_undo(state))

    assert not result["success"]
    assert "its text already went out on Threads" in result["error"]
    assert state["posts"] == board
    assert state.get("_pending_update:p1") is None  # its History text not staged either
    db.expire_all()
    assert draft.content == "short"
    assert draft.per_connection_settings[str(threads.id)]["content_override"] == "short th"
