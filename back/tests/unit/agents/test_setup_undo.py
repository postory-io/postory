"""(D4 Undo): undo of a setup turn, its receipt and where the card opens.

The turn's setup record folds into the one ``_last_change`` beside History (``post_undo.change_delta``);
``manage_undo`` puts the text back first, then the setup fields whole through the card's write path,
then queues each cancelled account again at its old time — or its next slot when that has passed — never
through the archive restore; an AI app's chat refuses an undo that would queue a post. The receipt and
``card_focus`` are derived once at the turn's end from the record against the board (``setup_receipt``).
"""

from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from app.agents.graph.pipeline.manage_undo import run_undo
from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY, run_plan
from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
from app.agents.graph.pipeline.setup_receipt import card_focus, setup_cards, turn_setup_delta
from app.agents.graph.pipeline.setup_undo import TURN_SETUP_UNDO_KEY, setup_before
from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
from app.agents.tools.post_undo import LAST_CHANGE_KEY, change_delta, undo_targets
from app.models.scheduled_post import ScheduledPost
from app.services.post_variants import draft_target_ids
from tests.factories import make_credit_purchase, make_post, make_scheduled_post, make_user, make_x_connection
from tests.factories.connections import make_threads_connection

LATER = (datetime.now(timezone.utc) + timedelta(days=8)).replace(microsecond=0)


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
        card.update(saved_draft_id=str(draft.id), saved_revision=card["updated_at"], own_accounts=True)  # from the calendar
    return card


# -- the record: setup folded beside History (no DB) ---------------------------------------------------------

class _Acct:
    def __init__(self, cid, platform, username):
        self.id, self.platform, self.platform_username = cid, platform, username


X, TH = _Acct("x1", "x", "me_x"), _Acct("th1", "threads", "me_th")


def test_change_delta_keeps_both_halves_of_a_mixed_turn():
    """An edit_first History entry + a setup change: one record holding both; the edited post's setup
    before-state is the board the turn started with (its versions as they were before the edit)."""
    start = {"id": "p1", "post": "long text", "social_connection_id": "x1", "accounts_set": True,
             "per_connection_settings": {"th1": {"target": True, "content_override": "long th"}}}
    after = {**start, "post": "short", "per_connection_settings": {}}
    history = {"id": "h1", "original_post_id": "p1", "post": "long text", "archived_at": "2026-11-27T09:00:00"}
    record = [{"post_id": "p1", "cancelled": [],
               "before": {**setup_before(after), "per_connection_settings": {"th1": {"target": True,
                                                                                    "content_override": "short th"}}}}]

    delta = change_delta({"posts": [start], "archived_posts": []}, [after], [history], setup=record)

    change = delta[LAST_CHANGE_KEY]
    assert change["edited"] == [{"post_id": "p1", "version_id": "h1"}]
    assert change["setup"] == [{"post_id": "p1", "cancelled": [], "before": setup_before(start)}]
    assert change["setup"][0]["before"]["per_connection_settings"]["th1"]["content_override"] == "long th"


def test_change_delta_with_setup_only_records_it_and_without_keeps_the_last():
    post = {"id": "p1", "post": "x", "per_connection_settings": {}}
    record = [{"post_id": "p1", "before": {"per_connection_settings": {"th1": {"target": True}}}, "cancelled": []}]
    delta = change_delta({"posts": [post]}, [post], [], setup=record)
    assert delta[LAST_CHANGE_KEY] == {"added": [], "edited": [], "removed": [], "setup": record}
    assert change_delta({"posts": [post]}, [post], []) == {}
    # a post gone from the board since has nothing to restore
    assert change_delta({"posts": [post]}, [], [], setup=record) == {}
    assert undo_targets({"posts": [post], LAST_CHANGE_KEY: delta[LAST_CHANGE_KEY]})["setup"] == record


