"""A thread asked with an account change in one batch is measured on the accounts that change leaves.

"turn post 1 into a 5-part thread for my X account" on a LinkedIn + X post came as ``schedule set_accounts``
then ``thread``; the check read the board's LinkedIn (no per-part cap), a 295-character part passed, apply refused it on
X's 280 and the account change stood alone. The check now reads the batch's typed actions: the earlier ``set_accounts``
of that post, resolved by the op's own code (``accounts_plan``).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agents.graph.agent_v2 import executor
from app.agents.graph.agent_v2.actions import Batch
from app.agents.graph.agent_v2.adapters import ActionResult
from app.agents.graph.agent_v2.apply_tool import BATCH_KEY, apply_actions
from app.agents.graph.agent_v2.validate import check_batch
from app.agents.graph.pipeline.accounts_plan import accounts_plan, post_after
from app.agents.graph.pipeline.schedule_ops import run_plan
from app.agents.graph.pipeline.schedule_schemas import ScheduleOp, SchedulePlan
from app.agents.tools.post_limits import card_account_ids
from tests.factories import make_user, make_x_connection
from tests.factories.connections import make_linkedin_connection, make_threads_connection
from tests.support.fakes.graph import FakeCtx

pytestmark = pytest.mark.unit

X, LI, TH = ("11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222",
             "33333333-3333-3333-3333-333333333333")
MESSAGE = "turn post 1 into a 3-part thread for my X account"
#: 3 pieces of one post; the second is over X's 280 and under Threads' 500.
SHORT, LONG = "Ship small.", ("Every long release hides the bug that the next one ships, and the team that waits "
                              "for the big day learns about it from customers who already left. ") * 2
PIECES = [SHORT, LONG.strip(), "Ship often."]
POST = "\n\n".join(PIECES)


def _state(**post) -> dict:
    card = {"id": "p1", "post": POST, "parts": None, "social_connection_id": LI, "accounts_set": True,
            "updated_at": "u0", "per_connection_settings": {X: {"target": True}}, **post}
    return {"social_connection_id": LI, "social_connection_platform": "linkedin", "_social_connection_data": {},
            "posts": [card], "archived_posts": [], "_turn_message": MESSAGE, "_account_set_v": 1,
            "_connected_accounts": [
                {"id": LI, "platform": "linkedin", "username": "me_li"},
                {"id": X, "platform": "x", "username": "me_x", "text_limit": 280},
                {"id": TH, "platform": "threads", "username": "me_th"}]}


def _accounts(ids, mode="only", target="1", **extra) -> dict:
    return {"kind": "schedule", "op": "set_accounts", "targets": [target], "accounts": ids, "accounts_mode": mode,
            "accounts_quote": "for my X account", **extra}


def _thread(pieces, target="1") -> dict:
    return {"kind": "thread", "target": target, "ops": [
        {"op": "edit", "part": 1, "text": pieces[0]}, *({"op": "add", "text": p} for p in pieces[1:])]}


def _check(state, *actions) -> list[dict]:
    return check_batch(state, Batch.model_validate({"actions": list(actions)}).actions, [])


def _codes(errors) -> list[str]:
    return [e["code"] for e in errors]


def _fitting(text=LONG.strip()) -> list[str]:
    middle = text.split(". ", 1)
    return [SHORT, middle[0] + ".", middle[1], "Ship often."]


def test_the_long_part_is_over_xs_limit_and_the_pieces_fit():
    assert 280 < len(PIECES[1]) < 500 and all(len(p) <= 280 for p in _fitting())


@pytest.mark.parametrize("change", [
    _accounts([X]), _accounts([LI], "remove"),
    {**_accounts([], "only"), "networks": ["x"]},
])
def test_after_set_accounts_the_parts_are_measured_on_the_new_accounts(change):
    state = _state()
    assert _check(state, change, _thread(_fitting())) == []
    [error] = _check(state, change, _thread(PIECES))
    assert (error["code"], error["action"]) == ("over_part_cap", 2)
    assert error["over"][0]["cap"] == 280 and error["over"][0]["network"] == "X"
    assert "place the same words" in error["hint"]  # a split re-parts; only then the user is asked
    assert state["posts"][0]["social_connection_id"] == LI  # the check changes nothing


def test_each_network_is_its_own_limit():
    state = _state()
    assert _check(state, _accounts([TH]), _thread(PIECES)) == []  # 500 a part


@pytest.mark.parametrize("ref", ["1", "id:p1", "cal:44444444-4444-4444-4444-444444444444"])
def test_the_post_is_matched_by_any_of_its_names(ref):
    state = _state(saved_draft_id="44444444-4444-4444-4444-444444444444")
    assert _codes(_check(state, _accounts([X], target=ref), _thread(PIECES))) == ["over_part_cap"]


@pytest.mark.parametrize("batch", [
    [_thread(_fitting())],
    [_thread(_fitting()), _accounts([X])],  # after it: the thread runs on LinkedIn
    [_accounts([TH], "add"), _thread(_fitting())],  # LinkedIn stays the post's main account
])
def test_a_network_without_threads_is_refused_with_the_way_out(batch):
    [error] = _check(_state(), *batch)
    assert (error["code"], error["network"]) == ("no_threads", "LinkedIn")
    assert "set_accounts of this post to it first" in error["hint"]


def test_an_account_change_of_another_post_or_one_that_asks_moves_nothing():
    state = _state()
    state["posts"].append({**state["posts"][0], "id": "p2"})
    assert _codes(_check(state, _accounts([X], target="2"), _thread(_fitting()))) == ["no_threads"]
    # Two Threads accounts and no pick: the op would ask which one, so the post stays on LinkedIn.
    state["_connected_accounts"].append({"id": "th2", "platform": "threads", "username": "other"})
    assert _codes(_check(state, {**_accounts([], "only"), "networks": ["threads"]}, _thread(_fitting()))) == [
        "no_threads"]


def test_an_x_post_still_threads_with_no_account_change():
    state = _state(social_connection_id=X, per_connection_settings={LI: {"target": True}})
    assert _check(state, _thread(_fitting())) == []


def _x_and_linkedin(**extra) -> dict:
    return _state(social_connection_id=X, per_connection_settings={LI: {"target": True}}, **extra)


def _for_x(pieces=None, **extra) -> dict:
    return {**_thread(pieces or _fitting()), "networks": ["x"], "network_quote": "for my X account", **extra}


def test_a_thread_for_x_alone_is_refused_while_linkedin_would_get_part_1():
    """An X post with LinkedIn added became a thread and LinkedIn kept part 1."""
    state = _x_and_linkedin()
    before = {**state["posts"][0]}
    [error] = _check(state, _for_x())
    assert (error["code"], error["networks"]) == ("not_for_all", ["LinkedIn"]) and "accounts_mode only" in error["hint"]
    assert state["posts"] == [before]
    # With set_accounts first, as the hint says, it runs; an account change that leaves LinkedIn does not.
    assert _check(state, _accounts([X]), _for_x()) == []
    assert _check(state, _accounts([LI], "remove"), _for_x()) == []
    assert _codes(_check(state, _accounts([X], "add"), _for_x())) == ["not_for_all"]


@pytest.mark.parametrize("thread", [
    _thread(_fitting()),  # no network named: LinkedIn gets part 1, said
    _for_x(networks=["x", "linkedin"]),
    _for_x(networks=["nowhere"]),
])
def test_a_thread_the_user_did_not_narrow_keeps_part_1_for_linkedin(thread):
    assert _check(_x_and_linkedin(), thread) == []


def test_accounts_that_all_take_threads_or_a_thread_already_there_are_not_asked():
    state = _state(social_connection_id=X, per_connection_settings={TH: {"target": True}})
    assert _check(state, _for_x()) == []
    state = _x_and_linkedin(parts=["One.", "Two."], post="One.")
    added = {"kind": "thread", "target": "1", "ops": [{"op": "add", "text": "Three is here."}], "networks": ["x"],
             "network_quote": "for my X account"}
    assert _check(state, added) == []


async def test_a_refused_batch_stores_and_applies_nothing():
    state = _state()
    before = {**state["posts"][0]}
    ctx = SimpleNamespace(state=state, session=SimpleNamespace(events=[]), invocation_id="i1", function_call_id="c1")
    out = await apply_actions(ctx, actions=[_accounts([X]), _thread(PIECES)], message="On it.",
                              reply_language="English")
    assert out["status"] == "error" and _codes(out["errors"]) == ["over_part_cap"]
    assert BATCH_KEY not in state and state["posts"] == [before]


@pytest.mark.parametrize("done", [True, False])
async def test_a_thread_waits_on_its_posts_account_change(monkeypatch, done):
    """The change refused when it runs (the post is publishing): the thread measured on X is never applied to LinkedIn."""
    ran: list[str] = []

    async def schedule(ctx, action, made):
        ran.append("schedule")
        yield ActionResult(ok=done, noop=not done, text="accounts", refused=[] if done else ["id:p1"])

    async def thread(ctx, action, made):
        ran.append("thread")
        yield ActionResult(ok=True, noop=False, text="thread")

    monkeypatch.setitem(executor.ADAPTERS, "schedule", schedule)
    monkeypatch.setitem(executor.ADAPTERS, "thread", thread)
    actions = Batch.model_validate({"actions": [_accounts([X], target="id:p1"), _thread(PIECES, "id:p1"),
                                                _thread(PIECES, "id:p2")]}).actions
    state = _state()
    state.update({BATCH_KEY: {"turn": "i1", "actions": [a.model_dump() for a in actions], "message": ""},
                  "_reply_language": "English"})
    _ = [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
    assert ran == (["schedule", "thread", "thread"] if done else ["schedule", "thread"])  # p2's thread runs either way
    ledger = state[executor.LEDGER_KEY]["done"]
    assert ledger["2"]["code"] == ("" if done else "dependency_failed") and ledger["3"]["ok"] is True


# --- the check and the op are one read ------------------------------------------------------------------------------- #
@pytest.mark.db
@pytest.mark.parametrize("mode,names", [("only", "x"), ("add", "t"), ("remove", "l"), ("only", "tx"), ("remove", "xl")])
def test_the_check_reads_the_accounts_the_op_leaves(db, mode, names):
    user = make_user(db)
    conns = {"x": make_x_connection(db, user, platform_username="me_x"),
             "t": make_threads_connection(db, user, platform_username="me_th"),
             "l": make_linkedin_connection(db, user, platform_username="me_li")}
    db.commit()
    li, x = str(conns["l"].id), str(conns["x"].id)
    state = _state(social_connection_id=li, per_connection_settings={x: {"target": True}})
    state.update(social_connection_id=li, _user_id=str(user.id), _connected_accounts=[
        {"id": str(c.id), "platform": c.platform, "username": c.platform_username} for c in conns.values()])
    op = {"action": "set_accounts", "accounts_mode": mode, "list": "board", "post_id": "p1",
          "connection_ids": [str(conns[n].id) for n in names], "accounts_quote": "for my X account"}
    post = dict(state["posts"][0])
    expected = post_after(state, [ScheduleOp.model_validate(op)], post)
    plan = accounts_plan(state, ScheduleOp.model_validate(op), post)
    run_plan(str(user.id), state, SchedulePlan.model_validate({"operations": [op]}))
    board = state["posts"][0]
    for key in ("social_connection_id", "per_connection_settings", "accounts_set", "accounts_cleared"):
        assert expected.get(key) == board.get(key), key
    assert sorted(card_account_ids(state, board)) == sorted(plan.target)
