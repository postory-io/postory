"""The SCHEDULE ops that set a board post's accounts and shared text.

``set_accounts`` and ``use_shared_text`` (``pipeline/schedule_setup_ops``) run through the card's own write
path, all or nothing (``services/sessions/card_change``), on the database here: a refused change keeps the
board, the draft and every delivery; unticking a queued account cancels its delivery only after the whole
change was dry-validated, and a write that still fails re-queues it; an AI app's chat never cancels; a refused
setup op skips its post's later ops (D4); each success leaves the turn's undo record (``setup_undo``).
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY, run_plan
from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
from app.agents.graph.pipeline.setup_undo import TURN_SETUP_UNDO_KEY
from app.models.scheduled_post import ScheduledPost
from app.services.post_variants import draft_target_ids
from tests.factories import (
    make_credit_purchase, make_post, make_post_segment, make_scheduled_post, make_user, make_x_connection)
from tests.factories.connections import make_linkedin_connection, make_threads_connection

pytestmark = pytest.mark.db

LATER = (datetime.now(timezone.utc) + timedelta(days=8)).replace(microsecond=0)


@pytest.fixture()
def user(db):
    u = make_user(db)
    db.commit()
    return u


def _accounts(*conns) -> list[dict]:
    return [{"id": str(c.id), "platform": c.platform, "username": c.platform_username} for c in conns]


def _state(main, post, *conns, message="", **extra) -> dict:
    return {"_turn_message": message, "_timezone": "UTC", "social_connection_id": str(main.id),
            "_user_id": str(post.get("_user") or ""), "posts": [post], "_connected_accounts": _accounts(*conns),
            SCHEDULE_ACCOUNTS_KEY: {str(c.id): c.platform for c in conns}, **extra}


def _card(main, *targets, draft=None, **extra) -> dict:
    """A board card: it owns its accounts, which set_accounts changes alone."""
    card = {"id": "p1", "post": "hello", "parts": None, "social_connection_id": str(main.id),
            "accounts_set": True, "updated_at": "2026-11-27T08:00:00+00:00",
            "per_connection_settings": {str(t.id): {"target": True} for t in targets}, **extra}
    if draft is not None:
        card.update(saved_draft_id=str(draft.id), saved_revision=card["updated_at"])
    return card


def _plan(*ops) -> SchedulePlan:
    return SchedulePlan.model_validate({"operations": list(ops)})


def _line(state, r) -> str:
    from app.agents.graph.schedule_finalize import result_line

    return result_line(state, {**r, "board_n": 1}, False)


def _run(user, state, *ops):
    state["_user_id"] = str(user.id)
    return run_plan(str(user.id), state, _plan(*ops))[0]


def test_only_x_and_threads_unticks_linkedin_and_records_the_undo(db, user):
    """Journey 1: X + LinkedIn → "only X and Threads": LinkedIn off, Threads on, the draft follows."""
    x, threads, li = (make_x_connection(db, user, platform_username="me_x"),
                      make_threads_connection(db, user, platform_username="me_th"),
                      make_linkedin_connection(db, user, platform_username="me_li"))
    draft = make_post(db, user, content="hello", status="draft", social_connection_id=x.id,
                      per_connection_settings={str(li.id): {"target": True}})
    db.commit()
    card = _card(x, li, draft=draft)
    before = deepcopy(card)
    state = _state(x, card, x, threads, li, message="make post 1 only for X and Threads")

    [r] = _run(user, state, {"action": "set_accounts", "accounts_mode": "only", "list": "board", "position": 1,
                             "connection_ids": [str(x.id), str(threads.id)]})

    assert (r["op"], r["ok"], r["code"]) == ("set_accounts", True, "accounts_set")
    assert r["connection_ids"] == [str(x.id), str(threads.id)]
    assert (r["params"]["added"], r["params"]["removed"]) == ([str(threads.id)], [str(li.id)])
    board = state["posts"][0]
    assert board["per_connection_settings"][str(threads.id)]["target"] is True
    assert not board["per_connection_settings"].get(str(li.id), {}).get("target")
    db.expire_all()
    assert draft_target_ids(draft) == [str(x.id), str(threads.id)]
    # The undo record: the turn's earliest before-state, exactly the shape S6 reads.
    assert state[TURN_SETUP_UNDO_KEY] == [{"post_id": "p1", "cancelled": [], "before": {
        "social_connection_id": str(x.id), "accounts_cleared": None, "accounts_set": True,
        "per_connection_settings": before["per_connection_settings"]}}]
    assert _line(state, r) == ("Post 1 now goes to X, Threads.\n- Added Threads @me_th.\n"
                               "- Took LinkedIn me_li off.")


def test_a_queued_two_part_x_post_set_to_linkedin_only_is_refused_before_any_cancel(db, user):
    """D4: check_multipart_targets refuses in the dry run — board, draft and X's delivery unchanged, and the
    plan's queue of that post is skipped and named."""
    x, li = make_x_connection(db, user), make_linkedin_connection(db, user)
    draft = make_post(db, user, content="one", status="scheduled", is_thread=True, social_connection_id=x.id)
    make_post_segment(db, draft, content="two", position=1)
    row = make_scheduled_post(db, user, draft, x, status="pending", scheduled_at=LATER)
    db.commit()
    card = _card(x, draft=draft, post="one", parts=["one", "two"], is_thread=True)
    state = _state(x, card, x, li, message="make it only LinkedIn and queue it")
    before = deepcopy(state["posts"])

    results = _run(user, state,
                   {"action": "set_accounts", "accounts_mode": "only", "list": "board", "position": 1,
                    "connection_ids": [str(li.id)]},
                   {"action": "schedule_next_slot", "list": "board", "position": 1})

    assert [(r["op"], r["code"]) for r in results] == [("set_accounts", "multipart_unsupported"),
                                                       ("schedule_next_slot", "skipped_setup")]
    assert state["posts"] == before and not state.get(TURN_SETUP_UNDO_KEY)
    db.expire_all()
    assert draft_target_ids(draft) == [str(x.id)] and row.status == "pending"
    assert _line(state, results[0]).startswith("Post 1 is a thread, and LinkedIn doesn't take threads")
    assert _line(state, results[1]) == "I didn't queue post 1: the change to it above didn't go through."


