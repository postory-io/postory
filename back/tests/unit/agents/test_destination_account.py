"""/A6/A7: a named network's account, the connected-accounts line and
the no-account replies.

"Write a post for Threads" in a chat whose main account is X was saved and
scheduled to X. The network is the planner's validated ``destination_platform``
(``post_limits.TURN_DESTINATION_KEY``); ``destination_account`` maps it to the
user's account there. Pure: the connected accounts are given in state
(``CONNECTED_ACCOUNTS_KEY``), no database, no model.
"""

from __future__ import annotations

from app.agents.graph.pipeline import destination_account as da
from app.agents.graph.pipeline.op_accounts import named_accounts, resolve_accounts
from app.agents.graph.pipeline.schedule_schemas import ScheduleOp
from app.agents.graph.schedule_finalize import result_line
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from app.agents.shared.state_helpers import build_selected_account_line
from app.agents.tools.post_limits import (
    TURN_DESTINATION_ACCOUNT_KEY,
    TURN_DESTINATION_KEY,
    platform_caps,
    resolve_char_limit,
    set_turn_destination,
)
from app.services.sessions.accounts import CONTEXTS_KEY
from app.services.studio_drafts import ACCOUNTS_CLEARED_KEY

X = "11111111-0000-0000-0000-000000000001"
TH = "11111111-0000-0000-0000-000000000002"
TH2 = "11111111-0000-0000-0000-000000000003"
BS = "11111111-0000-0000-0000-000000000004"
LI = "11111111-0000-0000-0000-000000000005"
FOREIGN = "99999999-0000-0000-0000-000000000009"

ACC = {
    X: {"id": X, "platform": "x", "username": "walk_x"},
    TH: {"id": TH, "platform": "threads", "username": "walk_threads"},
    TH2: {"id": TH2, "platform": "threads", "username": "second_threads"},
    BS: {"id": BS, "platform": "bluesky", "username": "walk.bsky.social"},
    LI: {"id": LI, "platform": "linkedin", "username": "walk-li"},
}


def _state(chat: list[str], connected: list[str], destination: str | None = "threads") -> dict:
    """A chat with ``chat`` accounts (main first) of a user with ``connected``."""
    state: dict = {
        "_user_id": "u-1",
        CONNECTED_ACCOUNTS_KEY: [dict(ACC[i]) for i in connected],
        TURN_DESTINATION_KEY: destination,
    }
    if chat:
        main = ACC[chat[0]]
        state.update({
            "social_connection_id": main["id"],
            "social_connection_platform": main["platform"],
            "social_connection_username": main["username"],
            "_social_connection_data": {},
            "social_connection_ids": list(chat),
            CONTEXTS_KEY: {
                i: {"platform": ACC[i]["platform"], "username": ACC[i]["username"]} for i in chat[1:]
            },
        })
    return state


def _staged(state: dict, post_id: str = "p1") -> dict:
    state[f"_pending_post:{post_id}"] = {"id": post_id, "post": "hello", "content_platform": "threads"}
    return state


# --- which account a named network goes to ------------------------------------

def test_one_connected_account_on_the_named_network_gets_the_post():
    state = _staged(_state([X], [X, TH, BS, LI]))
    pick = da.resolve_destination_account(state)
    assert pick["status"] == da.PICKED and pick["id"] == TH
    da.apply_destination_account(state, "p1")
    post = state["_pending_post:p1"]
    assert post["social_connection_id"] == TH and not post.get(ACCOUNTS_CLEARED_KEY)
    # The post goes to Threads alone: no version for the chat's X account.
    from app.agents.graph.pipeline.versions import chat_accounts
    assert da.version_accounts(state, chat_accounts(state)) == []
    # A schedule that names no account takes the post's own: Threads, never X.
    assert resolve_accounts(state, ScheduleOp(action="schedule"), session_post=post) == [TH]
    note = da.destination_notes(state, 1)[0]
    assert "Threads" in note and "@walk_threads" in note


def test_no_account_on_the_named_network_leaves_the_post_on_none_and_says_connect():
    state = _staged(_state([X], [X, BS]))
    pick = da.resolve_destination_account(state)
    assert pick["status"] == da.NONE and pick["id"] is None
    da.apply_destination_account(state, "p1")
    post = state["_pending_post:p1"]
    assert post["social_connection_id"] is None and post[ACCOUNTS_CLEARED_KEY] is True
    # Never silently X: the schedule asks which account.
    assert resolve_accounts(state, ScheduleOp(action="schedule"), session_post=post) == []
    note = da.destination_notes(state, 1)[0]
    assert "no Threads account connected" in note and "Channels" in note


