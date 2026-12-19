"""Chat v2 splits ONE account's over-limit version as the card's Fit does.

"Fix the X length issue on post 2 by splitting its X version into a thread" on a LinkedIn + X post came as a thread
action and ``no_threads`` refused it: ``ScheduleAction`` had no way to ask ``fix_issues`` for a split. Now its
``split`` reaches ``ScheduleOp.split_quote``; the refusals point there.
"""

from __future__ import annotations

import json

import pytest

from app.agents.graph.agent_v2.actions import Batch, ScheduleAction
from app.agents.graph.agent_v2.calendar_adapters import schedule_ops
from app.agents.graph.agent_v2.refs import Targets
from app.agents.graph.agent_v2.validate import check_batch
from app.agents.shared.turn_quotes import AGENT_READ
from app.services.sessions.part_split import split_to_fit
from app.services.sessions.post_fit import split_request
from tests.unit.agents.test_fix_issues import _fixture, _issue, _run
from tests.unit.agents.test_fix_issues import _state as _card_state
from tests.unit.agents.test_thread_after_set_accounts import (
    LI, TH, X, _fitting, _for_x, _state, _thread, _x_and_linkedin)

pytestmark = pytest.mark.unit

MESSAGE = ("Fix the X length issue on post 1 by splitting its X version into a thread to fit 280 characters per part. "
           "Keep the LinkedIn and Threads versions and every word unchanged.")


def _fix(**fields) -> dict:
    return {"kind": "schedule", "op": "fix_issues", "targets": ["1"], "networks": ["x"],
            "accounts_quote": "its X version", **fields}


def _errors(state, *actions) -> list[tuple]:
    return [(e["code"], e.get("field")) for e in
            check_batch(state, Batch.model_validate({"actions": list(actions)}).actions, [])]


def _ops(**fields) -> list[dict]:
    return schedule_ops(ScheduleAction.model_validate(_fix(**fields)), Targets(board=["p1"]))


def test_the_adapter_passes_the_split_to_fix_issues_alone():
    [op] = _ops(split=True)
    assert (op["action"], op["split_quote"], op["network"], op["post_id"]) == ("fix_issues", AGENT_READ, "x", "p1")
    [named] = _ops(split=True, networks=[], accounts=[X])
    assert named["connection_ids"] == [X] and named["split_quote"] == AGENT_READ
    assert "split_quote" not in _ops()[0]
    assert "split_quote" not in _ops(op="use_shared_text", split=True)[0]


@pytest.mark.parametrize("split", [True, False])
def test_with_a_split_the_version_is_split_and_without_it_shortened(monkeypatch, split):
    calls = _fixture(monkeypatch, [_issue(X, "text_too_long", "parts[0].text")])
    _run(_card_state(posts=[{"id": "p1"}], _user_id="u1", _turn_message=MESSAGE),
         _ops(split=split)[0])
    assert (calls["write"][0][0] == [X] and calls["shorten"] == []) if split else calls["shorten"] == [[X]]


def test_the_split_of_one_account_of_several_is_its_own_version():
    state = _state(per_connection_settings={X: {"target": True}, TH: {"target": True}})
    request = split_request(None, None, state, state["posts"][0], X, "x", 280)
    parts = request.connection_parts_overrides[X]
    texts = [p["content"] if isinstance(p, dict) else p.content for p in parts]
    assert request.parts is None and list(request.connection_parts_overrides) == [X]
    assert texts == split_to_fit([state["posts"][0]["post"]], 280, "x") and all(len(t) <= 280 for t in texts)
    assert " ".join(texts).split() == state["posts"][0]["post"].split()


@pytest.mark.parametrize("state, thread", [(_state(), _thread(_fitting())), (_x_and_linkedin(), _for_x())])
def test_a_thread_still_refused_points_the_split_of_one_version_there(state, thread):
    [error] = check_batch(state, Batch.model_validate({"actions": [thread]}).actions, [])
    assert error["code"] in ("no_threads", "not_for_all")
    assert "fix_issues" in error["hint"] and "split true" in error["hint"] and "set_accounts" in error["hint"]