def test_a_named_post_takes_back_the_last_change_on_it_never_an_older_history_text():
    """"only X and Threads", then "undo" naming the post: its setup comes back, its text and
    parts stay — the older History entry (a one-part text, an older title) is not put over them."""
    post = {"id": "p1", "post": "now", "parts": ["now", "part two"], "per_connection_settings": {}}
    other = {"id": "p2", "post": "other", "per_connection_settings": {}}
    record = [{"post_id": "p1", "before": {"per_connection_settings": {"yt1": {"target": True}}}, "cancelled": []},
              {"post_id": "p2", "before": {"per_connection_settings": {}}, "cancelled": []}]
    state = {"posts": [post, other],
             "archived_posts": [{"id": "h1", "post": "older", "original_post_id": "p1"}],
             LAST_CHANGE_KEY: {"added": [], "edited": [], "removed": [], "setup": record}}

    targets = undo_targets(state, "p1")

    assert targets["setup"] == [record[0]]
    assert targets["revert"] == [] and targets["archive"] == [] and targets["restore"] == []
    # a post the last change did not touch: its previous text, as before
    state[LAST_CHANGE_KEY] = {"added": [], "edited": [], "removed": [], "setup": [record[1]]}
    assert [(pid, v["id"]) for pid, v in undo_targets(state, "p1")["revert"]] == [("p1", "h1")]
    assert "setup" not in undo_targets(state, "p1")


def test_card_focus_settings_then_text_then_accounts():
    assert card_focus("p1", [{"connection_id": "a", "change": "added"},
                             {"connection_id": "b", "change": "own_text"},
                             {"connection_id": "c", "change": "settings", "keys": ["is_ghost"]}]) == \
        {"post_id": "p1", "account_id": "c", "panel": "settings"}
    assert card_focus("p1", [{"connection_id": "a", "change": "removed"},
                             {"connection_id": "b", "change": "shared_text"}])["panel"] == "text"
    assert card_focus("p1", [{"connection_id": "a", "change": "removed"},
                             {"connection_id": "b", "change": "added"}]) == \
        {"post_id": "p1", "account_id": "b", "panel": "accounts"}


def test_receipt_rows_from_the_record_against_the_board_and_the_record_cleared():
    state = _state(X, {}, X, TH)
    before = {"id": "p1", "post": "hi", "social_connection_id": "x1", "accounts_set": True,
              "per_connection_settings": {"th1": {"target": True, "content_override": "mine"}}}
    after = {**before, "per_connection_settings": {"x1": {"is_ghost": False, "reply_settings": "following"}}}
    state.update(posts=[after], **{TURN_SETUP_UNDO_KEY: [
        {"post_id": "p1", "before": setup_before(before),
         "cancelled": [{"connection_id": "th1", "scheduled_at": LATER.isoformat()}]}]})

    [card] = setup_cards(state, [after], state[TURN_SETUP_UNDO_KEY])
    assert card["kind"] == "setup_change" and card["session_post_id"] == "p1"
    assert card["setup_changes"] == [
        {"connection_id": "th1", "change": "removed", "cancelled_at": LATER.isoformat()},
        {"connection_id": "x1", "change": "settings", "keys": ["reply_settings"]}]  # is_ghost: not an X field
    assert card["card_focus"] == {"post_id": "p1", "account_id": "x1", "panel": "settings"}

    delta = turn_setup_delta(state, [after], reply_ts=1000.0)
    assert delta[TURN_SETUP_UNDO_KEY] is None
    [logged] = delta[ACTION_CARDS_LOG_KEY][-1]["cards"]
    assert delta[ACTION_CARDS_LOG_KEY][-1]["ts"] < 1000.0
    # each card keys its own Undo and keeps the change it shows, unserved
    assert {k: v for k, v in logged.items() if k != "offer_id"} == {k: v for k, v in card.items() if k != "offer_id"}
    assert logged["offer_id"] and logged["undo"]["after"] == setup_before(after)
    assert logged["undo"]["before"] == setup_before(before) and logged["undo"]["cancelled"][0]["connection_id"] == "th1"
    from app.schemas.session import ActionCard

    assert "undo" not in ActionCard.model_validate(logged).model_dump()
    assert turn_setup_delta({**state, TURN_SETUP_UNDO_KEY: None}, [after], 1000.0) == {}