def test_several_accounts_on_the_named_network_ask_which():
    state = _staged(_state([X], [X, TH, TH2]))
    pick = da.resolve_destination_account(state)
    assert pick["status"] == da.SEVERAL and pick["id"] is None
    da.apply_destination_account(state, "p1")
    assert state["_pending_post:p1"][ACCOUNTS_CLEARED_KEY] is True
    note = da.destination_notes(state, 1)[0]
    assert "2 Threads accounts" in note and "@walk_threads" in note and "@second_threads" in note


def test_a_chat_account_on_the_named_network_wins_and_is_the_only_version():
    state = _staged(_state([X, TH, BS], [X, TH, TH2, BS]))
    pick = da.resolve_destination_account(state)
    assert pick["status"] == da.PICKED and pick["id"] == TH
    from app.agents.graph.pipeline.versions import chat_accounts
    assert [a[0] for a in da.version_accounts(state, chat_accounts(state))] == [TH]


def test_main_account_on_the_named_network_keeps_it_and_drops_other_networks_versions():
    state = _staged(_state([X, BS], [X, BS], destination="x"))
    pick = da.resolve_destination_account(state)
    assert pick["status"] == da.MAIN
    da.apply_destination_account(state, "p1")
    assert "social_connection_id" not in state["_pending_post:p1"]  # inherits the main
    from app.agents.graph.pipeline.versions import chat_accounts
    assert [a[0] for a in da.version_accounts(state, chat_accounts(state))] == [X]


def test_nothing_changes_without_a_named_network_or_for_a_writing_only_one(meta_preview):
    for destination in (None, "instagram"):
        state = _staged(_state([X, BS], [X, TH, BS], destination=destination))
        assert da.resolve_destination_account(state) is None
        da.apply_destination_account(state, "p1")
        assert "social_connection_id" not in state["_pending_post:p1"]
        from app.agents.graph.pipeline.versions import chat_accounts
        assert len(da.version_accounts(state, chat_accounts(state))) == 2
        assert da.destination_notes(state, 1) == []


def test_main_on_the_network_with_no_other_account_changes_nothing():
    state = _state([TH], [X, TH])
    assert da.resolve_destination_account(state) is None


def test_no_chat_account_and_one_on_the_network_gets_it():
    state = _staged(_state([], [TH, BS]))
    pick = da.resolve_destination_account(state)
    assert pick["status"] == da.PICKED and pick["id"] == TH


def test_the_cap_is_the_picked_accounts_not_the_free_x_main():
    """A free X main capped a Threads post at 280; the Threads account takes 500."""
    from app.services.networks.registry import get_provider

    state = _state([X], [X, TH])
    threads = get_provider("threads").text.limit
    x = get_provider("x").text.limit
    assert min(platform_caps(state, "threads"))[0] == x  # before: the X main's 280
    da.resolve_destination_account(state)
    assert platform_caps(state, "threads") == [(threads, "Threads")]
    assert resolve_char_limit(state, None, "threads")[0] == threads


def test_a_new_destination_clears_the_last_pick():
    state = _state([X], [X, TH])
    da.resolve_destination_account(state)
    assert state[TURN_DESTINATION_ACCOUNT_KEY]
    set_turn_destination(state, None)
    assert state[TURN_DESTINATION_ACCOUNT_KEY] is None


def test_schedule_may_name_a_connected_account_not_in_the_chat_never_a_foreign_one():
    state = _state([X], [X, TH])
    post = {"id": "p1"}
    assert named_accounts(state, ScheduleOp(action="schedule", connection_ids=[TH])) == [TH]
    assert resolve_accounts(state, ScheduleOp(action="schedule", connection_ids=[TH]), session_post=post) == [TH]
    assert named_accounts(state, ScheduleOp(action="schedule", connection_ids=[FOREIGN])) == []


# --- every connected account in the agent's account line ----------------------