# --- what a split or a named account's shortening measures ------------------------------------- #
def _over_280(db):
    """A post on LinkedIn (main), X of unread plan and Threads, its 374 characters over X's 280 alone."""
    from tests.factories import make_user, make_x_connection
    from tests.factories.connections import make_linkedin_connection, make_threads_connection

    user = make_user(db)
    li, x, th = (make_linkedin_connection(db, user), make_x_connection(db, user), make_threads_connection(db, user))
    x.verified_type = x.subscription_type = None
    db.commit()
    li, x, th = (str(c.id) for c in (li, x, th))
    text = "Our words. " * 34
    state = _state(post=text.strip(), social_connection_id=li,
                   per_connection_settings={x: {"target": True}, th: {"target": True}})
    state["social_connection_id"] = li
    return user, state, li, x, th


def _too_long(read: dict) -> list[str]:
    return [i["account_id"] for i in read["issues"] if i["code"] == "text_too_long"]


@pytest.mark.db
@pytest.mark.parametrize("split", [True, False])
def test_an_unnamed_fix_reads_the_cards_limit_for_a_split_only(db, split):
    """An X account of unread plan takes 25,000 to publish and 280 to write for: the card shows "Split to fit 280".
    Unnamed and not split it stays: X may take it, shortened unasked it loses the user's text."""
    from app.agents.graph.pipeline.schedule_fix_ops import _read

    user, state, _li, x, th = _over_280(db)
    read = _read(str(user.id), state, state["posts"][0], None, split)
    assert _too_long(read) == ([x] if split else []) and (not split or read["accounts"][x]["limit"] == 280)
    assert read["over"] == ([] if split else [{"account_id": x, "length": 373, "limit": 280, "parts": 1}])
    assert _read(str(user.id), state, state["posts"][0], [th], split)["issues"] == []


@pytest.mark.db
def test_a_named_account_is_shortened_to_the_limit_the_card_shows(db):
    """"fix the X length issue" answered "nothing to fix" while the card counted 280."""
    from app.agents.graph.pipeline.schedule_fix_ops import _read

    user, state, li, x, th = _over_280(db)
    post = state["posts"][0]
    read = _read(str(user.id), state, post, [x])
    assert _too_long(read) == [x] and read["accounts"][x]["limit"] == 280
    assert _read(str(user.id), state, post, [li, th])["issues"] == []
    post["per_connection_settings"][x]["content_override"] = "Our words. " * 25  # 275: X's own version fits
    assert _read(str(user.id), state, post, [x])["issues"] == []


@pytest.mark.db
def test_a_part_a_network_never_sends_is_not_shortened(db):
    """The networks that take threads alone are measured over the card's limit, for a shortening too: one that takes
    part 1 alone (LinkedIn) never sends a later part, and what it does send has its one limit in the publish issues."""
    from app.agents.graph.pipeline.schedule_fix_ops import _read

    user, state, li, _x, _th = _over_280(db)
    post = state["posts"][0]
    post.update(post="Part one.", parts=["Part one.", "w" * 3_100])
    assert _too_long(_read(str(user.id), state, post, [li])) == []
    post.update(post="w" * 3_100, parts=None)
    assert _too_long(_read(str(user.id), state, post, [li])) == [li]


@pytest.mark.db
def test_a_mastodon_text_is_measured_by_its_servers_limit(db):
    """500 is only a server's default: a text its own server takes is never shortened to it."""
    from app.agents.graph.pipeline.schedule_fix_ops import _read
    from tests.factories import make_user, make_x_connection

    user = make_user(db)
    conn = make_x_connection(db, user)
    conn.platform, conn.platform_auth_meta = "mastodon", json.dumps({"max_characters": 5_000})
    db.commit()
    state = _state(post="w" * 1_200, social_connection_id=str(conn.id), per_connection_settings={})
    state["social_connection_id"] = str(conn.id)
    post = state["posts"][0]
    assert _too_long(_read(str(user.id), state, post, [str(conn.id)])) == []
    post["post"] = "w" * 5_100
    read = _read(str(user.id), state, post, [str(conn.id)])
    assert str(conn.id) in _too_long(read) and read["accounts"][str(conn.id)]["limit"] == 5_000


