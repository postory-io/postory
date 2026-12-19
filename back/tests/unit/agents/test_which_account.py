""""schedule it on Threads tomorrow at 9" with two Threads
accounts went to one the planner chose (2/3) or both (1/3), and the reply only
said "on Threads". The planner now quotes the words that pick WHICH account
(``ScheduleOp.accounts_quote``); with none this turn (or in the request the last
turn asked about), several accounts on the named network make the op ask which,
naming the handles. "on both" stated by the user stays a choice: its quote.
"""

from __future__ import annotations

import pytest

from app.agents.graph.pipeline.op_accounts import which_account, which_account_line
from app.agents.graph.pipeline.op_accounts import resolve_accounts
from app.agents.graph.pipeline.schedule_schemas import ScheduleOp
from app.agents.graph.schedule_finalize import result_line
from app.agents.shared.turn_quotes import ASKED_REQUEST_KEY

X = {"id": "x-1", "platform": "x", "username": "main"}
TA = {"id": "th-a", "platform": "threads", "username": "anna"}
TB = {"id": "th-b", "platform": "threads", "username": "bob"}
POST = {"id": "s1", "social_connection_id": "x-1"}


def _state(message: str, **extra) -> dict:
    return {"_turn_message": message, "_connected_accounts": [X, TA, TB], "social_connection_id": "x-1",
            "social_connection_ids": ["x-1"], **extra}


def _op(ids, quote="", every=False):
    return ScheduleOp(action="schedule", connection_ids=ids, accounts_quote=quote, every_account=every)


@pytest.mark.parametrize("ids", [["th-a"], ["th-a", "th-b"]])
def test_a_network_named_alone_with_two_accounts_asks_which(ids):
    state = _state("schedule it on Threads tomorrow at 9")
    assert which_account(state, ids, "") == {"network": "threads", "handles": ["anna", "bob"]}
    assert resolve_accounts(state, _op(ids), session_post=POST) == []  # never the chat's X, never a guess


@pytest.mark.parametrize("message, ids, quote, every", [
    ("schedule it on @bob tomorrow at 9", ["th-b"], "@bob", False),
    ("schedule it on both my Threads accounts tomorrow at 9", ["th-a", "th-b"], "both my Threads accounts", True),
])
def test_the_users_own_pick_stands(message, ids, quote, every):
    state = _state(message)
    assert which_account(state, ids, quote, every=every) == {}
    assert resolve_accounts(state, _op(ids, quote, every), session_post=POST) == ids


def test_the_answer_to_which_one_picks_at_the_asked_time():
    state = _state("@bob", **{ASKED_REQUEST_KEY: "schedule it on Threads tomorrow at 9"})
    assert resolve_accounts(state, _op(["th-b"], "@bob"), session_post=POST) == ["th-b"]


def test_a_quote_the_user_never_wrote_picks_nothing():
    state = _state("schedule it on Threads tomorrow at 9")
    assert which_account(state, ["th-a"], "@anna")["handles"] == ["anna", "bob"]


def test_one_account_on_the_network_or_the_chats_own_is_no_question():
    assert which_account(_state("schedule it on X"), ["x-1"], "") == {}
    in_chat = _state("schedule it on Threads", social_connection_ids=["x-1", "th-a"])
    assert which_account(in_chat, ["th-a"], "") == {}  # the chat holds one of them: that one


def test_the_question_names_the_handles_in_both_languages():
    params = {"network": "threads", "handles": ["anna", "bob"]}
    assert which_account_line(params, False) == "You have 2 Threads accounts (@anna, @bob) — say which one it goes to."
    assert which_account_line(params, True) == "У вас 2 акаунти Threads (@anna, @bob) — скажіть, у який із них його надіслати."
    line = result_line({}, {"op": "schedule", "code": "needs_account", "params": params}, False)
    assert line.startswith("You have 2 Threads accounts")