def test_account_line_lists_every_connected_account_and_marks_the_chats():
    line = build_selected_account_line(_state([X, BS], [X, TH, BS, LI], destination=None))
    assert "Selected account: X (Twitter) (@walk_x)" in line
    assert "Connected accounts (4" in line
    for handle in ("@walk_x", "@walk_threads", "@walk.bsky.social", "@walk-li"):
        assert handle in line
    assert "@walk_x) — main account of this chat" in line
    assert "@walk.bsky.social) — in this chat" in line
    assert "@walk_threads) —" not in line
    assert '"Write for"' in line and "/settings/channels" in line


def test_account_line_with_nothing_connected_and_with_an_unread_list():
    line = build_selected_account_line(_state([], [], destination=None))
    assert "none selected" in line and "Connected accounts: none" in line and "Channels" in line
    unread = {"social_connection_id": None}  # no user: nothing read, nothing claimed
    assert "Connected accounts" not in build_selected_account_line(unread)


# --- no account chosen vs none connected ----------------------------------------

def test_no_account_says_connect_on_channels_when_none_is_connected():
    state = _state([], [], destination=None)
    r = {"op": "schedule", "ok": False, "code": "no_account"}
    en, uk = result_line(state, r, False), result_line(state, r, True)
    assert "no social account connected" in en and "Channels" in en and "Write for" not in en
    assert "«Канали»" in uk and "Писати для" not in uk
    # A post on no account, with nothing to pick: connect, not "pick one on its card".
    assert result_line(state, {**r, "code": "needs_account"}, False) == en


def test_no_account_says_pick_with_write_for_when_some_are_connected():
    state = _state([], [X, TH], destination=None)
    r = {"op": "place", "ok": False, "code": "no_account"}
    en, uk = result_line(state, r, False), result_line(state, r, True)
    assert "[[WRITE_FOR]]" in en and "Channels" not in en  # filled with the UI's label (reply_language)
    assert "«Писати для»" in uk
    assert "Accounts" not in en and "Акаунт" not in uk
    assert "card" in result_line(state, {**r, "code": "needs_account"}, False)


def test_an_unread_account_list_never_re_points_the_post():
    state = _state([X], [X, TH])
    state[CONNECTED_ACCOUNTS_KEY] = None
    state.pop("_user_id")
    assert da.resolve_destination_account(state) is None


def test_the_write_for_button_is_named_as_the_ui_labels_it_whatever_the_translator_says(monkeypatch):
    """/3: a uk reply said «…» for the «…» button — the
    translator reworded the English label. It is a slot now, filled after."""
    import asyncio

    from app.agents.graph import reply_language
    from app.agents.shared.constants import UI_LOCALE_KEY

    class Translator:
        async def complete_result(self, prompt, **kwargs):
            body = prompt.rsplit("Message:\n", 1)[1]
            assert "Write for" not in body and "[[WRITE_FOR]]" in body
            return type("R", (), {"text": body.replace("No account is chosen for this chat", "Не вибрано акаунт")})()

    monkeypatch.setenv("REPLY_LANGUAGE_CACHE", "off")
    monkeypatch.setattr("app.services.llm.get_llm_client", lambda: Translator())
    line = result_line(_state([], [X, TH], destination=None), {"op": "place", "ok": False, "code": "no_account"}, False)
    en = asyncio.run(reply_language.localize_reply({}, line))
    assert '"Write for" button' in en and "[[" not in en
    uk = asyncio.run(reply_language.localize_reply(
        {UI_LOCALE_KEY: "uk", reply_language.REPLY_LANGUAGE_KEY: "Ukrainian"}, line))
    assert "«Писати для» button" in uk and "Не вибрано акаунт" in uk


def test_a_sets_first_account_leads_whatever_the_chats_main_one_is():
    """A live turn: an X chat wrote a LinkedIn-first Set's post for X."""
    from types import SimpleNamespace

    from app.agents.shared.turn_quotes import AGENT_READ
    from app.agents.tools.post_limits import TURN_ALSO_KEY

    plan = SimpleNamespace(destination_accounts=[LI, X], destination_accounts_quote=AGENT_READ)
    for in_order, lead in ((True, LI), (False, X)):
        state = _state([X], [X, LI], "linkedin")
        state[TURN_ALSO_KEY] = ["x"]
        state[da.IN_ORDER_KEY] = in_order
        pick = da.resolve_destination_account(state, plan=plan)
        assert pick["id"] == lead and [p["id"] for p in pick["also"]] == [X if lead == LI else LI]
        assert state[TURN_DESTINATION_KEY] == ACC[lead]["platform"]