@pytest.mark.db
@pytest.mark.parametrize("named", ["network", "account", ""])
def test_a_named_x_is_shortened_and_an_unnamed_fix_has_nothing(db, monkeypatch, named):
    """The op end to end on the real card read (the writer alone faked)."""
    from app.agents.graph.pipeline import schedule_fix_ops as fix
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY

    user, state, li, x, th = _over_280(db)
    rows = {li: "linkedin", x: "x", th: "threads"}
    state.update(_user_id=str(user.id), _turn_message="Fix the X length issue on post 1",
                 _connected_accounts=[{"id": i, "platform": p, "username": p} for i, p in rows.items()])
    state[SCHEDULE_ACCOUNTS_KEY] = rows
    calls: list = []

    async def shorten(ctx, op, post_id, ids, accounts):
        calls.append((ids, accounts[ids[0]]["limit"]))
        return [fix._result(op, "text_shortened", True, session_post_id=post_id, connection_ids=ids)]

    monkeypatch.setattr(fix, "_shorten", shorten)
    fields = {"networks": ["x"] if named == "network" else [], "accounts": [x] if named == "account" else [],
              "accounts_quote": "the X length issue" if named else ""}
    [op] = schedule_ops(ScheduleAction.model_validate(_fix(**fields)), Targets(board=[str(state["posts"][0]["id"])]))
    results = _run(state, op)
    assert calls == ([([x], 280)] if named else [])
    assert [r["code"] for r in results] == ["text_shortened" if named else "over_unasked"]
    assert fix.writer_ran(results) is bool(named)
    line = fix.fix_line(state, {**results[0], "board_n": 1}, False)
    assert named or line == (
        "Post 1, X @x: 373 characters, over 280 — it can go out there only if that account's plan is paid, which I "
        'can\'t see. I left it as it is: say "shorten it for X" or "split it into a thread for X".')


@pytest.mark.db
def test_a_text_over_the_limit_is_told_beside_the_other_issues_and_named_others_get_no_all_clear(db, monkeypatch):
    from app.agents.graph.pipeline import schedule_fix_ops as fix

    user, state, _li, x, th = _over_280(db)
    rows = {_li: "linkedin", x: "x", th: "threads"}
    state.update(_user_id=str(user.id), _turn_message="fix them",
                 _connected_accounts=[{"id": i, "platform": p, "username": p} for i, p in rows.items()])
    read = fix._read

    def with_media(user_id, st, entry, named, split=False):
        out = read(user_id, st, entry, named, split)
        return {**out, "issues": [*out["issues"], _issue(th, "media_required", "media", "media", "Add media.")]}

    op = {"action": "fix_issues", "list": "board", "position": 1}
    monkeypatch.setattr(fix, "_read", with_media)
    assert [r["code"] for r in _run(state, op)] == ["over_unasked", "fix_needs_you"]
    monkeypatch.setattr(fix, "_read", read)
    state["_turn_message"] = "fix the Threads issue"
    [r] = _run(state, {**op, "connection_ids": [th], "accounts_quote": "the Threads issue"})
    assert r["code"] == "fix_nothing"
    assert fix.fix_line(state, {**r, "board_n": 1}, False) == "Post 1, Threads @threads: nothing to fix there."


@pytest.mark.db
def test_a_blank_own_caption_is_never_the_shared_text(db):
    """Instagram's own "" caption: the shared text it would be measured (and split or shortened) by is not its."""
    from app.agents.graph.pipeline.schedule_fix_ops import _read
    from app.services.sessions.post_fit import account_texts
    from tests.factories import make_user, make_x_connection

    user = make_user(db)
    conn = make_x_connection(db, user)
    conn.platform = "instagram"
    db.commit()
    cid = str(conn.id)
    state = _state(post="w" * 2_500, social_connection_id=cid, per_connection_settings={cid: {"content_override": ""}})
    state["social_connection_id"] = cid
    post = state["posts"][0]
    assert account_texts(post, cid) == ([""], True)
    assert _too_long(_read(str(user.id), state, post, [cid])) == []


@pytest.mark.parametrize("fixed", [True, False])
def test_an_ask_the_fix_answered_is_not_asked_and_the_rest_are(monkeypatch, fixed):
    """The split moved X's link out of its main post, yet the reply asked to move it."""
    from app.agents.graph.pipeline import schedule_fix_ops as fix
    from tests.unit.agents.test_fix_issues import ACCOUNTS
    from tests.unit.agents.test_fix_issues import TH as THREADS
    from tests.unit.agents.test_fix_issues import X as X_ID

    link = _issue(X_ID, "x_link_in_main", "parts[0].text", message="Move links out of the main X post")
    media = _issue(THREADS, "media_required", "media", "media", "Add media.")
    _fixture(monkeypatch, [])
    reads = [[_issue(X_ID, "text_too_long", "parts[0].text"), link, media], [media] if fixed else [link, media]]
    monkeypatch.setattr(fix, "_read", lambda *a, **k: {"issues": reads.pop(0), "accounts": ACCOUNTS, "over": []})
    results = _run(_card_state(posts=[{"id": "p1"}], _user_id="u1", _turn_message="fix them"),
                   {"action": "fix_issues", "list": "board", "position": 1})
    asked = [i["account_id"] for i in results[-1]["params"]["items"]]
    assert results[-1]["code"] == "fix_needs_you" and asked == ([THREADS] if fixed else [X_ID, THREADS])