def test_removing_a_queued_account_cancels_its_delivery_then_unticks_it(db, user):
    """Journey 9 / D8: X + Threads queued; "remove Threads": Threads' delivery cancelled, X stays queued."""
    x, threads = make_x_connection(db, user), make_threads_connection(db, user, platform_username="me_th")
    draft = make_post(db, user, content="hello", status="scheduled", social_connection_id=x.id,
                      per_connection_settings={str(threads.id): {"target": True}})
    x_row = make_scheduled_post(db, user, draft, x, status="pending", scheduled_at=LATER)
    th_row = make_scheduled_post(db, user, draft, threads, status="pending", scheduled_at=LATER)
    db.commit()
    card = _card(x, threads, draft=draft, placement={"state": "queued", "at": LATER.isoformat(),
                                                     "connection_ids": [str(x.id), str(threads.id)]})
    state = _state(x, card, x, threads, message="remove Threads from it")

    [r] = _run(user, state, {"action": "set_accounts", "accounts_mode": "remove", "list": "board", "position": 1,
                             "network": "threads", "network_quote": "Threads"})

    assert (r["code"], r["connection_ids"], r["params"]["removed"]) == ("accounts_set", [str(x.id)], [str(threads.id)])
    db.expire_all()
    assert th_row.status == "cancelled" and x_row.status == "pending"
    assert draft_target_ids(draft) == [str(x.id)]
    assert state["posts"][0]["placement"]["connection_ids"] == [str(x.id)]
    [undo] = state[TURN_SETUP_UNDO_KEY]
    assert undo["cancelled"] == [{"connection_id": str(threads.id), "scheduled_at": LATER.isoformat(), "mode": "auto",
                                  "scheduled_post_id": str(th_row.id)}]
    assert "Took Threads @me_th off — its queued delivery for" in _line(state, r)


