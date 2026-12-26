"""Posts on different accounts redone at once each stay on their own.

"Recreate" of a board holding one post for X, one for Threads and one for LinkedIn wrote all three for the chat's
default account, and moved the saved LinkedIn draft to it. No test calls a model.
"""

from __future__ import annotations

import pytest

from app.agents.generation_turn import GenerationInput, turn_delta
from app.agents.graph.pipeline import destination_account, dispatch
from app.agents.graph.pipeline.destination_account import (
    OWN_PICKS_KEY, apply_destination_account, own_pick, own_state,
)
from app.agents.graph.pipeline.planner import _board_recreate_plan, _named_redo_plan
from app.agents.graph.pipeline.regeneration import settle_regeneration
from app.agents.graph.pipeline.schemas import PostPlan, WriterOutput
from app.agents.graph.pipeline.versions import add_network_versions, expected_versions
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from app.agents.shared.constants import RECREATE_INTENT, TURN_INTENT_KEY, TURN_RECORD_KEY
from app.agents.tools.post_limits import TURN_DESTINATION_ACCOUNT_KEY, TURN_DESTINATION_KEY
from app.services.sessions.accounts import CONTEXTS_KEY
from tests.support.fakes.graph import FakeCtx

# The node module's autouse fixtures (offline batch guard, pinned writer model).
from tests.test_graph_dispatch_node import (  # noqa: F401
    _offline_batch_guard,
    _pinned_model_config,
    _run,
    _state,
    _summary,
)

X, TH, LI, PIN = "x-1", "threads-1", "linkedin-1", "pinterest-1"
CONTEXTS = {
    X: {"platform": "x", "username": "me_x", "text_limit": 280, "voice_profile": "BANANA voice"},
    TH: {"platform": "threads", "username": "me_th", "voice_profile": "KIWI voice",
         "writer_instructions": "End every post with KIWI."},
    LI: {"platform": "linkedin", "username": "Me", "voice_profile": "MANGO voice"},
    PIN: {"platform": "pinterest", "username": "me_pin"},
}


@pytest.fixture(autouse=True)
def _contexts(monkeypatch):
    """An account outside the chat, read from the database."""
    monkeypatch.setattr(destination_account, "_load_context", lambda _state, aid: dict(CONTEXTS.get(aid, {})))


def _card(pid: str, account: str | None, *others: str, **extra) -> dict:
    return {"id": pid, "post": f"text of {pid}", "social_connection_id": account, "accounts_set": True,
            "per_connection_settings": {cid: {"target": True} for cid in others}, **extra}


def _chat(main: str, *others: str, posts: list[dict], **extra) -> dict:
    return _state(**{
        "social_connection_id": main, "social_connection_platform": CONTEXTS[main]["platform"],
        "social_connection_username": CONTEXTS[main]["username"], "_social_connection_data": dict(CONTEXTS[main]),
        "social_connection_ids": [main, *others], CONTEXTS_KEY: {cid: dict(CONTEXTS[cid]) for cid in others},
        CONNECTED_ACCOUNTS_KEY: [{"id": cid, "platform": c["platform"], "username": c["username"]}
                                 for cid, c in CONTEXTS.items()],
        "_user_id": "u1", "posts": posts, TURN_INTENT_KEY: RECREATE_INTENT, "_turn_message": "Recreate", **extra})


def _three(**saved) -> list[dict]:
    return [_card("p1", X), _card("p2", TH), _card("p3", LI, **saved)]


async def _made(state: dict, items: list, write=None) -> list[dict]:
    """Each writer's new post as ``run_one_post`` leaves it: on its account, its versions made."""
    async def never(*_a, **_k):
        raise AssertionError("no version is owed")

    async def no_style(*_a):
        return ""

    for n, item in enumerate(items):
        state[f"_pending_post:n{n}"] = {"id": f"n{n}", "post": f"new {n}", "planned_ordinal": n,
                                        "content_platform": item.content_platform}
        apply_destination_account(state, f"n{n}")
        await add_network_versions(FakeCtx(state=state), "sonnet", item, {"success": True, "post_id": f"n{n}"},
                                   write=write or never, style=no_style)
    return [state[f"_pending_post:n{n}"] for n in range(len(items))]


@pytest.mark.parametrize("others", [(), (TH, LI)], ids=["one-account chat", "chat of all three"])
@pytest.mark.parametrize("named", [False, True], ids=["the button", "posts named"])
async def test_each_card_stays_on_its_own_account(others, named):
    state = _chat(X, *others, posts=_three(saved_draft_id="d3"))
    items = (_named_redo_plan(state, PostPlan(brief="redo"), ["p1", "p2", "p3"], [], {}) if named
             else _board_recreate_plan(state, PostPlan(brief="Recreate", archive_first="all"))).board_recreate

    assert [i.content_platform for i in items] == ["x", "threads", "linkedin"]
    assert [i.char_limit for i in items][:2] == [280, 500] and (items[2].delivery_limit or 0) > 500
    assert state[TURN_DESTINATION_ACCOUNT_KEY] is None  # the writers run in parallel: never one shared pick

    made = await _made(state, items)
    assert [p["social_connection_id"] for p in made] == [X, TH, LI]
    assert not any(e.get("target") for p in made for e in (p.get("per_connection_settings") or {}).values())
    state["_turn_archived_count"] = 0  # as dispatch leaves it before the writers
    # The saved LinkedIn draft is taken over by a post still on LinkedIn: a save keeps its account.
    settle_regeneration(state, ["p1", "p2", "p3"], [{"success": True, "post_id": p["id"]} for p in made], 3, True)
    third = state["_pending_post:n2"]
    assert (third["saved_draft_id"], third["social_connection_id"]) == ("d3", LI)