# --- a Mastodon account's limit is its server's -------------------------------------------------------------------------- #
MASTO = "77777777-7777-7777-7777-777777777777"


def _masto(**post) -> dict:
    state = _state(post="w" * 5_100, social_connection_id=MASTO, per_connection_settings={}, **post)
    state.update(social_connection_id=MASTO, social_connection_platform="mastodon")
    state["_connected_accounts"].append({"id": MASTO, "platform": "mastodon", "username": "m", "text_limit": 5_000})
    return state


def test_the_writer_shortens_a_mastodon_post_to_its_servers_limit():
    from types import SimpleNamespace

    from app.agents.graph.pipeline.network_edit import network_scope
    from app.agents.tools.post_limits import resolve_char_limit
    from app.agents.tools.thread_limits import thread_part_cap

    state = _masto()
    post = state["posts"][0]
    assert resolve_char_limit(state, None, "mastodon", post)[0] == 5_000
    assert resolve_char_limit(state, None, "mastodon")[0] == 500  # a post not written yet: the usual length
    state["_connected_accounts"][-1].pop("text_limit")
    assert resolve_char_limit(state, None, "mastodon", post)[0] == 500
    state = _masto(parts=["One.", "Two."], is_thread=True)
    assert thread_part_cap(state, "p1")[0] == 5_000
    state = _masto()
    post = state["posts"][0]
    post["per_connection_settings"] = {LI: {"target": True}}  # several accounts: the main one's own version
    op = SimpleNamespace(op="polish", network="mastodon", account_ids=[MASTO])
    assert network_scope(state, post, op).limit == 5_000
    other = {"id": "p9", "post": "x", "social_connection_id": LI, "accounts_set": True, "per_connection_settings": {}}
    assert resolve_char_limit(state, None, "linkedin", other)[0] == 3_000


@pytest.mark.db
def test_the_turns_accounts_hold_a_mastodon_servers_limit_alone(db):
    from app.agents.shared.connected_accounts import _own_limit
    from tests.factories import make_user, make_x_connection
    from tests.factories.connections import make_threads_connection

    user = make_user(db)
    conn, th = make_x_connection(db, user), make_threads_connection(db, user)
    conn.verified_type = conn.subscription_type = None
    assert _own_limit(conn) == {"text_limit": 280} and _own_limit(th) == {}
    conn.platform, conn.platform_auth_meta = "mastodon", json.dumps({"max_characters": 5_000})
    assert _own_limit(conn) == {"text_limit": 5_000}


@pytest.mark.db
async def test_the_cards_fit_measures_a_mastodon_text_by_its_server(db):
    """``fit_session_post`` split a 1,200-character post its server takes whole into 500s."""
    from types import SimpleNamespace

    from app.services.sessions.post_fit import fit_session_post
    from tests.factories import make_user, make_x_connection

    user = make_user(db)
    conn = make_x_connection(db, user)
    conn.platform, conn.platform_auth_meta = "mastodon", json.dumps({"max_characters": 5_000})
    db.commit()
    session = SimpleNamespace(state=_state(post="w " * 600, social_connection_id=str(conn.id),
                                           per_connection_settings={}))
    assert await fit_session_post(db, user, "s1", session, "p1", str(conn.id)) is session


@pytest.mark.db
async def test_get_post_setup_tells_a_text_over_the_limit_never_it_can_go_out(db):
    """"Fix them" was answered from this read alone: "none — it can go out" (live 12-01)."""
    from types import SimpleNamespace

    from app.agents.graph.agent_v2 import tools

    user, state, li, x, th = _over_280(db)
    rows = {li: "linkedin", x: "x", th: "threads"}
    state.update(_user_id=str(user.id), _connected_accounts=[{"id": i, "platform": p, "username": p}
                                                             for i, p in rows.items()])
    out = await tools.get_post_setup(SimpleNamespace(state=state), 1)
    assert out["issues"] == [{"account": "X @x", "code": "over_write_limit", "kind": "text", "length": 373,
                              "limit": 280, "note": tools.OVER_NOTE}]
    state["posts"][0]["post"] = "Short."
    assert (await tools.get_post_setup(SimpleNamespace(state=state), 1))["issues"] == "none — it can go out"