def test_an_ai_app_chat_never_cancels_a_queued_account(db, user):
    from app.services.studio_placement import MCP_ORIGIN, STUDIO_ORIGIN_KEY

    x, threads = make_x_connection(db, user), make_threads_connection(db, user)
    draft = make_post(db, user, content="hello", status="scheduled", social_connection_id=x.id,
                      per_connection_settings={str(threads.id): {"target": True}})
    th_row = make_scheduled_post(db, user, draft, threads, status="pending", scheduled_at=LATER)
    db.commit()
    card = _card(x, threads, draft=draft)
    state = _state(x, card, x, threads, message="remove Threads", **{STUDIO_ORIGIN_KEY: MCP_ORIGIN, "_turn": {"mcp_run": True}})
    before = deepcopy(state["posts"])

    [r] = _run(user, state, {"action": "set_accounts", "accounts_mode": "remove", "list": "board", "position": 1,
                             "connection_ids": [str(threads.id)]})

    assert (r["code"], r["connection_ids"]) == ("drafts_only", [str(threads.id)])
    assert state["posts"] == before
    db.expire_all()
    assert th_row.status == "pending" and draft_target_ids(draft) == [str(x.id), str(threads.id)]
    assert _line(state, r).startswith("An AI app started this chat, so I can't cancel post 1's queued delivery")


def test_an_ai_app_chat_may_tick_an_account_on_a_draft(db, user):
    from app.services.studio_placement import MCP_ORIGIN, STUDIO_ORIGIN_KEY

    x, threads = make_x_connection(db, user), make_threads_connection(db, user)
    db.commit()
    state = _state(x, _card(x), x, threads, message="add Threads too", **{STUDIO_ORIGIN_KEY: MCP_ORIGIN})
    [r] = _run(user, state, {"action": "set_accounts", "accounts_mode": "add", "list": "board", "position": 1,
                             "connection_ids": [str(threads.id)]})
    assert (r["code"], r["connection_ids"]) == ("accounts_set", [str(x.id), str(threads.id)])


def test_an_account_not_the_users_is_refused_and_holds_the_post(db, user):
    x = make_x_connection(db, user)
    db.commit()
    state = _state(x, _card(x), x, message="only that one and save it")
    results = _run(user, state,
                   {"action": "set_accounts", "accounts_mode": "only", "list": "board", "position": 1,
                    "connection_ids": ["00000000-0000-0000-0000-000000000009"]},
                   {"action": "save_draft", "list": "board", "position": 1})
    assert [r["code"] for r in results] == ["unknown_account", "skipped_setup"]


def test_more_than_ten_accounts_is_refused(db, user):
    """One per-post cap on every surface: MAX_DRAFT_ACCOUNTS (10)."""
    x = make_x_connection(db, user)
    db.commit()
    many = [{"id": f"00000000-0000-0000-0000-{n:012d}", "platform": "bluesky", "username": f"b{n}"}
            for n in range(1, 11)]
    state = _state(x, _card(x), x, message="put it on all my accounts")
    state["_connected_accounts"] += many
    [r] = _run(user, state, {"action": "set_accounts", "accounts_mode": "all", "list": "board", "position": 1})
    assert (r["code"], r["params"]) == ("too_many_accounts", {"max": 10, "count": 11})
    assert _line(state, r) == "A post can go to at most 10 accounts — that would be 11. Name fewer."


