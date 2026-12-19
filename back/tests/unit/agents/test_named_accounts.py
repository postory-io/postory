"""An account named in the create turn's own message takes the post.

A user with two Threads accounts who wrote "Write a post about … and schedule it on Threads
@anna tomorrow at 9" (or "… on both my Threads accounts") got "You have 2 Threads accounts…
so it is on no account yet. Name the account…" and had to say the handle again. The planner's
``destination_accounts`` (connection ids) or ``destination_every_account``, their
quote this turn's words, decide the pick; and a placement
in a chat with no account says the period the user named rather than dropping it.
"""

from __future__ import annotations

from types import SimpleNamespace

from app.agents.graph.pipeline import destination_account as da
from app.agents.graph.pipeline.create_place import placement_lines
from app.agents.graph.pipeline.op_accounts import resolve_accounts
from app.agents.graph.pipeline.schedule_schemas import ScheduleOp
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from app.agents.tools.post_limits import TURN_DESTINATION_KEY

X = "11111111-0000-0000-0000-000000000001"
TA = "11111111-0000-0000-0000-000000000002"
TB = "11111111-0000-0000-0000-000000000003"
ACCOUNTS = [{"id": X, "platform": "x", "username": "walk_x"},
            {"id": TA, "platform": "threads", "username": "anna"},
            {"id": TB, "platform": "threads", "username": "bob"}]


def _state(message: str, destination: str | None = "threads") -> dict:
    return {"_user_id": "u-1", "_turn_message": message, CONNECTED_ACCOUNTS_KEY: [dict(a) for a in ACCOUNTS],
            TURN_DESTINATION_KEY: destination, "social_connection_id": X, "social_connection_platform": "x",
            "social_connection_ids": [X], "_pending_post:p1": {"id": "p1", "post": "hi", "content_platform": "threads"}}


def _plan(quote: str, ids=(), every=False, unknown=()) -> SimpleNamespace:
    return SimpleNamespace(destination_accounts=list(ids), destination_every_account=every,
                           destination_unknown_accounts=list(unknown), destination_accounts_quote=quote)


def test_a_handle_named_in_the_message_takes_the_post():
    msg = "Write a post about green tea and schedule it on Threads @bob tomorrow at 9"
    state = _state(msg)
    pick = da.resolve_destination_account(state, plan=_plan("on Threads @bob", [TB]))
    assert pick["status"] == da.PICKED and pick["id"] == TB and not pick.get("also")
    da.apply_destination_account(state, "p1")
    assert state["_pending_post:p1"]["social_connection_id"] == TB
    assert da.destination_notes(state, 1) == ["Written for your Threads account @bob — when you schedule, it goes there."]
    assert not da.said_no_account(state)


def test_both_accounts_named_take_the_post_and_its_version():
    state = _state("Write a post about green tea and schedule it on both my Threads accounts tomorrow at 9")
    pick = da.resolve_destination_account(state, plan=_plan("on both my Threads accounts", every=True))
    assert pick["id"] == TA and [p["id"] for p in pick["also"]] == [TB]
    assert [a[0] for a in da.version_accounts(state, [])] == [TA, TB]
    da.apply_destination_account(state, "p1")
    post = {**state["_pending_post:p1"], "per_connection_settings": {TB: {"target": True}}}
    assert resolve_accounts(state, ScheduleOp(action="schedule_next_slot"), session_post=post) == [TA, TB]
    assert da.destination_notes(state, 1) == [
        "Written for Threads @anna and Threads @bob, as you asked — when you schedule, it goes to each."]


def test_a_handle_only_in_the_message_names_its_network():
    state = _state("Write a post about green tea for @anna", destination=None)
    pick = da.resolve_destination_account(state, plan=_plan("for @anna", [TA]))
    assert pick["id"] == TA and state[TURN_DESTINATION_KEY] == "threads"


def test_words_not_the_users_pick_no_account(monkeypatch):
    """The quote must be the user's words; with it the planner's id is its read, its handle is not looked
    for in the words ("my second one" names an account too:, as agent v2)."""
    _no_db(monkeypatch)
    msg = "Write a post about green tea and schedule it on Threads tomorrow at 9"
    for plan in (_plan("on Threads @bob", [TB]), _plan("", [TB]), _plan("on Threads @zed", unknown=["zed"])):
        pick = da.resolve_destination_account(_state(msg), plan=plan)
        assert pick["status"] == da.UNKNOWN and pick["id"] is None, plan  # asked, never another account
    second = "Write a post about green tea for my second Threads account"
    pick = da.resolve_destination_account(_state(second), plan=_plan("for my second Threads account", [TB]))
    assert pick["id"] == TB


