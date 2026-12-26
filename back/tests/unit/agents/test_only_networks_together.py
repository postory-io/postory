""""schedule it on X and Bluesky" left the post on the last network named alone.

Chat v2 sends one ``set_accounts`` op per network the user names; in mode "only" each replaced the one before it.
The plan's neighbouring "only" ops on one post run as one (``accounts_plan.only_together``), whichever planner wrote
them; a network it asks about or refuses leaves the post as it was.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.agents.graph.agent_v2.actions import ScheduleAction
from app.agents.graph.agent_v2.calendar_adapters import schedule_ops
from app.agents.graph.agent_v2.refs import Targets
from app.agents.graph.pipeline.accounts_plan import post_after
from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY, run_plan
from app.agents.graph.pipeline.schedule_schemas import ScheduleOp, SchedulePlan
from app.agents.tools.post_limits import card_account_ids
from app.models.scheduled_post import ScheduledPost
from app.services.post_variants import draft_target_ids
from tests.factories import make_credit_purchase, make_post, make_user, make_x_connection
from tests.factories.connections import make_bluesky_connection, make_linkedin_connection, make_threads_connection
from tests.factories.credits import grant_channels

pytestmark = pytest.mark.db

MESSAGE = "schedule it for tomorrow 9am on X, Bluesky and Threads"


@pytest.fixture()
def user(db):
    u = make_user(db)
    make_credit_purchase(db, u)
    db.commit()
    return u


def _ops(networks, quote="on X, Bluesky and Threads", posts=("p1",), **fields) -> list[dict]:
    action = {"kind": "schedule", "op": "set_accounts", "targets": ["1"], "accounts_mode": "only",
              "networks": list(networks), "accounts_quote": quote, **fields}
    return schedule_ops(ScheduleAction.model_validate(action), Targets(board=list(posts)))


def _state(user, conns, *on, post_id="p1", draft=None) -> dict:
    card = {"id": post_id, "post": "hello", "parts": None, "accounts_set": True,
            "social_connection_id": str(on[0].id) if on else None, "updated_at": "2026-12-01T08:00:00+00:00",
            "per_connection_settings": {str(c.id): {"target": True} for c in on[1:]}}
    if not on:
        card["accounts_cleared"] = True
    if draft is not None:
        card.update(saved_draft_id=str(draft.id), saved_revision=card["updated_at"])
    return {"_turn_message": MESSAGE, "_timezone": "UTC", "_user_id": str(user.id), "posts": [card],
            "social_connection_id": str(conns[0].id),
            "_connected_accounts": [{"id": str(c.id), "platform": c.platform, "username": c.platform_username}
                                    for c in conns],
            SCHEDULE_ACCOUNTS_KEY: {str(c.id): c.platform for c in conns}}


def _run(user, state, ops) -> list[dict]:
    return run_plan(str(user.id), state, SchedulePlan.model_validate({"operations": ops}))[0]


def _line(state, result) -> str:
    from app.agents.graph.schedule_finalize import result_line

    return result_line(state, {**result, "board_n": 1}, False)


@pytest.mark.parametrize(("networks", "start"), [
    (["X", "Bluesky"], ["li"]), (["Bluesky", "X"], ["li"]), (["X", "Bluesky", "Threads"], ["li"]),
    (["Bluesky", "X"], ["x"]), (["X", "Bluesky"], [])])
def test_only_several_networks_leaves_the_post_on_all_of_them(db, user, networks, start):
    conns = {"x": make_x_connection(db, user, platform_username="me_x"), "bluesky": make_bluesky_connection(db, user),
             "threads": make_threads_connection(db, user), "li": make_linkedin_connection(db, user)}
    draft = make_post(db, user, content="hello", status="draft",
                      social_connection_id=conns[start[0]].id if start else None)
    db.commit()
    state = _state(user, list(conns.values()), *[conns[k] for k in start], draft=draft)
    want = {str(conns[n.casefold()].id) for n in networks}

    [r] = _run(user, state, _ops(networks))

    assert (r["ok"], r["code"]) == (True, "accounts_set") and set(r["connection_ids"]) == want
    assert set(card_account_ids(state, state["posts"][0])) == want
    db.expire_all()
    assert set(draft_target_ids(draft)) == want
    text = _line(state, r)  # one answer, about the post as it is left
    assert "already goes to" not in text and text.count("now goes to") == 1
    assert ("Took" in text) == (start == ["li"])


def test_then_it_is_scheduled_on_exactly_the_networks_named(db, user):
    # A second account slot, or Bluesky is paused by the Free plan's one.
    grant_channels(db, user)
    x, bsky = make_x_connection(db, user), make_bluesky_connection(db, user)
    db.commit()
    state = _state(user, [x, bsky], x)
    at = (datetime.now(timezone.utc) + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    when = {"action": "schedule", "list": "board", "post_id": "p1", "named_by": "number",
            "at_local": at.strftime("%Y-%m-%dT%H:%M"), "at_quote": "tomorrow 9am", "hour_quote": "9am"}

    results = _run(user, state, [*_ops(["X", "Bluesky"]), when])

    assert all(r["ok"] for r in results), results
    rows = db.query(ScheduledPost).filter(ScheduledPost.user_id == user.id).all()
    assert {r.social_connection_id for r in rows} == {x.id, bsky.id} and {r.status for r in rows} == {"pending"}


@pytest.mark.parametrize("networks", [["X", "Bluesky"], ["Bluesky", "X"]])
def test_a_network_it_must_ask_about_changes_nothing(db, user, networks):
    """Two Bluesky accounts, or none: the question, the post as it was, and its later ops held."""
    x, li = make_x_connection(db, user), make_linkedin_connection(db, user)
    two = [make_bluesky_connection(db, user), make_bluesky_connection(db, user)]
    db.commit()
    for conns in ([x, li, *two], [x, li]):
        state = _state(user, conns, li)
        results = _run(user, state, [*_ops(networks),
                                     {"action": "schedule_next_slot", "list": "board", "post_id": "p1"}])
        assert [(r["op"], r["code"]) for r in results] == [("set_accounts", "needs_account"),
                                                           ("schedule_next_slot", "skipped_setup")]
        assert results[0]["params"]["network"] == "bluesky"
        assert card_account_ids(state, state["posts"][0]) == [str(li.id)]
    assert not db.query(ScheduledPost).filter(ScheduledPost.user_id == user.id).count()


def test_a_planners_own_ops_and_each_posts_are_kept_apart(db, user):
    """Two "only" ops by account (the v1 planner's shape) are one; another post's, or "add", is its own."""
    x, bsky, li = make_x_connection(db, user), make_bluesky_connection(db, user), make_linkedin_connection(db, user)
    db.commit()
    state = _state(user, [x, bsky, li], li)
    state["posts"].append({**state["posts"][0], "id": "p2"})
    only = {"action": "set_accounts", "accounts_mode": "only", "list": "board"}
    results = _run(user, state, [{**only, "position": 1, "connection_ids": [str(x.id)]},
                                 {**only, "position": 1, "connection_ids": [str(bsky.id)]},
                                 {**only, "position": 2, "connection_ids": [str(x.id)]},
                                 {**only, "accounts_mode": "add", "position": 2, "connection_ids": [str(bsky.id)]}])
    assert [set(r["connection_ids"]) for r in results] == [
        {str(x.id), str(bsky.id)}, {str(x.id)}, {str(x.id), str(bsky.id)}]


def test_a_thread_after_it_is_measured_on_every_network_named(db, user):
    x, bsky, li = make_x_connection(db, user), make_bluesky_connection(db, user), make_linkedin_connection(db, user)
    db.commit()
    state = _state(user, [x, bsky, li], li)
    post = post_after(state, [ScheduleOp.model_validate(o) for o in _ops(["X", "Bluesky"])], state["posts"][0])
    assert set(card_account_ids({**state, "posts": [post]}, post)) == {str(x.id), str(bsky.id)}
    assert "also" not in ScheduleOp.model_json_schema()["properties"]  # code's alone, never the planner's grammar