def test_a_network_with_two_accounts_is_settled_by_the_posts_own_else_asked(db, user):
    """D7: "only X and Threads" with two Threads accounts — the one on the post stays; none on it: which one?"""
    x = make_x_connection(db, user)
    th_a = make_threads_connection(db, user, platform_username="alpha")
    th_b = make_threads_connection(db, user, platform_username="beta")
    li = make_linkedin_connection(db, user)
    db.commit()
    op = {"action": "set_accounts", "accounts_mode": "only", "list": "board", "position": 1,
          "connection_ids": [str(x.id), str(th_b.id)]}  # the planner's guess of a Threads account

    state = _state(x, _card(x, th_a, li), x, th_a, th_b, li, message="only X and Threads")
    [r] = _run(user, state, op)
    assert (r["code"], r["connection_ids"]) == ("accounts_set", [str(x.id), str(th_a.id)])

    state = _state(x, _card(x, li), x, th_a, th_b, li, message="only X and Threads")
    [r] = _run(user, state, op)
    assert (r["code"], r["params"]["network"], r["params"]["handles"]) == ("needs_account", "threads",
                                                                         ["alpha", "beta"])

    state = _state(x, _card(x, li), x, th_a, th_b, li, message="only X and Threads @beta")
    [r] = _run(user, state, {**op, "accounts_quote": "@beta"})
    assert (r["code"], r["connection_ids"]) == ("accounts_set", [str(x.id), str(th_b.id)])


def test_a_write_that_fails_after_the_cancel_re_queues_the_account(db, user, monkeypatch):
    """D4: the dry run passed, Threads was cancelled, the write refused: Threads is queued again at its time."""
    from app.services.sessions import card_change

    make_credit_purchase(db, user, credits=100)  # the re-queue passes the publish gates as a real queue does
    user.is_admin = True  # no plan cap on a second account (plan_limits.enforcement_active)
    x, threads = make_x_connection(db, user), make_threads_connection(db, user)
    draft = make_post(db, user, content="hello", status="scheduled", social_connection_id=x.id,
                      per_connection_settings={str(threads.id): {"target": True}})
    make_scheduled_post(db, user, draft, x, status="pending", scheduled_at=LATER)
    th_row = make_scheduled_post(db, user, draft, threads, status="pending", scheduled_at=LATER)
    db.commit()
    card = _card(x, threads, draft=draft)
    state = _state(x, card, x, threads, message="remove Threads")
    before = deepcopy(state["posts"])
    monkeypatch.setattr(card_change, "write_card_change", lambda *a, **k: card_change.CardChangeResult(
        card_change.PUBLISHING))

    [r] = _run(user, state, {"action": "set_accounts", "accounts_mode": "remove", "list": "board", "position": 1,
                             "connection_ids": [str(threads.id)]})

    assert r["code"] == "publishing" and not r["ok"], r
    assert [q["connection_id"] for q in r["params"]["requeued"]] == [str(threads.id)], r["params"]
    assert r["params"]["not_requeued"] == []
    assert state["posts"] == before and not state.get(TURN_SETUP_UNDO_KEY)
    db.expire_all()
    assert th_row.status == "cancelled"
    live = db.query(ScheduledPost).filter(ScheduledPost.post_id == draft.id,
                                          ScheduledPost.social_connection_id == threads.id,
                                          ScheduledPost.status == "pending").all()
    assert len(live) == 1 and live[0].scheduled_at.replace(tzinfo=timezone.utc) == LATER
    assert "is queued again for" in _line(state, r)


