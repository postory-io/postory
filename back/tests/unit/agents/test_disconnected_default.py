"""A disconnected account leaves the chat's default: ``connected_accounts.drop_disconnected`` at a
turn's entry (the disconnect itself: ``tests/integration/api/test_connectors_disconnect.py``), and what the agent
reads and does with a board post whose ``target`` mark is an account that is gone."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from freezegun import freeze_time

from app.agents.graph.pipeline.schedule_ops import run_plan
from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
from app.agents.graph.schedule_finalize import result_line
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY, refresh_connected_accounts
from app.models.scheduled_post import ScheduledPost
from app.services.sessions.accounts import CONTEXTS_KEY, IDS_KEY
from tests.factories import make_connection, make_credit_purchase, make_user, make_x_connection
from tests.support.fakes.graph import FakeCtx, text_event
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.factories.credits import grant_channels

pytestmark = pytest.mark.db

DEAD = "99999999-9999-4999-8999-999999999999"
OTHER_DEAD = "00000000-0000-4000-8000-000000000001"


def _chat(user, main, *extra) -> dict:
    ids = [str(i) for i in (main, *extra)]
    return {
        "_user_id": str(user.id), "_session_id": None, "_timezone": "UTC", "_account_set_v": 1,
        "posts": [], "archived_posts": [], "selected_post_id": None,
        "social_connection_id": ids[0], "social_connection_platform": "x", "social_connection_username": "me",
        "social_connection_avatar_url": "http://x/a.png", "_social_connection_data": {"bio": "main's"},
        IDS_KEY: ids, CONTEXTS_KEY: {i: {"platform": "x", "username": f"u{i[:4]}"} for i in ids[1:]},
    }


# --- the heal at a turn's entry -----------------------------------------------------------------
async def test_a_turn_drops_a_second_account_that_is_gone_and_keeps_the_rest(db):
    from app.agents.graph.routing import domain_entry

    user = make_user(db)
    main, other = make_x_connection(db, user), make_x_connection(db, user)
    db.commit()
    state = _chat(user, main.id, DEAD, other.id)
    state["posts"] = [{"id": "p1", "social_connection_id": str(main.id),
                       "per_connection_settings": {DEAD: {"target": True}}}]
    posts = [dict(p) for p in state["posts"]]

    await domain_entry(FakeCtx(state, [text_event("user", "hi")]), "hi")

    assert state[IDS_KEY] == [str(main.id), str(other.id)]
    assert list(state[CONTEXTS_KEY]) == [str(other.id)]
    assert (state["social_connection_id"], state["social_connection_username"]) == (str(main.id), "me")
    assert state["_social_connection_data"] == {"bio": "main's"}
    assert state["posts"] == posts  # a post's target mark stays


MAIN_KEYS = ("social_connection_id", "social_connection_platform", "social_connection_username",
             "social_connection_avatar_url", "_social_connection_data")


@pytest.mark.parametrize("key", ["posts", "archived_posts"])
@pytest.mark.parametrize("pinned", [True, False])
@pytest.mark.parametrize("held", [DEAD, None])  # None: a disconnect from before nulled the main alone
def test_a_main_account_that_is_gone_gives_way_to_the_next_and_no_post_moves_onto_it(db, key, pinned, held):
    from app.agents.tools.post_limits import card_account_ids
    from app.services.sessions.account_set import legacy_chat_accounts

    user = make_user(db)
    b = make_x_connection(db, user, platform_username="bee", platform_user_id="b")
    c = make_x_connection(db, user, platform_user_id="c")
    db.commit()
    bid, cid = str(b.id), str(c.id)
    state = _chat(user, DEAD, b.id, OTHER_DEAD, c.id)
    if not held:
        state.update(dict.fromkeys(MAIN_KEYS))
    if not pinned:
        del state["_account_set_v"]
    state[key] = [{"id": "bare"}, {"id": "dead", "per_connection_settings": {OTHER_DEAD: {"target": True}}},
                  {"id": "marked", "per_connection_settings": {OTHER_DEAD: {"target": True}, cid: {"target": True}}},
                  {"id": "own", "social_connection_id": cid}, "junk"]
    own = dict(state[key][3])

    refresh_connected_accounts(state)

    assert (state["social_connection_id"], state["social_connection_username"]) == (bid, "bee")
    assert state["social_connection_platform"] == "x"
    assert "bio" in state["_social_connection_data"] and state["_social_connection_data"]["bio"] != "main's"
    assert state[IDS_KEY] == [bid, cid] and list(state[CONTEXTS_KEY]) == [cid] and state["_account_set_v"] == 1
    bare, dead, marked, kept, junk = state[key]
    assert card_account_ids(state, bare) == card_account_ids(state, dead) == []
    assert bare["accounts_cleared"] is dead["accounts_cleared"] is True
    assert marked["social_connection_id"] == cid and bid not in card_account_ids(state, marked)
    assert (kept, junk) == (own, "junk")
    assert [legacy_chat_accounts(state, p) for p in (bare, dead, marked, kept)] == [[]] * 4
    after = {k: state[k] for k in (*MAIN_KEYS, IDS_KEY, CONTEXTS_KEY, key)}
    refresh_connected_accounts(state)
    assert all(state[k] is v for k, v in after.items())  # nothing more to write


def test_with_nothing_live_left_the_main_is_cleared_and_an_ai_apps_chat_is_never_given_another(db):
    user = make_user(db)
    other = make_x_connection(db, user)
    db.commit()
    for state, ids in ((_chat(user, DEAD, OTHER_DEAD), []),
                       ({**_chat(user, DEAD, other.id), "studio_origin": "mcp"}, [str(other.id)])):
        state["posts"] = [{"id": "bare"}]
        refresh_connected_accounts(state)
        assert [state[k] for k in MAIN_KEYS] == [None] * 5
        assert state[IDS_KEY] == ids == list(state[CONTEXTS_KEY]) and state["posts"] == [{"id": "bare"}]


def test_a_promotion_that_cannot_be_read_changes_nothing(db, monkeypatch):
    user = make_user(db)
    other = make_x_connection(db, user)
    db.commit()
    state = _chat(user, DEAD, other.id)
    state["posts"] = [{"id": "bare"}]
    before = dict(state)
    monkeypatch.setattr("app.services.sessions.account_set._write_chat", lambda *a: 1 / 0)

    refresh_connected_accounts(state)

    state.pop(CONNECTED_ACCOUNTS_KEY)
    assert state == before


# --- the send that starts the turn: it must not clear the live others before the heal ------------------------------
@pytest.mark.parametrize("pinned", [True, False])
@pytest.mark.parametrize("sent", ["nothing", "stale", "shown"])
def test_a_send_goes_on_with_the_live_accounts_when_the_main_is_gone(db, sent, pinned):
    from types import SimpleNamespace

    from app.agents.tools.post_limits import card_account_ids
    from app.schemas.session import SendMessageRequest
    from app.services.sessions.accounts import chat_account_ids
    from app.services.sessions.chat import _turn_accounts

    user = make_user(db)
    b, c = (make_x_connection(db, user, platform_user_id=i) for i in "bc")
    db.commit()
    live = [str(b.id), str(c.id)]
    state = _chat(user, DEAD, *live)
    if not pinned:
        del state["_account_set_v"]
    state["posts"] = [{"id": "bare"}, {"id": "own", "social_connection_id": live[1]}]
    body = {"nothing": {}, "stale": {"social_connection_ids": [DEAD, *live]}, "shown": {"social_connection_ids": live}}
    data = SendMessageRequest(message="hi", **body[sent])

    state.update(_turn_accounts(db, user, SimpleNamespace(state=dict(state)), data, data.model_fields_set))
    refresh_connected_accounts(state)

    assert chat_account_ids(state) == live and list(state[CONTEXTS_KEY]) == live[1:]
    assert [card_account_ids(state, p) for p in state["posts"]] == [[], [live[1]]]


def test_a_send_that_clears_the_accounts_or_names_only_a_gone_one_still_clears_them(db):
    from types import SimpleNamespace

    from app.schemas.session import SendMessageRequest
    from app.services.sessions.chat import _turn_accounts

    user = make_user(db)
    b = make_x_connection(db, user)
    db.commit()
    for body in ({"social_connection_ids": []}, {"social_connection_id": None}, {"social_connection_id": DEAD}):
        data = SendMessageRequest(message="hi", **body)
        for main in (DEAD, str(b.id)):
            state = _chat(user, main, *([b.id] if main == DEAD else []))
            if body.get("social_connection_id") == main:
                continue
            delta = _turn_accounts(db, user, SimpleNamespace(state=state), data, data.model_fields_set)
            assert (delta["social_connection_id"], delta[IDS_KEY]) == (None, [])
    # An AI app's chat: a main that is gone clears it, as before.
    data = SendMessageRequest(message="hi")
    state = {**_chat(user, DEAD, b.id), "studio_origin": "mcp"}
    delta = _turn_accounts(db, user, SimpleNamespace(state=state), data, set())
    assert (delta["social_connection_id"], delta[IDS_KEY]) == (None, [])


def test_another_users_account_is_no_account_of_the_chat(db):
    user = make_user(db)
    main, theirs = make_x_connection(db, user), make_x_connection(db, make_user(db))
    db.commit()
    state = _chat(user, main.id, theirs.id)

    refresh_connected_accounts(state)

    assert state[IDS_KEY] == [str(main.id)] and state[CONTEXTS_KEY] == {}


def test_an_account_on_a_network_hidden_from_the_list_is_kept(db, monkeypatch):
    user = make_user(db)
    main, hidden = make_x_connection(db, user), make_connection(db, user, platform="tiktok")
    db.commit()
    monkeypatch.setattr("app.services.studio_plan.studio_platforms", lambda _user: {"x"})
    state = _chat(user, main.id, hidden.id)

    refresh_connected_accounts(state)

    assert [a["id"] for a in state[CONNECTED_ACCOUNTS_KEY]] == [str(main.id)]
    assert state[IDS_KEY] == [str(main.id), str(hidden.id)] and list(state[CONTEXTS_KEY]) == [str(hidden.id)]


def test_a_failed_read_changes_nothing(db, monkeypatch):
    def down(*_args):
        raise RuntimeError("database is down")

    user = make_user(db)
    main = make_x_connection(db, user)
    db.commit()
    state = _chat(user, main.id, DEAD)
    before = dict(state)
    monkeypatch.setattr("app.services.studio_plan_group.disconnected_ids", down)

    refresh_connected_accounts(state)

    state.pop(CONNECTED_ACCOUNTS_KEY)
    assert state == before


def test_a_chat_on_no_account_reads_nothing_and_live_accounts_write_nothing(db, monkeypatch):
    from app.services import studio_plan_group

    user = make_user(db)
    main = make_x_connection(db, user)
    db.commit()
    reads = []
    real = studio_plan_group.disconnected_ids
    monkeypatch.setattr(studio_plan_group, "disconnected_ids", lambda *a: reads.append(1) or real(*a))

    refresh_connected_accounts({"_user_id": str(user.id), "social_connection_id": None, IDS_KEY: []})
    assert reads == []
    state = _chat(user, main.id)
    ids = state[IDS_KEY]
    refresh_connected_accounts(state)
    assert reads == [1] and state[IDS_KEY] is ids


# --- a post whose own main account is gone (a turn wrote its older state back) ----------------------
@pytest.mark.parametrize("key", ["posts", "archived_posts"])
def test_a_turn_puts_a_post_off_its_gone_main_account_and_never_on_the_chats(db, key):
    from app.agents.tools.post_limits import card_account_ids

    user = make_user(db)
    main, a, b = (make_x_connection(db, user, platform_user_id=str(i)) for i in range(3))
    db.commit()
    first, second = sorted([str(a.id), str(b.id)])
    state = _chat(user, main.id)
    live = {"id": "live", "social_connection_id": str(main.id), "per_connection_settings": {DEAD: {"target": True}}}
    state[key] = [
        {"id": "several", "social_connection_id": DEAD,
         "per_connection_settings": {second: {"target": True}, first: {"target": True}}},
        {"id": "only", "social_connection_id": DEAD},
        live, {"id": "none"}, "junk",
    ]
    # Read before the heal: the gone account, never the chat's main one.
    assert [card_account_ids(state, p)[0] for p in state[key][:2]] == [DEAD, DEAD]

    refresh_connected_accounts(state)

    assert set(card_account_ids(state, state[key][0])) == {first, second}
    assert state[key][0]["social_connection_id"] == first
    assert card_account_ids(state, state[key][1]) == [] and state[key][1]["accounts_cleared"] is True
    assert state[key][2:] == [live, {"id": "none"}, "junk"]
    assert state["social_connection_id"] == str(main.id) and state[IDS_KEY] == [str(main.id)]
    kept = state[key]
    refresh_connected_accounts(state)
    assert state[key] is kept  # nothing more to write


def test_a_failed_read_leaves_the_posts_too(db, monkeypatch):
    user = make_user(db)
    main = make_x_connection(db, user)
    db.commit()
    state = _chat(user, main.id)
    state["posts"] = [{"id": "p1", "social_connection_id": DEAD}]
    monkeypatch.setattr("app.services.studio_plan_group.disconnected_ids", lambda *a: 1 / 0)

    refresh_connected_accounts(state)

    assert state["posts"] == [{"id": "p1", "social_connection_id": DEAD}]


# --- a board post whose target mark is an account that is gone ------------------------------------
@pytest.fixture()
def board(db, fake_redis, monkeypatch):  # noqa: F811
    from app.mcp import pace_ops
    from app.services.publish import pacing

    monkeypatch.setattr("app.tasks.publisher.publish_post_task.delay", lambda **kw: None)
    monkeypatch.setattr(pace_ops, "require_pace", lambda _db, _target, at, **_kw: pacing.PaceVerdict(1, at))
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    live = make_x_connection(db, user, platform_user_id="1", platform_username="alive")
    db.commit()
    state = _chat(user, live.id)
    state["posts"] = [{
        "id": "p1", "post": "A post about tea", "parts": ["A post about tea"], "social_connection_id": str(live.id),
        "accounts_set": True, "per_connection_settings": {DEAD: {"target": True}},
        "updated_at": "2026-11-15T08:00:00+00:00",
    }]
    refresh_connected_accounts(state)
    return user, live, state


def _run(user, state, message, **op):
    state["_turn_message"] = message
    results, _saved = run_plan(str(user.id), state, SchedulePlan.model_validate({"operations": [
        {"list": "board", "position": 1, **op}]}))
    return results


LEFT_OUT = "One of post 1's channels is no longer connected, so it doesn't go out there"


def test_the_turn_prompt_lists_the_post_with_its_gone_account(board):
    from app.agents.graph.agent_v2.prompt import board_block, chat_accounts_line

    _user, live, state = board

    assert "[1] chars 16 · X @alive, an account: A post about tea" in board_block(state)
    assert chat_accounts_line(state).startswith(
        f'"Write for" — new posts go here: X @alive (id {live.id}), main.')
    assert DEAD not in chat_accounts_line(state)


def _numbered(state, results):
    from app.agents.graph.pipeline.schedule_targets import number_results

    number_results(state, results)
    return [result_line(state, r, False) for r in results]


@pytest.mark.parametrize("gone_main", [False, True])
@pytest.mark.parametrize("how", ["time", "slot"])
@freeze_time("2030-08-07 12:00:00")  # "3 hours from now" on no day 3
def test_a_schedule_goes_out_on_the_live_account_and_names_the_one_left_out(db, board, how, gone_main):
    user, live, state = board
    if gone_main:  # the account the disconnect could not take off the post (a running turn wrote it back)
        state["posts"][0].update(social_connection_id=DEAD, per_connection_settings={str(live.id): {"target": True}})
    at = (datetime.now(timezone.utc) + timedelta(minutes=180)).replace(second=0, microsecond=0)
    op = ({"action": "schedule", "at_local": at.strftime("%Y-%m-%dT%H:%M"), "at_quote": "3 hours from now"}
          if how == "time" else {"action": "schedule_next_slot"})

    results = _run(user, state, "schedule it for 3 hours from now", **op)

    assert {r["code"]: r["connection_ids"] for r in results} == {
        "scheduled" if how == "time" else "queued": [str(live.id)], "account_not_found": [DEAD]}
    assert [str(r.social_connection_id) for r in db.query(ScheduledPost)] == [str(live.id)]
    assert any(line.startswith(LEFT_OUT) for line in _numbered(state, results)), _numbered(state, results)


def test_a_publish_is_offered_on_the_live_account_and_names_the_one_left_out(board):
    user, live, state = board

    results = _run(user, state, "publish it now", action="publish_now")

    assert {r["code"]: r["connection_ids"] for r in results} == {
        "publish_offered": [str(live.id)], "account_not_found": [DEAD]}
    assert results[0]["params"]["_offer"]["target_ids"] == [str(live.id)]
    assert any(line.startswith(LEFT_OUT) for line in _numbered(state, results)), _numbered(state, results)


def test_a_post_that_is_gone_is_still_said_to_be_gone(db, board):
    from app.services.studio_actions import account_refusal

    user, live, _state = board

    assert account_refusal(db, user, "schedule", {"code": "not_found"}, str(live.id)).code == "not_found"
    assert account_refusal(db, user, "schedule", {"code": "draft_changed"}, DEAD).code == "draft_changed"


def test_a_cleared_posts_media_shadow_is_on_no_account(db):
    from app.services.sessions.post_shadow_create import new_shadow_post

    user = make_user(db)
    main = make_x_connection(db, user)
    db.commit()
    state = _chat(user, main.id)
    cleared = {"id": "p1", "post": "t", "social_connection_id": None, "accounts_cleared": True}

    assert new_shadow_post(db, user.id, state, cleared).social_connection_id is None
    assert new_shadow_post(db, user.id, state, {"id": "p2", "post": "t"}).social_connection_id == main.id
    assert new_shadow_post(db, user.id, state, {"id": "p3", "social_connection_id": DEAD}).social_connection_id is None


# --- the Publish now click on an offer whose account was disconnected since -----------------------
@pytest.mark.parametrize("which", ["main", "second"])
def test_a_click_after_a_disconnect_says_nothing_went_out_never_that_the_post_is_gone(
        db, fake_redis, monkeypatch, which):  # noqa: F811
    from app.agents.graph.pipeline.schedule_targets import number_results
    from app.mcp import pace_ops
    from app.models.publish_task import PublishTask
    from app.services import studio_publish
    from app.services.publish import pacing
    from tests.factories import make_post

    monkeypatch.setattr(pace_ops, "require_pace", lambda _db, _target, at, **_kw: pacing.PaceVerdict(1, at))
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    grant_channels(db, user)
    a, b = (make_x_connection(db, user, platform_user_id=str(i)) for i in (1, 2))
    post = make_post(db, user, content="Tea", social_connection_id=a.id)
    db.commit()
    _results, made = studio_publish.offer(db, user, post, [a.id, b.id], session_post_id="p1")
    assert len(made["targets"]) == 2
    gone = str((a if which == "main" else b).id)
    db.delete(a if which == "main" else b)
    db.commit()

    [refused] = studio_publish.confirm(db, user, made, made["offer_id"])

    assert (refused.code, refused.connection_ids) == ("account_not_found", [gone])
    assert db.query(PublishTask).count() == 0
    state = {"posts": [{"id": "p1"}]}
    rows = [refused.as_dict()]
    number_results(state, rows)
    assert result_line(state, rows[0], False) == (
        "Nothing was published: one of post 1's channels is no longer connected. Ask me again to publish it.")


def test_a_click_on_a_post_that_is_gone_still_says_so(db):
    from app.services import studio_publish

    user = make_user(db)
    db.commit()
    made = {"offer_id": "o", "post_id": DEAD, "targets": [], "expires_at": "2999-01-01T00:00:00+00:00"}

    assert [r.code for r in studio_publish.confirm(db, user, made, "o")] == ["not_found"]