def test_a_post_on_no_account_with_no_ids_asks_on_the_network_it_was_written_for():
    post = {"id": "s1", "content_platform": "threads", "accounts_cleared": True}
    assert which_account(_state("schedule it tomorrow at 9"), [], "", post)["handles"] == ["anna", "bob"]
    assert which_account(_state("schedule it tomorrow at 9"), [], "", {"id": "s1"}) == {}


def test_a_version_tab_click_carries_its_account_and_never_asks():
    state = _state("Queue", _turn_button_connection_ids=["th-b"])
    assert which_account(state, ["th-b"], "") == {}
    assert which_account(state, ["th-a"], "")["handles"] == ["anna", "bob"]  # not the clicked one



# --- the planner's ids stand only as the user's pick ---------------------------

QX = {"id": "q-x", "platform": "x", "username": "qa_x"}
ALPHA = {"id": "q-alpha", "platform": "threads", "username": "qa_alpha"}
BETA = {"id": "q-beta", "platform": "threads", "username": "qa_beta"}
BOTH = ["q-alpha", "q-beta"]
QPOST = {"id": "s1", "social_connection_id": "q-alpha", "content_platform": "threads"}


def _qa_state(message: str, chat=("q-alpha",), **extra) -> dict:
    return {"_turn_message": message, "_connected_accounts": [QX, ALPHA, BETA], "social_connection_id": chat[0],
            "social_connection_platform": "threads", "social_connection_ids": list(chat), **extra}


@pytest.mark.parametrize("quote", ["", "on Threads"])
def test_a_network_named_alone_goes_to_the_chats_one_account_there_not_both(quote):
    """The chat holds Threads @qa_alpha; "schedule it on Threads tomorrow at 9" with the
    planner's ids both Threads accounts (and, against its schema, "on Threads" as the pick) went to both."""
    state = _qa_state("schedule it on Threads tomorrow at 9")
    assert which_account(state, BOTH, quote) == {}
    assert resolve_accounts(state, _op(BOTH, quote), session_post=QPOST) == ["q-alpha"]


def test_a_network_named_alone_with_both_in_the_chat_asks_which():
    state = _qa_state("schedule it on Threads tomorrow at 9", chat=BOTH)
    assert which_account(state, BOTH, "on Threads") == {"network": "threads", "handles": ["qa_alpha", "qa_beta"]}
    assert resolve_accounts(state, _op(BOTH, "on Threads"), session_post=QPOST) == []


def test_a_handle_in_the_users_words_picks_that_account():
    state = _qa_state("schedule it on Threads @qa_beta tomorrow at 9")
    assert resolve_accounts(state, _op(["q-beta"], "on Threads @qa_beta"), session_post=QPOST) == ["q-beta"]


def test_both_my_accounts_takes_both_only_with_the_planners_flag():
    state = _qa_state("schedule it on both my Threads accounts tomorrow at 9")
    quote = "both my Threads accounts"
    assert resolve_accounts(state, _op(BOTH, quote, every=True), session_post=QPOST) == BOTH
    assert resolve_accounts(state, _op(BOTH, quote), session_post=QPOST) == ["q-alpha"]


def test_the_second_one_answering_our_which_question_picks_it():
    from app.agents.shared.turn_quotes import ASKED_ACCOUNT_KEY, remember_account_ask, start_turn_request

    state = _qa_state("schedule it on Threads tomorrow at 9", chat=BOTH)
    remember_account_ask(state, [{"code": "needs_account", "params": {"held": 1}}])
    start_turn_request(state)
    state["_turn_message"] = "the second one"
    assert state[ASKED_ACCOUNT_KEY] is True
    assert resolve_accounts(state, _op(["q-beta"], "the second one"), session_post=QPOST) == ["q-beta"]
    start_turn_request(state)  # one turn only
    assert resolve_accounts(state, _op(["q-beta"], "the second one"), session_post=QPOST) == []


# --- a calendar entry is no exception: its own account there, else it asks ------------------

def test_a_calendar_draft_takes_its_own_account_on_the_network():
    state = _qa_state("schedule the first one on Threads tomorrow at 9", chat=BOTH)
    item = {"kind": "draft", "post_id": "d1", "connection_id": "q-beta"}
    assert resolve_accounts(state, _op(BOTH), item=item) == ["q-beta"]