def test_a_period_in_a_chat_with_no_account_is_said_kept():
    state = {"_timezone": "Europe/Kyiv"}
    since = {"from": "2030-11-24T22:00:00+00:00", "until": "2030-11-30T22:00:00+00:00"}
    lines = placement_lines(state, [{"op": "place", "code": "no_account", "params": {"count": 3, **since}},
                                    *[{"op": "place", "code": "draft_saved", "params": since} for _ in range(3)]])
    assert len(lines) == 1 and lines[0].endswith(
        "They are saved to your drafts undated — once an account is chosen, ask me to place them "
        "from Nov 25, 2030 to Dec 1, 2030.")


# --- a rewrite of a post already on accounts keeps them, no "name the account" ---------------

def _rewrite_state(target: dict) -> dict:
    from app.agents.tools.post_limits import TURN_DESTINATION_KEY as KEY

    state = _state("Everyone is welcome next Saturday at 11.")
    state.update({"posts": [target], KEY: "threads"})
    return state


def test_a_rewrite_of_a_post_on_both_accounts_keeps_them_and_says_no_hint():
    """uk: scheduled on both Threads accounts, the facts answer rewrote it and the reply
    said "You have 2 Threads accounts… on no account" then "stays scheduled … on both"."""
    target = {"id": "old", "post": "x", "social_connection_id": TA, "saved_draft_id": "d1",
              "per_connection_settings": {TB: {"target": True}}}
    state = _rewrite_state(target)
    pick = da.resolve_destination_account(state, ["old"])
    assert pick["kept"] and pick["id"] == TA and [p["id"] for p in pick["also"]] == [TB]
    assert da.destination_notes(state, 1) == [] and not da.said_no_account(state)
    assert [a[0] for a in da.version_accounts(state, [])] == [TA, TB]


def test_a_rewrite_of_a_draft_on_one_account_keeps_it():
    state = _rewrite_state({"id": "old", "post": "x", "social_connection_id": TB})
    pick = da.resolve_destination_account(state, ["old"])
    assert pick["kept"] and pick["id"] == TB and not pick.get("also") and da.destination_notes(state, 1) == []


def test_a_rewrite_of_a_post_on_no_account_still_asks_which():
    from app.services.studio_drafts import ACCOUNTS_CLEARED_KEY

    state = _rewrite_state({"id": "old", "post": "x", "social_connection_id": None, ACCOUNTS_CLEARED_KEY: True})
    pick = da.resolve_destination_account(state, ["old"])
    assert pick["status"] == da.SEVERAL and da.said_no_account(state)
    assert da.destination_notes(state, 1)[0].startswith("You have 2 Threads accounts (@anna, @bob)")


def test_accounts_named_in_the_asked_request_carry_over_its_answer():
    """uk: "…" → a facts question → the answer: the post
    went on no account — the accounts' quote was checked against the answer only."""
    from app.agents.shared.turn_quotes import ASKED_REQUEST_KEY

    state = _state("We taste three coffees. Everyone is welcome next Saturday at 11.")
    state[ASKED_REQUEST_KEY] = "Write one short post about our cupping and schedule it on both my Threads accounts tomorrow"
    pick = da.resolve_destination_account(state, plan=_plan("on both my Threads accounts", every=True))
    assert pick["id"] == TA and [p["id"] for p in pick["also"]] == [TB]


def test_a_rewrite_naming_the_accounts_its_post_is_on_says_nothing_moved():
    target = {"id": "old", "post": "x", "social_connection_id": TA, "per_connection_settings": {TB: {"target": True}}}
    state = _rewrite_state(target)
    state["_turn_message"] = "Add the price; keep it on both my Threads accounts"
    pick = da.resolve_destination_account(state, ["old"], plan=_plan("on both my Threads accounts", every=True))
    assert pick["kept"] and da.destination_notes(state, 1) == []


# --- named handles per network, and a handle that is none of theirs -------------------------

def _anna_chat(message: str, destination: str | None = "threads", also=()) -> dict:
    from app.agents.tools.post_limits import TURN_ALSO_KEY

    state = _state(message, destination)
    state.update({"social_connection_id": TA, "social_connection_platform": "threads",
                  "social_connection_ids": [TA], "_social_connection_data": {"username": "anna"},
                  TURN_ALSO_KEY: list(also)})
    return state


def _no_db(monkeypatch):
    monkeypatch.setattr(da, "_load_context", lambda state, account_id: {"username": "loaded"})


