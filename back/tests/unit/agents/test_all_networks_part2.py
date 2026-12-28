""""write a post for each of my channels" puts one post on every connected network.

It saved one post on the chat's main account with no versions: the planner had no read for
"all my networks". Its ``destination_all_networks`` (quote this turn's words) now names every
connected network that publishes, as "for X, Threads and Bluesky" would. Pure: the
connected accounts are given in state, no database, no model.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agents.graph.pipeline import destination_account as da
from app.agents.graph.pipeline.plan_actions import PlanActionFields
from app.agents.graph.pipeline.versions import chat_accounts
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from app.agents.tools.post_limits import TURN_ALSO_KEY, TURN_DESTINATION_KEY, set_turn_destination
from tests.unit.agents.test_destination_account import BS, TH, TH2, X, _staged, _state

MESSAGE = "write a post about my launch for each of my channels"
QUOTE = "for each of my channels"


@pytest.fixture(autouse=True)
def loaded_context(monkeypatch):
    monkeypatch.setattr(da, "_load_context", lambda state, account_id: {
        "platform": {TH: "threads", BS: "bluesky", TH2: "threads"}.get(account_id), "username": "loaded"})


def _plan(all_networks: bool = True, quote: str = QUOTE) -> SimpleNamespace:
    return SimpleNamespace(destination_all_networks=all_networks, destination_all_networks_quote=quote)


def _turn(chat: list[str], connected: list[str], message: str = MESSAGE) -> dict:
    state = _staged(_state(chat, connected, destination=None))
    state["_turn_message"] = message
    set_turn_destination(state, None, "")  # the planner named no network
    return state


def test_each_of_my_channels_puts_the_post_on_every_connected_network():
    state = _turn([X], [X, TH, BS])
    assert da.set_all_networks(state, _plan()) == ["x", "threads", "bluesky"]
    pick = da.resolve_destination_account(state)
    assert pick["status"] == da.MAIN and state[TURN_DESTINATION_KEY] == "x"
    assert [(a[0], a[1]) for a in da.version_accounts(state, chat_accounts(state))] == [
        (X, "x"), (TH, "threads"), (BS, "bluesky")]
    note = da.destination_notes(state, 1)[0]
    assert "X @walk_x, Threads @walk_threads and Bluesky @walk.bsky.social" in note


def test_the_main_accounts_network_leads_whatever_the_connected_order():
    state = _turn([TH], [X, TH])
    assert da.set_all_networks(state, _plan()) == ["threads", "x"]
    assert da.resolve_destination_account(state)["id"] == TH


def test_a_network_with_several_accounts_takes_the_usual_one_and_names_the_others(monkeypatch):
    """"for all my socials" left X out because it had two accounts. One of them takes
    the post — the default or the latest scheduled one's, else the first — and the reply names the other."""
    monkeypatch.setattr(da, "usual_account", lambda user, ids: TH2)
    state = _turn([X], [X, TH, TH2])
    da.set_all_networks(state, _plan())
    da.resolve_destination_account(state)
    assert [a[0] for a in da.version_accounts(state, chat_accounts(state))] == [X, TH2]
    assert "you also have" in da.destination_notes(state, 1)[1]
    monkeypatch.setattr(da, "usual_account", lambda user, ids: None)
    state = _turn([X], [X, TH, TH2])
    da.set_all_networks(state, _plan())
    da.resolve_destination_account(state)
    assert [a[0] for a in da.version_accounts(state, chat_accounts(state))] == [X, TH]


def test_one_connected_network_changes_nothing():
    state = _turn([X], [X])
    assert da.set_all_networks(state, _plan()) == []
    assert da.resolve_destination_account(state) is None


def test_writing_only_and_paused_networks_are_not_channels(monkeypatch, meta_preview):
    state = _turn([X], [X])
    state[CONNECTED_ACCOUNTS_KEY].append({"id": "ig-1", "platform": "instagram", "username": "ig"})
    assert da.set_all_networks(state, _plan()) == []
    real = da.provider_of
    monkeypatch.setattr(da, "provider_of", lambda n: SimpleNamespace(paused=True) if n == "threads" else real(n))
    state = _turn([X], [X, TH, BS])
    assert da.set_all_networks(state, _plan()) == ["x", "bluesky"]


def test_needs_the_flag_its_quote_this_turn_and_a_read_list():
    assert da.set_all_networks(_turn([X], [X, TH]), _plan(all_networks=False)) == []
    assert da.set_all_networks(_turn([X], [X, TH]), _plan(quote="for all my networks")) == []
    state = _turn([X], [X, TH])
    state.pop(CONNECTED_ACCOUNTS_KEY)
    state.pop("_user_id")  # unread and unreadable: never a guess
    assert da.set_all_networks(state, _plan()) == [] and state[TURN_ALSO_KEY] == []


def test_the_planner_field_reads_a_string_true():
    plan = PlanActionFields(destination_all_networks="true", destination_all_networks_quote=QUOTE)
    assert plan.destination_all_networks is True
    assert PlanActionFields().destination_all_networks is False