async def test_a_post_on_two_accounts_beside_one_on_one_each_keep_theirs():
    state = _chat(X, TH, posts=[_card("p1", X), _card("p2", X, TH)])
    items = _board_recreate_plan(state, PostPlan(brief="Recreate", archive_first="all")).board_recreate
    assert [expected_versions(own_state(state, n), item) for n, item in enumerate(items)] == [0, 1]

    written: list[str] = []

    async def write(_brief, _run_id, target):
        written.append(target.profile.platform)
        return WriterOutput(text="A threads take. KIWI")

    one, two = await _made(state, items, write)
    assert written == ["threads"]
    assert one["social_connection_id"] == two["social_connection_id"] == X
    assert not (one.get("per_connection_settings") or {}).get(TH)
    assert two["per_connection_settings"][TH]["target"] is True


async def test_a_card_on_no_account_stays_on_none():
    state = _chat(X, posts=[_card("p1", X), _card("p2", None, accounts_cleared=True, content_platform="linkedin")])
    items = _board_recreate_plan(state, PostPlan(brief="Recreate", archive_first="all")).board_recreate
    assert items[1].content_platform == "linkedin" and items[1].char_limit != 280
    _one, two = await _made(state, items)
    assert two["social_connection_id"] is None and two["accounts_cleared"] is True


@pytest.mark.parametrize("main", [X, PIN])
@pytest.mark.parametrize("named", [False, True])
def test_a_thread_is_judged_by_its_own_network(main, named):
    parts = ["Hook", "Point", "Close"]
    state = _chat(main, posts=[_card("p1", X, parts=parts, is_thread=True), _card("p2", PIN)])
    items = (_named_redo_plan(state, PostPlan(brief="redo"), ["p1", "p2"], [], {}) if named
             else _board_recreate_plan(state, PostPlan(brief="Recreate"))).board_recreate
    assert [(i.is_thread, i.thread_parts) for i in items] == [(True, 3), (False, None)]
    assert not items[0].thread_refusal_note


@pytest.mark.parametrize("posts, extra", [
    ([_card("p1", X), _card("p2", X)], {}),                                       # one account: follows the chat
    ([_card("p1", TH), _card("p2", TH)], {}),                                     # one other account: the one pick
    ([_card("p1", X), _card("p2", TH)],                                           # the caller's own accounts
     {TURN_RECORD_KEY: {"task_id": "t1", "mcp_run": True, "generation_id": "g1"},
      **turn_delta(GenerationInput(fields={"connection_ids": [X]}))}),
])
def test_where_there_is_one_answer_no_post_has_its_own(posts, extra):
    state = _chat(X, posts=posts, **extra)
    _board_recreate_plan(state, PostPlan(brief="Recreate"))
    assert state[OWN_PICKS_KEY] is None and own_state(state, 0) is state


def test_a_network_named_this_turn_takes_every_post():
    state = _chat(X, posts=_three(), _turn_message="redo them all for Threads", **{TURN_INTENT_KEY: None})
    _named_redo_plan(state, PostPlan(brief="redo", destination_platform="threads", destination_quote="for Threads"),
                     ["p1", "p2", "p3"], [], {})
    assert state[TURN_DESTINATION_KEY] == "threads" and state[OWN_PICKS_KEY] is None
    assert state[TURN_DESTINATION_ACCOUNT_KEY]["id"] == TH


def test_a_disconnected_account_falls_back_to_the_chats():
    state = _chat(X, posts=[_card("p1", "gone-1"), _card("p2", TH)])
    _board_recreate_plan(state, PostPlan(brief="Recreate"))
    assert own_pick(state, 0) is None and own_pick(state, 1)["id"] == TH


async def test_each_writer_reads_its_own_accounts_voice_and_instructions(monkeypatch):
    briefs: list[str] = []
    reserved: list[int] = []
    reserve = dispatch.turn_credits.reserve

    async def record(_ctx, _slug, brief, _norm, index, guard=None):
        briefs.append(f"{brief}\n{getattr(brief, 'rules', '')}")
        return {"success": False, "reason": "stop here"}

    async def reserving(*args, versions=0, **kwargs):
        reserved.append(versions)
        return await reserve(*args, versions=versions, **kwargs)

    monkeypatch.setattr(dispatch, "run_one_post", record)
    monkeypatch.setattr(dispatch.turn_credits, "reserve", reserving)
    _summary(await _run(FakeCtx(_chat(X, TH, posts=[_card("p1", X), _card("p2", TH)])), {"brief": "recreate"}))

    first, second = briefs
    assert "BANANA voice" in first and "KIWI" not in first
    assert "KIWI voice" in second and "End every post with KIWI." in second and "BANANA" not in second
    assert reserved == [0]  # each on one account: no version is priced


def test_an_accounts_view_reads_over_the_chats_real_state():
    """ADK's ``State`` has no ``keys``: every writer of a redo on different accounts crashed."""
    from google.adk.sessions.state import State

    from app.agents.tools.post_limits import account_view
    from app.services.chat_attachments.registry import registry

    state = State(value={"posts": [], "social_connection_id": X}, delta={"_turn_message": "Recreate"})
    view = account_view(state, LI, "linkedin", "Me", None)
    assert view and registry(view) == []
    assert dict(account_view(view, TH, "threads", "me_th", None)) == {
        "posts": [], "_turn_message": "Recreate", "social_connection_id": TH, "social_connection_platform": "threads",
        "social_connection_username": "me_th", "_social_connection_data": None}
