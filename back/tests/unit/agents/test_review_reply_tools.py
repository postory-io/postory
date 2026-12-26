"""Review: ``get_replies_to_answer`` on a named post.

* the post's selector is checked, and its owning channel found free in
  the store (``received_live.owning_connections``), before any read: only that
  channel is read and refreshed, never every selected one (1 credit each);
* a live read that covered only part of the post's comments
  (``partial``) is never told as "none waiting": the store is read by the
  refresh rule, and the reply says what was read.

No model call, no database: the MCP body, the store's ownership answer and the
live read are replaced.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app.agents.tools import account_data, reply_tools
from app.services.x_data import received_live

USER = "22222222-2222-2222-2222-222222222222"
BSKY = {"id": "b1", "platform": "bluesky", "handle": "me.bsky.social", "label": "Bluesky @me.bsky.social",
        "max_chars": 300}
X = {"id": "x1", "platform": "x", "handle": "me", "label": "X @me", "max_chars": 280}
THREADS = {"id": "t1", "platform": "threads", "handle": "me_t", "label": "Threads @me_t", "max_chars": 500}
LINK = "https://bsky.app/profile/me.bsky.social/post/root1"
URI = "at://did:plc:me/app.bsky.feed.post/root1"
REFRESHED = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=10)


class _Caller:
    user_id = USER


@pytest.fixture
def plumbing(monkeypatch):
    calls: dict = {"op": [], "live": [], "owners": []}
    owners: list = []
    live: dict = {"status": "checked", "post_id": URI, "new": 0, "found": 0, "calls": 1}
    reply: dict = {"items": [], "total": 0, "freshness": {
        "stale": False, "last_refreshed_at": REFRESHED.isoformat()}}

    async def run_op(name, caller, **kwargs):
        calls["op"].append(kwargs)
        return reply

    def owning(user_id, ids, post):
        calls["owners"].append((tuple(ids), post))
        return list(owners)

    def read_post(user_id, connection_id, post):
        calls["live"].append(connection_id)
        return dict(live)

    monkeypatch.setattr(account_data, "run_op", run_op)
    monkeypatch.setattr(account_data, "_channel_facts", lambda *_a: {"zone": ZoneInfo("UTC"), "reconnect": False})
    monkeypatch.setattr(account_data, "studio_caller", lambda *_a, **_k: _Caller())
    monkeypatch.setattr(received_live, "owning_connections", owning)
    monkeypatch.setattr(received_live, "read_post", read_post)
    monkeypatch.setattr("app.services.sessions.accounts.chat_account_ids", lambda _s: [])
    return SimpleNamespace(calls=calls, owners=owners, live=live, reply=reply, monkeypatch=monkeypatch)


def _ask(p, channels, post, channel=""):
    p.monkeypatch.setattr(reply_tools, "_channels", lambda *_a: list(channels))
    return asyncio.run(reply_tools.get_replies_to_answer(SimpleNamespace(state={}), channel=channel, post=post))


# --------------------------------------------------------------------------- #
# one channel for a named post
# --------------------------------------------------------------------------- #
def test_a_named_post_reads_only_its_owning_channel(plumbing):
    plumbing.owners.append("b1")

    out = _ask(plumbing, [X, THREADS, BSKY], LINK)

    assert plumbing.calls["owners"] == [(("x1", "t1", "b1"), LINK)]
    assert [op["connection_id"] for op in plumbing.calls["op"]] == ["b1"], "X and Threads are never refreshed"
    assert plumbing.calls["live"] == ["b1"]
    assert [c["channel"] for c in out["channels"]] == [BSKY["label"]]


def test_an_x_post_the_store_holds_reads_x_alone(plumbing):
    plumbing.owners.append("x1")

    _ask(plumbing, [X, THREADS, BSKY], "https://x.com/me/status/1900000000000000001")

    assert [(op["connection_id"], op["refresh"]) for op in plumbing.calls["op"]] == [("x1", True)]
    assert plumbing.calls["live"] == [], "X is never read live"


def test_a_post_no_store_holds_yet_is_read_on_the_one_channel_of_its_network(plumbing):
    # A new Bluesky post under the user's DID that no refresh saved: its network is named.
    _ask(plumbing, [X, BSKY], "at://did:plc:me/app.bsky.feed.post/new1")

    assert [op["connection_id"] for op in plumbing.calls["op"]] == ["b1"]


def test_an_unknown_post_on_several_candidate_channels_asks_which_and_reads_nothing(plumbing):
    out = _ask(plumbing, [X, THREADS], "1900000000000000009")

    assert out["success"] is False and out["error"] == "post_not_found"
    assert out["channels"] == [{"id": c["id"], "channel": c["label"]} for c in (X, THREADS)]
    assert plumbing.calls["op"] == [] and plumbing.calls["live"] == [], "no paid refresh, no live read"
    # Named, it is read on that channel by the refresh rule.
    _ask(plumbing, [THREADS], "1900000000000000009", channel="t1")
    assert [op["connection_id"] for op in plumbing.calls["op"]] == ["t1"]


def test_a_post_of_a_network_no_selected_channel_is_on_is_refused(plumbing):
    out = _ask(plumbing, [BSKY], "https://x.com/me/status/1900000000000000001")

    assert out["error"] == "no_channel" and plumbing.calls["op"] == []


def test_a_malformed_post_is_refused_before_any_lookup(plumbing):
    out = _ask(plumbing, [X, BSKY], "the one about pricing")

    assert out["success"] is False and out["error"] == "invalid_argument"
    assert plumbing.calls["owners"] == [] and plumbing.calls["op"] == []


def test_without_a_post_every_selected_channel_is_read_as_before(plumbing):
    out = _ask(plumbing, [X, BSKY], "")

    assert plumbing.calls["owners"] == []
    assert sorted(op["connection_id"] for op in plumbing.calls["op"]) == ["b1", "x1"]
    assert [c["id"] for c in out["channels"]] == ["x1", "b1"]


def test_channels_are_read_three_at_once_in_their_order_and_a_refusal_drops_none(plumbing):
    """Six stale channels waited for one refresh after another, 25 s each."""
    channels = [{**THREADS, "id": f"c{n}", "label": f"Threads @{n}"} for n in range(6)]
    running, most = 0, 0

    async def read(state, caller, chan, *, post, limit):
        nonlocal running, most
        running += 1
        most = max(most, running)
        await asyncio.sleep(0.03 if chan["id"] == "c0" else 0.01)  # the first ends after the second
        running -= 1
        if chan["id"] == "c1":
            return {"channel": chan["label"], "error": "credit_limit", "message": "No credits."}
        return {"channel": chan["label"], "id": chan["id"], "comments": []}

    plumbing.monkeypatch.setattr(reply_tools, "_read_channel", read)

    out = _ask(plumbing, channels, "", channel="all")

    assert most == 3
    assert [c["channel"] for c in out["channels"]] == [c["label"] for c in channels]
    assert [c.get("error") for c in out["channels"]] == [None, "credit_limit", None, None, None, None]


def test_channels_read_at_once_each_log_their_source_and_their_charge(plumbing):
    async def run_op(name, caller, *, connection_id, **kwargs):
        await asyncio.sleep(0.01)
        return {"items": [{"id": f"r-{connection_id}", "text": "How much?", "author": {"username": "ann"}}], "total": 1,
                "freshness": {"stale": False, "last_refreshed_at": REFRESHED.isoformat(),
                              "refreshed": {"run_id": f"run-{connection_id}", "credits_charged": 1}}}

    plumbing.monkeypatch.setattr(account_data, "run_op", run_op)
    plumbing.monkeypatch.setattr(reply_tools, "_channels", lambda *_a: [X, THREADS, BSKY])
    state: dict = {}

    out = asyncio.run(reply_tools.get_replies_to_answer(SimpleNamespace(state=state), channel="all"))

    assert ["1 credit" in c["freshness"]["tell_user"] for c in out["channels"]] == [True, True, True]
    logged = [s["account_id"] for entry in state[account_data.SOURCES_LOG_KEY] for s in entry["sources"]]
    assert sorted(logged) == ["b1", "t1", "x1"]
    assert sorted(state[account_data.CHARGED_LOG_KEY]) == ["run-b1", "run-t1", "run-x1"]


# --------------------------------------------------------------------------- #
# a partial live read is no proof
# --------------------------------------------------------------------------- #
def _read(chan, post=LINK):
    return asyncio.run(reply_tools._read_channel({}, _Caller(), chan, post=post, limit=10))


def test_a_partial_live_read_keeps_the_refresh_rule_and_is_never_told_as_none_waiting(plumbing):
    plumbing.live.update(status="partial", stop="page_budget", calls=5, new=2, found=2)

    out = _read(BSKY)

    op = plumbing.calls["op"][0]
    assert op["post_id"] == URI and op["refresh"] is True, "the store is read by the refresh rule"
    assert out["post_checked_live"]["complete"] is False and out["post_checked_live"]["requests"] == 5
    say = out["freshness"]["tell_user"]
    assert "checked this post live" not in say
    assert "only part" in say and "no proof" in say and "5 requests" in say
    assert REFRESHED.strftime("%Y-%m-%d %H:%M") in say, "the data's time is still said"


def test_a_whole_live_read_is_complete_and_skips_the_refresh(plumbing):
    out = _read(BSKY)

    assert plumbing.calls["op"][0]["refresh"] is False
    assert out["post_checked_live"]["complete"] is True
    assert "checked this post live" in out["freshness"]["tell_user"]


def test_a_partial_read_of_a_post_no_refresh_saved_is_no_error(plumbing, monkeypatch):
    plumbing.live.update(status="partial", stop="transport", calls=1)

    async def refused(*_a, **_k):
        raise account_data.AccountDataError("post_not_found", "no such post")

    monkeypatch.setattr(account_data, "run_op", refused)

    out = _read(BSKY)

    assert "error" not in out and out["comments"] == []
    assert "no proof" in out["freshness"]["tell_user"]