def test_an_unchanged_post_gets_no_receipt():
    post = {"id": "p1", "social_connection_id": "x1", "accounts_set": True, "per_connection_settings": {}}
    assert setup_cards(_state(X, post, X), [post], [{"post_id": "p1", "before": setup_before(post)}]) == []


# -- the undo on the database ----------------------------------------------------------------------------------

@pytest.fixture()
def user(db):
    u = make_user(db)
    make_credit_purchase(db, u, credits=100)  # the re-queue passes the publish gates as a real queue does
    u.is_admin = True  # no plan cap on a second account
    db.commit()
    return u


def _turn(user, state, *ops) -> None:
    """One setup turn as the runner ends it: the ops, then the record folded into ``_last_change``."""
    start = deepcopy(state)
    state["_user_id"] = str(user.id)
    run_plan(str(user.id), state, SchedulePlan.model_validate({"operations": list(ops)}))
    state.update(change_delta(start, state["posts"], state.get("archived_posts") or [],
                              setup=state.get(TURN_SETUP_UNDO_KEY) or []))
    state[TURN_SETUP_UNDO_KEY] = None


def _queued(db, draft, conn) -> list:
    return db.query(ScheduledPost).filter(ScheduledPost.post_id == draft.id, ScheduledPost.social_connection_id == conn.id,
                                          ScheduledPost.status == "pending").all()


@pytest.mark.db
def test_undo_of_a_cancel_then_untick_requeues_at_the_old_time_and_leaves_the_other(db, user):
    """Journey 10 after 9: X + Threads queued, "remove Threads", "undo": Threads ticked again and queued at
    its old time through the schedule action; X's delivery untouched."""
    x, threads = make_x_connection(db, user), make_threads_connection(db, user, platform_username="me_th")
    draft = make_post(db, user, content="hello", status="scheduled", social_connection_id=x.id,
                      per_connection_settings={str(threads.id): {"target": True}})
    x_row = make_scheduled_post(db, user, draft, x, status="pending", scheduled_at=LATER)
    make_scheduled_post(db, user, draft, threads, status="pending", scheduled_at=LATER)
    db.commit()
    card = _card(x, threads, draft=draft)
    state = _state(x, card, x, threads)
    _turn(user, state, {"action": "set_accounts", "accounts_mode": "remove", "list": "board", "position": 1,
                        "connection_ids": [str(threads.id)]})
    db.expire_all()
    assert draft_target_ids(draft) == [str(x.id)] and not _queued(db, draft, threads)

    result = asyncio.run(run_undo(state))

    assert result["success"], result
    assert "post 1 is back as it was: Threads @me_th added" in result["line"]
    assert "queued again on Threads @me_th" in result["line"]
    assert state["posts"][0]["per_connection_settings"][str(threads.id)]["target"] is True
    db.expire_all()
    assert draft_target_ids(draft) == [str(x.id), str(threads.id)]
    [again] = _queued(db, draft, threads)
    assert again.scheduled_at.replace(tzinfo=timezone.utc) == LATER
    assert [r.id for r in _queued(db, draft, x)] == [x_row.id]
    # the undo is a change itself: its own record says what a redo takes back
    [redo] = state[TURN_SETUP_UNDO_KEY]
    assert redo["before"]["per_connection_settings"].get(str(threads.id), {}).get("target") is not True