def test_a_calendar_draft_off_the_network_asks_which_never_the_planners_guess(monkeypatch):
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY, _Run

    monkeypatch.setattr("app.services.studio_actions._owned_post", lambda db, user, post_id: object())
    state = _qa_state("schedule the first one on Threads tomorrow at 9", chat=BOTH)
    item = {"kind": "draft", "post_id": "d1", "connection_id": "q-x"}
    state[SCHEDULE_LIST_KEY] = [item]
    assert resolve_accounts(state, _op(BOTH), item=item) == []
    run = _Run(None, None, state)
    run.run(ScheduleOp(action="schedule", list="calendar", position=1, connection_ids=BOTH,
                       at_local="2030-11-22T09:00", at_quote="tomorrow at 9"))
    assert [(r["code"], r["params"].get("handles")) for r in run.results] == [
        ("needs_account", ["qa_alpha", "qa_beta"])]
    line = result_line(state, run.results[0], False)
    assert line == "You have 2 Threads accounts (@qa_alpha, @qa_beta) — say which one it goes to."


def test_a_calendar_draft_with_no_account_named_is_as_before():
    state = _qa_state("schedule the first one tomorrow at 9")
    assert resolve_accounts(state, _op([]), item={"kind": "draft", "post_id": "d1"}) == ["q-alpha"]


# --- a network named with no ids: never the target's account on another network -------

CAL_MSG = "schedule my draft in my calendar on Threads tomorrow at 9"
X_DRAFT = {"kind": "draft", "post_id": "d1", "connection_id": "q-x"}


def _net_op(network="threads", quote="on Threads", **extra):
    return ScheduleOp(action="schedule", network=network, network_quote=quote, **extra)


def test_a_calendar_x_draft_named_for_threads_asks_which_never_x(monkeypatch):
    """Plan ('schedule', 10, [], '', 'tomorrow at 9') put the X draft on X."""
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY, _Run

    monkeypatch.setattr("app.services.studio_actions._owned_post", lambda db, user, post_id: object())
    state = _qa_state(CAL_MSG, chat=("q-x", "q-alpha", "q-beta"))
    assert resolve_accounts(state, _net_op(), item=X_DRAFT) == []
    state[SCHEDULE_LIST_KEY] = [X_DRAFT]
    run = _Run(None, None, state)
    run.run(_net_op(list="calendar", position=1, at_local="2030-11-22T09:00", at_quote="tomorrow at 9"))
    assert [(r["code"], r["params"].get("handles")) for r in run.results] == [
        ("needs_account", ["qa_alpha", "qa_beta"])]


def test_a_calendar_x_draft_named_for_threads_with_one_threads_account_takes_it():
    state = _qa_state(CAL_MSG, chat=("q-x",), _connected_accounts=[QX, ALPHA])
    assert resolve_accounts(state, _net_op(), item=X_DRAFT) == ["q-alpha"]


def test_a_board_post_already_on_the_named_network_is_unchanged():
    state = _qa_state("schedule it on Threads tomorrow at 9")
    assert resolve_accounts(state, _net_op(), session_post=QPOST) == ["q-alpha"]


def test_a_network_the_user_never_wrote_changes_nothing():
    state = _qa_state("schedule my draft in my calendar tomorrow at 9", chat=("q-x", "q-alpha", "q-beta"))
    assert resolve_accounts(state, _net_op(), item=X_DRAFT) == ["q-x"]


def test_a_network_with_no_account_connected_says_so():
    from app.agents.graph.pipeline.op_accounts import op_ask

    state = _qa_state("schedule it on Bluesky tomorrow at 9")
    op = _net_op("bluesky", "on Bluesky")
    assert resolve_accounts(state, op, session_post=QPOST) == []
    params = op_ask(state, op, QPOST)
    assert params == {"network": "bluesky", "handles": []}
    assert which_account_line(params, False) == ("You have no Bluesky account connected — connect one on the "
                                                 "Channels page, then ask me again.")
    line = result_line(state, {"op": "schedule", "code": "needs_account", "params": params}, False)
    assert line == which_account_line(params, False)


