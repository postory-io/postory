"""A chat duplicate that names a network and no account id ("Duplicate post 1 for Threads": chat v2's
``networks`` reach the op as ``network``) puts the copy on the user's account there, as a named id does
(``MoreOps.op_duplicate``: ``retargeted``, its text fitted by finalize's ``copy_versions``) — before it went on
the source's account. Several there in scope or none connected: it asks which, nothing copied. No network
named: the source's own accounts, as before."""

from __future__ import annotations

import uuid

import pytest

from app.agents.graph.pipeline.schedule_ops import BOARD_POST_PARAM
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration

X, T1, T2 = (str(uuid.uuid4()) for _ in range(3))


def _run(db, user, accounts: list[dict], message: str, **op):
    from app.agents.graph.pipeline.schedule_ops import _Run
    from app.agents.graph.pipeline.schedule_schemas import ScheduleOp
    from tests.factories.adk_sessions import make_session_post

    card = make_session_post(post="a post about basil", social_connection_id=X)
    state = {"posts": [card], "archived_posts": [], "_user_id": str(user.id), "_turn_message": message,
             CONNECTED_ACCOUNTS_KEY: accounts}
    run = _Run(db, user, state)
    run.run(ScheduleOp(action="duplicate", list="board", position=1, **op))
    return state, card, run.results


def _accounts(*threads: str) -> list[dict]:
    return [{"id": X, "platform": "x", "username": "me"},
            *({"id": t, "platform": "threads", "username": f"t{i}"} for i, t in enumerate(threads))]


def test_a_named_network_puts_the_copy_on_the_users_account_there(db, user, fake_redis):
    state, card, [result] = _run(db, user, _accounts(T1), "Duplicate post 1 for Threads",
                                 network="threads", network_quote="for Threads")
    assert (result["ok"], result["code"], result["connection_ids"]) == (True, "duplicated", [T1])
    assert result["params"]["retargeted"] is True
    [copy] = result["params"][BOARD_POST_PARAM]
    assert copy["social_connection_id"] == T1 and copy["id"] != card["id"]


def test_without_the_users_words_or_with_no_network_the_copy_keeps_the_sources_account(db, user, fake_redis):
    for message, op in (("duplicate post 1", {}),
                        ("duplicate post 1", {"network": "threads", "network_quote": "for Threads"})):
        _state, _card, [result] = _run(db, user, _accounts(T1), message, **op)
        assert (result["ok"], result["code"], result.get("connection_ids") or []) == (True, "duplicated", [])
        assert result["params"][BOARD_POST_PARAM][0]["social_connection_id"] == X


@pytest.mark.parametrize("threads, handles", [((T1, T2), ["t0", "t1"]), ((), [])])
def test_several_there_or_none_connected_asks_and_copies_nothing(db, user, fake_redis, threads, handles):
    state, card, [result] = _run(db, user, _accounts(*threads), "Duplicate post 1 for Threads",
                                 network="threads", network_quote="for Threads")
    assert (result["ok"], result["code"], result["session_post_id"]) == (False, "needs_account", card["id"])
    assert result["params"]["network"] == "threads" and result["params"]["handles"] == handles
    assert BOARD_POST_PARAM not in (result.get("params") or {}) and [p["id"] for p in state["posts"]] == [card["id"]]