def test_use_shared_text_drops_the_accounts_own_version_and_keeps_a_sent_one(db, user):
    x, threads = make_x_connection(db, user), make_threads_connection(db, user, platform_username="me_th")
    own = {str(threads.id): {"target": True, "content_override": "hi, Threads"}}
    draft = make_post(db, user, content="hello", status="draft", social_connection_id=x.id,
                      per_connection_settings=deepcopy(own))
    db.commit()
    card = _card(x, draft=draft, per_connection_settings=deepcopy(own))
    state = _state(x, card, x, threads, message="use the shared text again for Threads")

    [r] = _run(user, state, {"action": "use_shared_text", "list": "board", "position": 1,
                             "network": "threads", "network_quote": "Threads"})

    assert (r["code"], r["connection_ids"]) == ("shared_text_used", [str(threads.id)])
    assert "content_override" not in state["posts"][0]["per_connection_settings"][str(threads.id)]
    db.expire_all()
    assert "content_override" not in draft.per_connection_settings[str(threads.id)]
    assert state[TURN_SETUP_UNDO_KEY][0]["before"]["per_connection_settings"] == own
    assert _line(state, r) == "Post 1:\n- Threads @me_th uses the shared text again."

    [again] = _run(user, state, {"action": "use_shared_text", "list": "board", "position": 1,
                                 "connection_ids": [str(threads.id)]})
    assert again["code"] == "already_shared"

    sent = make_post(db, user, content="hello", status="scheduled", social_connection_id=x.id,
                     per_connection_settings=deepcopy(own))
    make_scheduled_post(db, user, sent, x, status="pending", scheduled_at=LATER)
    make_scheduled_post(db, user, sent, threads, status="published", scheduled_at=LATER,
                        published_at=datetime.now(timezone.utc))
    db.commit()
    state = _state(x, _card(x, draft=sent, per_connection_settings=deepcopy(own)), x, threads, message="shared again")
    [r] = _run(user, state, {"action": "use_shared_text", "list": "board", "position": 1,
                             "connection_ids": [str(threads.id)]})
    assert r["code"] == "version_sent"
    assert _line(state, r) == "Post 1's text already went out on Threads — it keeps the text it went out with."


def test_no_account_then_a_second_op_keeps_the_earliest_before(db, user):
    """"None" clears the card (the marker kept); a second setup op of the turn keeps the first before-state."""
    x, threads = make_x_connection(db, user), make_threads_connection(db, user)
    db.commit()
    card = _card(x, threads)
    state = _state(x, card, x, threads, message="post it to no account, then add Threads")
    results = _run(user, state,
                   {"action": "set_accounts", "accounts_mode": "none", "list": "board", "position": 1,
                    "accounts_quote": "no account"},
                   {"action": "set_accounts", "accounts_mode": "add", "list": "board", "position": 1,
                    "connection_ids": [str(threads.id)]})
    assert [(r["code"], r["connection_ids"]) for r in results] == [("accounts_set", []),
                                                                   ("accounts_set", [str(threads.id)])]
    assert state["posts"][0]["social_connection_id"] == str(threads.id)
    [undo] = state[TURN_SETUP_UNDO_KEY]
    assert undo["before"]["social_connection_id"] == str(x.id) and undo["before"]["accounts_cleared"] is None
    assert _line(state, results[0]).startswith("Post 1 now goes to no account")


def test_a_network_named_alone_with_its_words_as_the_pick_is_settled_not_refused(db, user):
    """Walk 11-27: "remove X from it" with two X accounts came back connection_ids=[], network="x" and
    accounts_quote="X" (the network's own words) — the post's X account goes, never "not your account"."""
    x, x_old, li = (make_x_connection(db, user, platform_username="me_x"),
                    make_x_connection(db, user, platform_username="old_x"), make_linkedin_connection(db, user))
    db.commit()
    op = {"list": "board", "position": 1, "connection_ids": [], "accounts_quote": "X", "network": "x",
          "network_quote": "X"}
    state = _state(x, _card(x, li), x, x_old, li, message="remove X from it")
    [r] = _run(user, state, {**op, "action": "set_accounts", "accounts_mode": "remove"})
    assert (r["code"], r["connection_ids"], r["params"]["removed"]) == ("accounts_set", [str(li.id)], [str(x.id)])

    own = {str(x.id): {"content_override": "mine"}, str(li.id): {"target": True}}
    state = _state(x, _card(x, per_connection_settings=own), x, x_old, li, message="use the shared text for X")
    [r] = _run(user, state, {**op, "action": "use_shared_text"})
    assert (r["code"], r["connection_ids"]) == ("shared_text_used", [str(x.id)])