@pytest.mark.db
def test_a_passed_time_requeues_at_the_next_slot(db, user, monkeypatch):
    from app.agents.graph.pipeline import schedule_queue, setup_restore
    from app.services.publish.queue import NEXT_SLOT

    x = make_x_connection(db, user)
    draft = make_post(db, user, content="hello", status="draft", social_connection_id=x.id)
    db.commit()
    seen = []
    monkeypatch.setattr(schedule_queue, "schedule_post", lambda db, user, post, accounts, at, **k: seen.append(at) or [
        {"ok": True, "code": "queued", "at": LATER.isoformat(), "connection_ids": accounts}])
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    out = setup_restore.requeue(db, user, {"id": "p1", "saved_draft_id": str(draft.id)},
                                [{"connection_id": str(x.id), "scheduled_at": past},
                                 {"connection_id": str(x.id) + "-later", "scheduled_at": LATER.isoformat()}])
    assert seen[0] is NEXT_SLOT and seen[1] == LATER
    assert [r["slot"] for r in out["requeued"]] == [True, False]


@pytest.mark.db
def test_undo_restores_the_text_first_then_the_accounts_in_one_go(db, user):
    """A mixed turn ("make it shorter and only for X"): one undo puts the text and the accounts back,
    on the board and on the saved draft."""
    x, threads = make_x_connection(db, user), make_threads_connection(db, user)
    draft = make_post(db, user, content="the long text", status="draft", social_connection_id=x.id,
                      per_connection_settings={str(threads.id): {"target": True}})
    db.commit()
    start_card = _card(x, threads, draft=draft, post="the long text")
    state = _state(x, start_card, x, threads)
    start = deepcopy(state)
    # the edit, put on the board early as edit_first does (its History copy), then the setup op
    from app.agents.graph.pipeline.edit_first import apply_staged_edits

    state["_pending_update:p1"] = {"post_id": "p1", "content": "short", "updated_at": "2026-11-27T09:00:00+00:00"}
    apply_staged_edits(state)
    state["_user_id"] = str(user.id)
    run_plan(str(user.id), state, SchedulePlan.model_validate({"operations": [
        {"action": "set_accounts", "accounts_mode": "only", "list": "board", "position": 1,
         "connection_ids": [str(x.id)]}]}))
    state.update(change_delta(start, state["posts"], state["archived_posts"], setup=state[TURN_SETUP_UNDO_KEY]))
    state[TURN_SETUP_UNDO_KEY] = None
    db.expire_all()
    assert draft.content == "short" and draft_target_ids(draft) == [str(x.id)]
    assert set(state[LAST_CHANGE_KEY]) == {"added", "edited", "removed", "setup"}

    result = asyncio.run(run_undo(state))

    assert result["success"], result
    assert state["posts"][0]["post"] == "the long text"
    assert state["posts"][0]["per_connection_settings"][str(threads.id)]["target"] is True
    db.expire_all()
    assert draft.content == "the long text" and draft_target_ids(draft) == [str(x.id), str(threads.id)]


@pytest.mark.db
def test_an_ai_app_chat_refuses_an_undo_that_would_queue_again(db, user):
    from app.services.studio_placement import MCP_ORIGIN, STUDIO_ORIGIN_KEY

    x, threads = make_x_connection(db, user), make_threads_connection(db, user)
    draft = make_post(db, user, content="hello", status="scheduled", social_connection_id=x.id)
    db.commit()
    card = _card(x, draft=draft)
    state = _state(x, card, x, threads, **{STUDIO_ORIGIN_KEY: MCP_ORIGIN, "_user_id": str(user.id),
                                              "_turn": {"mcp_run": True}})
    state[LAST_CHANGE_KEY] = {"added": [], "edited": [], "removed": [], "setup": [
        {"post_id": "p1", "before": setup_before(_card(x, threads)),
         "cancelled": [{"connection_id": str(threads.id), "scheduled_at": LATER.isoformat()}]}]}
    before = deepcopy(state["posts"])

    result = asyncio.run(run_undo(state))

    assert (result["success"], result["code"], result.get("ask")) == (False, "drafts_only", True)
    assert "AI app" in result["error"] and "queue post 1 again" in result["error"]
    assert state["posts"] == before
    db.expire_all()
    assert draft_target_ids(draft) == [str(x.id)]