# --- a mis-copied quote: the handle typed whole still picks --------------------------

VP = {"id": "vp", "platform": "x", "username": "janetroe"}
VUP = {"id": "vup", "platform": "x", "username": "janet_roe"}
PIO = {"id": "pio", "platform": "x", "username": "postory_io"}
BSKY = {"id": "bs", "platform": "bluesky", "username": "janet.bsky.social"}


def _three_x(message: str, **extra) -> dict:
    return {"_turn_message": message, "_connected_accounts": [VUP, PIO, VP, BSKY], "social_connection_id": "bs",
            "social_connection_ids": ["bs"], **extra}


@pytest.mark.parametrize("message", ["schedule post 2 on @janetroe for Saturday 11:00",
                                     "schedule post 2 on janetroe for Saturday 11:00",
                                     "schedule post 2 on @JanetRoe."])
def test_a_mis_copied_quote_keeps_the_planners_pick_of_the_handle_typed(message):
    """The planner gave the right id but quoted the look-alike handle; it asked which one."""
    state = _three_x(message)
    assert resolve_accounts(state, _op(["vp"], "@janet_roe"), session_post=POST) == ["vp"]
    assert resolve_accounts(state, _op(["vp"], ""), session_post=POST) == ["vp"]


def test_the_answer_to_which_one_may_name_the_handle_in_the_asked_turn():
    state = _three_x("Saturday 11:00", **{ASKED_REQUEST_KEY: "schedule post 2 on @janetroe"})
    assert resolve_accounts(state, _op(["vp"], "@janet_roe"), session_post=POST) == ["vp"]


@pytest.mark.parametrize("message, ids", [
    ("schedule post 2 on @janet_roe for Saturday 11:00", ["vp"]),  # the look-alike typed: never @janetroe
    ("schedule post 2 on @janetroe for Saturday 11:00", ["vup"]),  # and never the other way
    ("schedule post 2 on @janet for Saturday 11:00", ["vp"]),  # a part of a handle is no handle
    ("schedule post 2 on X for Saturday 11:00", ["vp"]),  # no handle at all
    ("schedule post 2 on @janetroe and X for Saturday", ["vp", "pio"]),  # one of two picked never typed
    ("mail me at me@example.com, post 2 on Saturday", ["vp"]),  # inside an address
])
def test_a_handle_not_typed_whole_still_asks(message, ids):
    state = _three_x(message)
    assert resolve_accounts(state, _op(ids, "@janet_roe"), session_post=POST) == []
    assert which_account(state, ids, "@janet_roe")["handles"] == ["janet_roe", "postory_io",
                                                                        "janetroe"]


def test_a_quote_holding_a_part_of_a_handle_no_longer_picks():
    """The quote's own handle check is whole-handle too: "@janetroe" never picked a "janet"."""
    short = {"id": "v", "platform": "x", "username": "janet"}
    state = {"_turn_message": "post 2 on @janetroe", "_connected_accounts": [short, VP], "social_connection_id": "bs",
             "social_connection_ids": ["bs"]}
    assert which_account(state, ["v"], "@janetroe")["handles"] == ["janet", "janetroe"]
    assert which_account(state, ["vp"], "@janetroe") == {}


def test_holds_handle_matches_whole_handles_only():
    from app.agents.shared.turn_quotes import holds_handle

    assert holds_handle("on @janet.bsky.social.", "janet.bsky.social")
    assert holds_handle("(@postory_io)", "@postory_io")
    assert not holds_handle("on @janet.bsky.social", "janet")
    assert not holds_handle("on @janet-x", "janet")
    assert not holds_handle("on @xjanet", "janet")
    assert not holds_handle("anything", "")
    assert not holds_handle("mail janetroe@example.com", "janetroe")
    assert not holds_handle("x.janetroe@example.com", "janetroe")
    assert not holds_handle("on @janetroe2", "janetroe")
    assert holds_handle("on @janetroe", "janetroe")
    assert holds_handle("janetroe, please", "janetroe")