def test_a_handle_and_another_network_both_take_the_post(monkeypatch):
    """The handles were dropped when another network was asked too: the post went to @anna + X."""
    from app.agents.graph.pipeline.versions import chat_accounts

    _no_db(monkeypatch)
    state = _anna_chat("Write a post about green tea on Threads @bob and X", also=["x"])
    pick = da.resolve_destination_account(state, plan=_plan("on Threads @bob", [TB]))
    assert pick["status"] == da.PICKED and pick["id"] == TB
    assert [(p["platform"], p["id"]) for p in pick["also"]] == [("x", X)]
    da.apply_destination_account(state, "p1")
    assert state["_pending_post:p1"]["social_connection_id"] == TB
    assert [a[0] for a in da.version_accounts(state, chat_accounts(state))] == [TB, X]
    note = " ".join(da.destination_notes(state, 1))
    assert "Written for Threads @bob and X @walk_x" in note and not da.said_no_account(state)


def _unresolved(state: dict, handle: str) -> None:
    from app.services.studio_drafts import ACCOUNTS_CLEARED_KEY

    assert state[da.TURN_DESTINATION_ACCOUNT_KEY]["status"] == da.UNKNOWN
    da.apply_destination_account(state, "p1")
    post = state["_pending_post:p1"]
    assert post["social_connection_id"] is None and post[ACCOUNTS_CLEARED_KEY]
    assert da.destination_notes(state, 1) == [
        f"I couldn't match @{handle} to any of your connected Threads accounts, so the post is on no account yet — "
        "name one of yours (Threads @anna, Threads @bob), or connect it on the Channels page."]
    assert da.said_no_account(state)
    assert resolve_accounts(state, ScheduleOp(action="schedule_next_slot"), session_post=post) == []


def test_an_unconnected_handle_puts_the_post_on_no_account(monkeypatch):
    """It stayed on the chat's @anna and the reply said nothing."""
    _no_db(monkeypatch)
    state = _anna_chat("Write a post about green tea for Threads @carol")
    pick = da.resolve_destination_account(state, plan=_plan("for Threads @carol", unknown=["carol"]))
    assert pick["id"] is None and pick["handles"] == ["carol"]
    _unresolved(state, "carol")


def test_a_handle_of_another_network_is_not_substituted(monkeypatch):
    _no_db(monkeypatch)
    state = _anna_chat("Write a post about green tea for Threads @walk_x")
    pick = da.resolve_destination_account(state, plan=_plan("for Threads @walk_x", [X]))
    assert pick["id"] is None
    _unresolved(state, "walk_x")


def _on_no_account(state: dict, theirs: str) -> None:
    from app.agents.graph.pipeline.versions import chat_accounts
    from app.services.studio_drafts import ACCOUNTS_CLEARED_KEY

    pick = state[da.TURN_DESTINATION_ACCOUNT_KEY]
    assert pick["status"] == da.UNKNOWN and pick["id"] is None and pick["platform"] is None and not pick.get("also")
    da.apply_destination_account(state, "p1")
    post = state["_pending_post:p1"]
    assert post["social_connection_id"] is None and post[ACCOUNTS_CLEARED_KEY]
    assert da.version_accounts(state, chat_accounts(state)) == [] and da.said_no_account(state)
    assert da.destination_notes(state, 1) == [
        "I couldn't match @carol to any of your connected accounts, so the post is on no account yet — "
        f"name one of yours ({theirs}), or connect it on the Channels page."]
    assert resolve_accounts(state, ScheduleOp(action="schedule_next_slot"), session_post=post) == []


def test_an_unconnected_handle_that_could_be_for_either_network_puts_the_post_on_none(monkeypatch):
    """"Threads @carol and X": which network @carol was for is unknown — never a guess."""
    _no_db(monkeypatch)
    state = _anna_chat("Write a post about green tea on Threads @carol and X", also=["x"])
    da.resolve_destination_account(state, plan=_plan("on Threads @carol", unknown=["carol"]))
    assert state[TURN_DESTINATION_KEY] == "threads"  # still written for the network named first
    _on_no_account(state, "X @walk_x, Threads @anna, Threads @bob")


def test_one_threads_account_and_x_no_false_x_line(monkeypatch):
    """One Threads account + X: both networks were UNKNOWN, X got no post and the reply said
    "@carol isn't one of your connected X accounts"."""
    _no_db(monkeypatch)
    state = _anna_chat("Write a post about green tea on Threads @carol and X", also=["x"])
    state[CONNECTED_ACCOUNTS_KEY] = [dict(a) for a in ACCOUNTS if a["id"] != TB]
    da.resolve_destination_account(state, plan=_plan("on Threads @carol", unknown=["carol"]))
    _on_no_account(state, "X @walk_x, Threads @anna")


def test_an_unconnected_x_handle_never_lands_on_their_x(monkeypatch):
    """One X + two Threads, "X @carol and Threads": the post went on their own X account."""
    _no_db(monkeypatch)
    state = _anna_chat("Write a post about green tea on X @carol and Threads", destination="x", also=["threads"])
    da.resolve_destination_account(state, plan=_plan("on X @carol", unknown=["carol"]))
    assert state["_pending_post:p1"].get("social_connection_id") != X
    _on_no_account(state, "X @walk_x, Threads @anna, Threads @bob")