@pytest.mark.db
def test_undo_of_a_setting_clears_it_on_the_saved_draft(db, user):
    """An undone network setting (S3's set_settings records through the same helper) leaves the draft too."""
    x = make_x_connection(db, user)
    draft = make_post(db, user, content="hello", status="draft", social_connection_id=x.id,
                      per_connection_settings={str(x.id): {"reply_settings": "following"}})
    db.commit()
    card = _card(x, draft=draft, per_connection_settings={str(x.id): {"reply_settings": "following"}})
    state = _state(x, card, x, _user_id=str(user.id))
    state[LAST_CHANGE_KEY] = {"added": [], "edited": [], "removed": [], "setup": [
        {"post_id": "p1", "before": setup_before(_card(x)), "cancelled": []}]}

    result = asyncio.run(run_undo(state))

    assert result["success"], result
    assert "reply_settings" not in (state["posts"][0]["per_connection_settings"].get(str(x.id)) or {})
    db.expire_all()
    assert "reply_settings" not in ((draft.per_connection_settings or {}).get(str(x.id)) or {})
    [card_] = setup_cards(state, state["posts"], state[TURN_SETUP_UNDO_KEY])
    assert card_["setup_changes"] == [{"connection_id": str(x.id), "change": "settings", "keys": ["reply_settings"]}]
    assert card_["card_focus"]["panel"] == "settings"


def test_a_mixed_turns_receipt_lists_the_edits_own_version_and_focuses_its_tab():
    """Fix round 1: "make it shorter and only for X" — the edit made X's own version before the setup op
    recorded its before-state; the receipt reads the undo's turn-start before-state, so it lists X's text
    beside Threads' removal and opens X's tab on its text."""
    state = _state(X, {}, X, TH)
    start = {"id": "p1", "post": "long", "social_connection_id": "x1", "accounts_set": True,
             "per_connection_settings": {"th1": {"target": True}}}
    edited = {**start, "own_versions": ["x1"], "per_connection_settings": {
        "th1": {"target": True}, "x1": {"parts_override": ["short"]}}}
    after = {**edited, "per_connection_settings": {"x1": {"parts_override": ["short"]}}}
    history = {"id": "h1", "original_post_id": "p1", "post": "long", "archived_at": "2026-11-27T09:00:00"}
    state.update(posts=[after], **{TURN_SETUP_UNDO_KEY: [{"post_id": "p1", "before": setup_before(edited),
                                                          "cancelled": []}]})

    undo = change_delta({"posts": [start]}, [after], [history], setup=state[TURN_SETUP_UNDO_KEY])
    delta = turn_setup_delta(state, [after], 1000.0, setup=undo[LAST_CHANGE_KEY]["setup"])

    [card] = delta[ACTION_CARDS_LOG_KEY][-1]["cards"]
    assert card["setup_changes"] == [{"connection_id": "th1", "change": "removed"},
                                     {"connection_id": "x1", "change": "own_text"}]
    assert card["card_focus"] == {"post_id": "p1", "account_id": "x1", "panel": "text"}
    assert delta[TURN_SETUP_UNDO_KEY] is None


def test_a_key_dropped_at_its_default_or_foreign_to_the_network_is_no_settings_change():
    """S7's walk: an X draft from the composer stores ``is_ghost: false`` (Threads' key); the card's save of
    a reply setting drops it. The receipt names Who can reply alone — a key absent at its schema default, or
    one the account's network has no field for, is no change."""
    state = _state(X, {}, X, TH)
    before = {"id": "p1", "post": "hi", "social_connection_id": "x1", "accounts_set": True,
              "per_connection_settings": {"x1": {"is_ghost": False, "share_with_followers": True},
                                          "th1": {"target": True}}}
    after = {**before, "per_connection_settings": {"x1": {"reply_settings": "following"},
                                                   "th1": {"target": True, "reply_control": "everyone"}}}
    state.update(posts=[after])

    [card] = setup_cards(state, [after], [{"post_id": "p1", "before": setup_before(before), "cancelled": []}])
    assert card["setup_changes"] == [{"connection_id": "x1", "change": "settings", "keys": ["reply_settings"]}]


# -- a receipt's own Undo ------------------------------------------------------------------------

def _receipt_turn(user, state, *ops) -> str:
    """A setup turn as the runner ends it, its receipt logged: that card's id."""
    start = deepcopy(state)
    state["_user_id"] = str(user.id)
    run_plan(str(user.id), state, SchedulePlan.model_validate({"operations": list(ops)}))
    undo = change_delta(start, state["posts"], state.get("archived_posts") or [], setup=state.get(TURN_SETUP_UNDO_KEY) or [])
    state.update(undo)
    state.update(turn_setup_delta(state, state["posts"], 1000.0, setup=undo[LAST_CHANGE_KEY]["setup"]))
    [card] = state[ACTION_CARDS_LOG_KEY][-1]["cards"]
    return card["offer_id"]


def _two_posts(db, user):
    x, threads = make_x_connection(db, user), make_threads_connection(db, user, platform_username="me_th")
    drafts = [make_post(db, user, content=f"post {n}", status="draft", social_connection_id=x.id,
                        per_connection_settings={str(threads.id): {"target": True}}) for n in (1, 2)]
    db.commit()
    cards = [_card(x, threads, draft=d, id=f"p{n}", post=f"post {n}") for n, d in enumerate(drafts, 1)]
    state = _state(x, cards[0], x, threads)
    state["posts"] = cards
    return x, threads, drafts, state


@pytest.mark.db
def test_a_receipts_undo_takes_back_its_own_change_never_a_later_hand_edit_of_another_post(db, user):
    """The qa re-walk: post 2's accounts changed by a turn, then post 3 (here 1) edited by hand — the last change.
    Post 2's receipt Undo puts post 2's accounts back and leaves the hand edit; the chat's last change is the undo."""
    from app.services.sessions.setup_card_undo import undo_setup_card

    x, threads, (d1, d2), state = _two_posts(db, user)
    offer = _receipt_turn(user, state, {"action": "set_accounts", "accounts_mode": "remove", "list": "board",
                                        "position": 2, "connection_ids": [str(threads.id)]})
    # a hand edit of post 1 since: the chat's last change now
    state["posts"][0] = {**state["posts"][0], "post": "post 1 by hand"}
    state[LAST_CHANGE_KEY] = {"added": [], "edited": [{"post_id": "p1", "version_id": "v-hand"}], "removed": []}
    db.expire_all()
    assert draft_target_ids(d2) == [str(x.id)]

    delta = asyncio.run(undo_setup_card(state, str(user.id), offer))

    assert delta["posts"][0]["post"] == "post 1 by hand"
    assert delta["posts"][1]["per_connection_settings"][str(threads.id)]["target"] is True
    db.expire_all()
    assert draft_target_ids(d2) == [str(x.id), str(threads.id)]
    [card] = delta[ACTION_CARDS_LOG_KEY][-1]["cards"]
    assert card["undone"] is True and "undo_note" not in card
    assert [e["post_id"] for e in delta[LAST_CHANGE_KEY]["setup"]] == ["p2"]  # a typed "undo" now redoes it
    assert delta[TURN_SETUP_UNDO_KEY] is None

    from app.services.sessions.setup_card_undo import SetupUndoRefused

    with pytest.raises(SetupUndoRefused) as again:
        asyncio.run(undo_setup_card({**state, **delta}, str(user.id), offer))
    assert again.value.code == "undone"
    assert asyncio.run(undo_setup_card(state, str(user.id), "no-such-card")) is None