def test_an_unconnected_handle_on_the_one_network_left_is_said_for_it(monkeypatch):
    """"Threads @carol and X @walk_x": X has its named account, so @carol was for Threads."""
    from app.agents.graph.pipeline.versions import chat_accounts

    _no_db(monkeypatch)
    state = _anna_chat("Write a post about green tea on Threads @carol and X @walk_x", also=["x"])
    pick = da.resolve_destination_account(state, plan=_plan("on Threads @carol and X @walk_x", [X], unknown=["carol"]))
    assert pick["id"] == X and [p["status"] for p in pick["also"]] == [da.UNKNOWN]
    da.apply_destination_account(state, "p1")
    assert state["_pending_post:p1"]["social_connection_id"] == X
    assert [a[0] for a in da.version_accounts(state, chat_accounts(state))] == [X]
    notes = da.destination_notes(state, 1)
    assert notes[0].startswith("Written for X @walk_x")
    assert notes[1] == ("I couldn't match @carol to any of your connected Threads accounts, so the post is not on "
                        "Threads — name one of yours (Threads @anna, Threads @bob), or connect it on the Channels page.")
    assert not da.said_no_account(state)


def test_an_unconnected_handle_with_no_network_is_on_no_account(monkeypatch):
    _no_db(monkeypatch)
    state = _anna_chat("Write a post about green tea for @carol", destination=None)
    pick = da.resolve_destination_account(state, plan=_plan("for @carol", unknown=["carol"]))
    assert pick["status"] == da.UNKNOWN and pick["id"] is None and da.said_no_account(state)
    assert da.destination_notes(state, 1) == [
        "I couldn't match @carol to any of your connected accounts, so the post is on no account yet — name one of "
        "yours (X @walk_x, Threads @anna, Threads @bob), or connect it on the Channels page."]


def test_a_schedule_naming_a_handle_with_no_account_found_is_refused():
    """``accounts_quote`` this turn's words, no ``connection_ids`` (no such account): the op went on
    the post's own account."""
    from app.agents.graph.pipeline.schedule_ops import _Run

    state = _anna_chat("Schedule it on Threads @carol tomorrow at 9")
    state["posts"] = [{"id": "p1", "post": "hi", "social_connection_id": TA}]
    op = ScheduleOp(action="schedule", position=1, at_local="2030-11-22T09:00", at_quote="tomorrow at 9",
                    accounts_quote="on Threads @carol")
    run = _Run(None, None, state)
    run.run(op)
    assert [r["code"] for r in run.results] == ["unknown_account"]


def test_a_rewrite_naming_the_one_account_its_post_is_on_says_nothing_moved():
    state = _rewrite_state({"id": "old", "post": "x", "social_connection_id": TB})
    state["_turn_message"] = "Add the price; keep it on Threads @bob"
    pick = da.resolve_destination_account(state, ["old"], plan=_plan("on Threads @bob", [TB]))
    assert pick["kept"] and pick["id"] == TB and da.destination_notes(state, 1) == []


def test_a_missing_handle_beside_named_accounts_is_said_and_the_post_stays_on_them(monkeypatch):
    """"on Threads @bob and @carol": the post went to @bob and @carol was dropped with nothing said."""
    _no_db(monkeypatch)
    carol = ("I couldn't match @carol to any of your connected accounts — name one of yours (X @walk_x, "
             "Threads @anna, Threads @bob), or connect it on the Channels page.")
    state = _anna_chat("Write a post about green tea on Threads @bob and @carol")
    pick = da.resolve_destination_account(state, plan=_plan("on Threads @bob and @carol", [TB], unknown=["carol"]))
    assert pick["id"] == TB and pick["unmatched"] == ["carol"]
    da.apply_destination_account(state, "p1")
    assert state["_pending_post:p1"]["social_connection_id"] == TB
    assert da.destination_notes(state, 1) == [
        "Written for your Threads account @bob — when you schedule, it goes there.", carol]
    assert not da.said_no_account(state)

    state = _anna_chat("Write a post about green tea on Threads @bob and X @walk_x @carol", also=["x"])
    pick = da.resolve_destination_account(
        state, plan=_plan("on Threads @bob and X @walk_x @carol", [TB, X], unknown=["carol"]))
    assert pick["id"] == TB and [p["id"] for p in pick["also"]] == [X]
    notes = da.destination_notes(state, 1)
    assert notes[0].startswith("Written for Threads @bob and X @walk_x") and notes[-1] == carol
    assert not da.said_no_account(state)