@pytest.mark.db
def test_a_receipts_undo_refuses_when_its_post_changed_since(db, user):
    """A hand edit of the same post's accounts, versions or settings since: restoring would lose it, so the Undo
    refuses with the reason and writes nothing."""
    from app.services.sessions.setup_card_undo import SetupUndoRefused, undo_setup_card

    x, threads, (d1, d2), state = _two_posts(db, user)
    offer = _receipt_turn(user, state, {"action": "set_accounts", "accounts_mode": "remove", "list": "board",
                                        "position": 2, "connection_ids": [str(threads.id)]})
    as_left = deepcopy(state)
    pcs = deepcopy(state["posts"][1]["per_connection_settings"])
    pcs[str(x.id)] = {**(pcs.get(str(x.id)) or {}), "reply_settings": "following"}
    state["posts"][1] = {**state["posts"][1], "per_connection_settings": pcs}

    with pytest.raises(SetupUndoRefused) as refused:
        asyncio.run(undo_setup_card(state, str(user.id), offer))

    assert refused.value.code == "changed"
    assert refused.value.message.startswith("Post 2 changed since")
    db.expire_all()
    assert draft_target_ids(d2) == [str(x.id)]
    # a text-only edit of post 2 since touches none of the fields the undo restores: it runs, the text stays
    as_left["posts"][1] = {**as_left["posts"][1], "post": "post 2 by hand"}
    d2.content = "post 2 by hand"  # the hand edit saved its draft too, as the card's PUT does
    db.commit()
    delta = asyncio.run(undo_setup_card(as_left, str(user.id), offer))
    assert delta["posts"][1]["post"] == "post 2 by hand"
    assert delta["posts"][1]["per_connection_settings"][str(threads.id)]["target"] is True


def _fold(state) -> None:
    """The undo's turn ended as the runner ends it: its own record becomes the last change."""
    state.update(change_delta(state, state["posts"], state.get("archived_posts") or [],
                              setup=state.get(TURN_SETUP_UNDO_KEY) or []))
    state[TURN_SETUP_UNDO_KEY] = None


@pytest.mark.db
def test_each_undo_says_the_account_change_it_made_never_the_one_it_took_back(db, user):
    """The qa re-walk: Threads taken off post 2, its receipt's Undo put it back, then a typed "undo" — the
    redo took Threads off again, but the reply said "with Threads included again". Each undo's line names
    what that restore did, from its own record: taken off, then added, then taken off again; a setting too."""
    from app.services.sessions.setup_card_undo import undo_setup_card

    x, threads, (d1, d2), state = _two_posts(db, user)
    offer = _receipt_turn(user, state, {"action": "set_accounts", "accounts_mode": "remove", "list": "board",
                                        "position": 2, "connection_ids": [str(threads.id)]})
    state.update(asyncio.run(undo_setup_card(state, str(user.id), offer)))  # the receipt's Undo: Threads back
    assert state["posts"][1]["per_connection_settings"][str(threads.id)]["target"] is True

    redo = asyncio.run(run_undo(state))  # the typed "undo" redoes it

    assert redo["success"], redo
    assert "post 2 is back as it was: Threads @me_th taken off" in redo["line"] and "added" not in redo["line"]
    db.expire_all()
    assert draft_target_ids(d2) == [str(x.id)]
    _fold(state)
    again = asyncio.run(run_undo(state))  # a second typed "undo"
    assert "post 2 is back as it was: Threads @me_th added" in again["line"] and "taken off" not in again["line"]

    # a setting: the undo of a settings change names the setting it put back
    _fold(state)
    pcs = deepcopy(state["posts"][0]["per_connection_settings"])
    pcs[str(x.id)] = {**(pcs.get(str(x.id)) or {}), "reply_settings": "following"}
    state[LAST_CHANGE_KEY] = {"added": [], "edited": [], "removed": [], "setup": [
        {"post_id": "p1", "before": setup_before(state["posts"][0]), "cancelled": []}]}
    state["posts"][0] = {**state["posts"][0], "per_connection_settings": pcs}
    d1.per_connection_settings = pcs
    db.commit()
    setting = asyncio.run(run_undo(state))
    assert setting["success"], setting
    assert "post 1 is back as it was:" in setting["line"] and "reply settings put back" in setting["line"]
