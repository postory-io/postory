"""The post cards: every draft, schedule and publish answer shows
the landing's card, built from the CALLER's own rows.

A write's answer is lean and a schedule names ids only, so the builder
(``widgets/payloads_post_cards``) reads the posts by the answer's validated
ids through ``post_card_facts.load_facts``. Each rule here is a hole that
would open silently:

* only the caller's posts reach a card — another user's post id draws nothing;
* bounded: at most ten posts per card, a constant number of queries;
* links are ours (``links.draft_url``) or a network's own host; a picture or
  an avatar only on a card CSP origin; never a token or an approval link;
* the model's ``content`` is exactly the tool's JSON; the card rides ``_meta``;
* a failed or slow read costs the card, never the call.
"""

from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastmcp import Client, FastMCP
from sqlalchemy import event

from app.mcp import links
from app.mcp.result_middleware import StructuredContentStrip
from app.mcp.widgets import PAYLOAD_KEY, TOOL_WIDGET, WIDGETS, widget_result
from app.mcp.widgets import payloads as P
from app.mcp.widgets import payloads_post_cards as PPC
from app.mcp.widgets import post_card_facts
from tests.factories import (
    make_bluesky_connection,
    make_post,
    make_post_media,
    make_scheduled_post,
    make_threads_connection,
    make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.factories.credits import grant_channels

PBS = "https://pbs.twimg.com/profile_images/1/me_400x400.jpg"
_AT = datetime(2026, 1, 1, tzinfo=timezone.utc)


def test_the_post_tools_share_one_display_only_card():
    spec = WIDGETS["post_cards"]
    assert set(spec.tools) == set(PPC.TOOLS)
    assert all(TOOL_WIDGET[t] is spec for t in spec.tools)
    assert "studio_drafts" not in WIDGETS
    reads = {"get_draft", "list_drafts", "get_publish_status", "list_published", "get_generation"}
    assert set(spec.display_only) == set(spec.tools) - reads


# --------------------------------------------------------------------------- #
# The builder over fixture facts (no database)
# --------------------------------------------------------------------------- #
def _facts(posts: dict, connections: dict, tz: str = "Europe/Kyiv") -> dict:
    return {"tz": tz, "connections": connections, "posts": posts, "delivery_posts": {}}


def _conn(platform: str, handle: str, avatar: str = PBS) -> dict:
    return {"platform": platform, "handle": handle, "name": "Me", "avatar_url": avatar}


def _fact(accounts: list, text: str = "hello", **extra) -> dict:
    row = {"status": "draft", "event_date": "2026-11-20T10:00:00+00:00", "text": text, "parts": 1,
           "first_comment": False, "accounts": accounts,
           "versions": {a: {"text": text, "parts": extra.get("parts", 1), "own": False} for a in accounts},
           "media": [], "deliveries": []}
    row.update(extra)
    return row


def _build(tool, body, args, facts):
    return PPC.post_cards_payload(tool, body, args, uuid.uuid4(), load=lambda *_: facts)


def test_links_and_pictures_land_only_where_they_claim():
    pid, x, bs = (str(uuid.uuid4()) for _ in range(3))
    post = _fact([x, bs], media=[{"url": "https://evil.example/a.jpg", "type": "image"},
                                 {"url": PBS, "type": "image"}],
                 deliveries=[
                     {"id": "d1", "kind": "publish", "connection_id": x, "status": "success",
                      "at": "2026-11-19T09:00:00+00:00", "published_at": "2026-11-19T09:00:00+00:00",
                      "permalink": "https://x.com/me/status/1", "error": None},
                     {"id": "d2", "kind": "schedule", "connection_id": bs, "status": "published",
                      "at": "2026-11-19T09:00:00+00:00", "published_at": None,
                      "permalink": "https://evil.example/post", "error": None}])
    facts = _facts({pid: post}, {x: _conn("x", "me"), bs: _conn("bluesky", "me.bsky.social",
                                                                  "https://evil.example/av.png")})
    body = {"draft": {"id": pid, "url": "https://evil.example/draft", "status": "published"}}
    payload = _build("get_draft", body, {"post_id": pid}, facts)
    [card] = payload["posts"]
    assert card["link"] == links.draft_url(pid)
    assert card["media"] == [{"url": PBS, "type": "image"}]
    assert card["permalinks"] == {"x": "https://x.com/me/status/1"}
    assert card["account"]["avatar_url"] == PBS and card["networks"] == ["x", "bluesky"]
    assert "evil" not in json.dumps(payload)


def test_a_card_carries_the_whole_text_and_every_part_of_a_thread():
    # The card cut a post at a few lines with no way to read the rest.
    pid, x = str(uuid.uuid4()), str(uuid.uuid4())
    long = "A long LinkedIn post. " * 100
    post = _fact([x], long, versions={x: {"text": long, "parts": 3, "rest": ["two", "three"], "own": False}})
    facts = _facts({pid: post}, {x: _conn("x", "me")})
    [card] = _build("get_draft", {"draft": {"id": pid}}, {}, facts)["posts"]
    assert card["text"] == long and card["rest"] == ["two", "three"] and card["parts"] == 3
    assert "text_cut" not in card


def test_a_list_of_long_posts_shares_one_text_room_and_says_a_cut():
    x = str(uuid.uuid4())
    ids = [str(uuid.uuid4()) for _ in range(10)]
    facts = _facts({i: _fact([x], "y" * 25_000) for i in ids}, {x: _conn("x", "me")})
    cards = _build("list_drafts", {"items": [{"id": i} for i in ids]}, {}, facts)["posts"]
    assert sum(len(c["text"]) for c in cards) <= PPC.TEXT_ROOM and all(c["text_cut"] for c in cards)
    # A thread is cut where its share ends, never past it.
    assert PPC._fit_text("aaa", ["bbb", "ccc"], 5) == ("aaa", ["bb"], True)
    assert PPC._fit_text("aaa", ["bbb", "ccc"], 3) == ("aaa", [], True)
    assert PPC._fit_text("aaa", ["bb"], 5) == ("aaa", ["bb"], False)


def test_a_published_list_shows_the_whole_post_but_never_another_text():
    """``list_published`` gives the first words; the card carries the post's own
    text when it starts so, and what went out when the post was edited since."""
    pid, x = str(uuid.uuid4()), str(uuid.uuid4())
    facts = _facts({pid: _fact([x], "It went out and it goes on.")}, {x: _conn("x", "me")})

    def drawn(shown):
        body = {"items": [{"id": "d1", "post_id": pid, "connection_id": x, "text": shown, "status": "published",
                           "published_at": "2026-11-19T09:00:00Z"}]}
        return _build("list_published", body, {}, facts)["posts"][0]["text"]

    assert drawn("It went out and…") == "It went out and it goes on."
    assert drawn("Another text") == "Another text"


def test_a_preflight_shows_what_goes_where_and_never_its_token():
    pid, x, bs = (str(uuid.uuid4()) for _ in range(3))
    facts = _facts({pid: _fact([x, bs])}, {x: _conn("x", "me"), bs: _conn("bluesky", "me.bsky.social")})
    body = {"post_id": pid, "all_ok": False, "total_credits": 1.0, "deliveries": [
        {"connection_id": x, "label": "@me · X", "ok": True, "issues": [], "confirmation_token": "tok",
         "approval_url": "https://postory.io/ai-apps/approve?proposal=1", "idempotency_key": "k"},
        {"connection_id": bs, "label": "@me.bsky.social · Bluesky", "ok": False,
         "issues": [{"field": "parts[0]", "code": "text_too_long", "message": "Part 1 is 320; Bluesky takes 300."}]}]}
    payload = _build("preflight_publish", body, {"post_id": pid}, facts)
    assert P.find_forbidden(payload) == []
    assert "tok" not in json.dumps(payload) and "approve" not in json.dumps(payload)
    assert [c["networks"] for c in payload["posts"]] == [["x"], ["bluesky"]]
    assert payload["posts"][1]["error"] == "Part 1 is 320; Bluesky takes 300."
    assert "ready" not in payload and payload["credits"] == 1.0


def test_a_leaking_builder_gets_no_card(monkeypatch):
    monkeypatch.setitem(P.CALLER_BUILDERS, "get_draft",
                        lambda *a: {"widget": "post_cards", "confirmation_token": "x"})
    assert P.build_payload("get_draft", {"draft": {}}, {}, uuid.uuid4()) is None


def test_a_card_holds_ten_posts_and_counts_the_rest():
    ids = [str(uuid.uuid4()) for _ in range(15)]
    x = str(uuid.uuid4())
    asked = {}

    def load(user_id, post_ids, delivery_ids, connection_ids=()):
        asked["ids"] = list(post_ids)
        return _facts({p: _fact([x]) for p in post_ids}, {x: _conn("x", "me")})

    payload = PPC.post_cards_payload("list_drafts", {"items": [{"id": i} for i in ids] + [{"id": "nope"}]},
                                     {}, uuid.uuid4(), load=load)
    assert asked["ids"] == ids[:10] and len(payload["posts"]) == 10 and payload["more"] == 5


def test_schedule_headers_count_posts_and_deliveries():
    pids = [str(uuid.uuid4()) for _ in range(3)]
    accounts = [str(uuid.uuid4()) for _ in range(3)]
    conns = dict(zip(accounts, (_conn("x", "me"), _conn("threads", "me"), _conn("bluesky", "me.bsky.social"))))
    when = "2026-11-23T10:00:00+00:00"
    posts = {p: _fact(accounts, status="scheduled", deliveries=[
        {"id": f"{p}-{a}", "kind": "schedule", "connection_id": a, "status": "pending", "at": when,
         "published_at": None, "permalink": None, "error": None} for a in accounts]) for p in pids}
    lines = [{"index": 0, "target_id": p, "ok": True, "post_id": p, "scheduled_post_id": str(uuid.uuid4()),
              "connection_id": a} for p in pids for a in accounts]
    lines[-1] = {"index": 8, "target_id": pids[-1], "ok": False, "label": "@me.bsky.social · Bluesky",
                 "error": {"code": "posting_too_often", "message": "10 minutes apart."}}
    payload = _build("bulk_deliveries", {"action": "schedule", "results": lines}, {}, _facts(posts, conns))
    assert payload["mode"] == "scheduled" and payload["counts"] == {"deliveries": 8}
    assert payload["refused"] == [{"message": "10 minutes apart.", "label": "Post 3 · @me.bsky.social · Bluesky"}]
    assert [c["state"] for c in payload["posts"]] == ["scheduled"] * 3
    assert payload["posts"][0]["when"] == when and payload["tz"] == "Europe/Kyiv"
    assert payload["links"] == {"calendar": links.calendar_url()}


def test_a_retry_whose_delivery_was_cancelled_counts_nothing_scheduled():
    """schedule_draft replayed from another grant after the first
    grant's queue was cancelled (row kept) answers ok with status "cancelled"
    and already_scheduled false. Nothing is queued: the card says "Not
    scheduled" (deliveries 0), never "1 post · 1 delivery scheduled"."""
    pid, x, th = (str(uuid.uuid4()) for _ in range(3))
    conns = {x: _conn("x", "me"), th: _conn("threads", "me")}
    facts = _facts({pid: _fact([x, th], deliveries=[
        {"id": "d1", "kind": "schedule", "connection_id": x, "status": "cancelled", "at": "2026-11-23T10:00:00+00:00",
         "published_at": None, "permalink": None, "error": None}])}, conns)
    single = {"scheduled_post_id": str(uuid.uuid4()), "already_scheduled": False, "status": "cancelled",
              "scheduled_at": "2026-11-23T10:00:00+00:00", "post_id": pid, "connection_id": x}
    one = _build("schedule_draft", single, {"post_id": pid, "connection_id": x}, facts)
    assert one["mode"] == "scheduled" and one["counts"] == {"deliveries": 0} and "already" not in one
    assert [c["state"] for c in one["posts"]] == ["draft"]
    queued = _build("schedule_draft", {**single, "status": "pending"}, {"post_id": pid}, facts)
    assert queued["counts"] == {"deliveries": 1}
    # Several accounts in one schedule_draft, and the bulk and create_draft paths.
    lines = [{"ok": True, "post_id": pid, "connection_id": x, "scheduled_post_id": str(uuid.uuid4()),
              "status": "cancelled"},
             {"ok": True, "post_id": pid, "connection_id": th, "scheduled_post_id": str(uuid.uuid4()),
              "status": "pending"}]
    multi = _build("schedule_draft", {"post_id": pid, "deliveries": lines}, {"post_id": pid}, facts)
    assert multi["counts"] == {"deliveries": 1}
    bulk = _build("bulk_deliveries", {"action": "schedule", "results": lines}, {}, facts)
    assert bulk["counts"] == {"deliveries": 1}
    drafted = _build("create_draft", {"draft": {"id": pid}, "deliveries": lines[:1]}, {}, facts)
    assert drafted["mode"] == "scheduled" and drafted["counts"] == {"deliveries": 0}
    # A cancel answer's lines are cancelled by design and still count.
    cancel = _build("bulk_deliveries", {"action": "cancel", "results": lines[:1]}, {}, facts)
    assert cancel["mode"] == "cancelled" and cancel["counts"] == {"deliveries": 1}


def test_a_thread_a_first_comment_and_own_texts_are_tagged():
    pid, x, th = (str(uuid.uuid4()) for _ in range(3))
    post = _fact([x, th], parts=4, first_comment=True)
    post["versions"][th] = {"text": "their own", "parts": 4, "own": True}
    payload = _build("create_draft", {"draft": {"id": pid}}, {}, _facts({pid: post}, {
        x: _conn("x", "me"), th: _conn("threads", "me")}))
    [card] = payload["posts"]
    assert card["parts"] == 4 and card["first_comment"] is True and card["own_text"] == ["threads"]
    assert payload["mode"] == "saved" and payload["networks"] == ["x", "threads"]


def test_a_publish_answer_draws_its_account_and_permalink():
    pid, x = str(uuid.uuid4()), str(uuid.uuid4())
    facts = _facts({pid: _fact([x])}, {x: _conn("x", "me")})
    ok = _build("publish_draft", {"status": "success", "post_id": pid, "connection_id": x,
                                  "permalink": "https://x.com/me/status/9", "task_id": "t"}, {}, facts)
    assert ok["outcome"] == "published" and ok["posts"][0]["permalinks"] == {"x": "https://x.com/me/status/9"}
    bad = _build("publish_draft", {"status": "failed", "post_id": pid, "connection_id": x,
                                   "last_error": "X refused it."}, {}, facts)
    assert bad["posts"][0]["state"] == "failed" and bad["posts"][0]["error"] == "X refused it."
    # Not confirmed yet: no card at all (the model polls get_publish_status).
    assert widget_result("publish_draft", {"status": "pending", "post_id": pid}, {}, user_id=uuid.uuid4()) is None


def test_one_cancelled_delivery_shows_its_account_alone():
    pid, x, bs, sid = (str(uuid.uuid4()) for _ in range(4))
    when = "2026-12-10T09:00:00+00:00"
    post = _fact([x, bs], status="scheduled", deliveries=[
        {"id": sid, "kind": "schedule", "connection_id": x, "status": "cancelled", "at": when,
         "published_at": None, "permalink": None, "error": None},
        {"id": str(uuid.uuid4()), "kind": "schedule", "connection_id": bs, "status": "pending", "at": when,
         "published_at": None, "permalink": None, "error": None}])
    facts = _facts({pid: post}, {x: _conn("x", "me"), bs: _conn("bluesky", "me.bsky.social")})
    payload = _build("cancel_scheduled", {"status": "cancelled", "post_status": "scheduled",
                                          "scheduled_post_id": sid, "post_id": pid}, {}, facts)
    [card] = payload["posts"]
    assert payload["mode"] == "cancelled" and payload["networks"] == ["x"] and card["state"] == "draft"
    assert "back_to_draft" not in payload
    # The last one returns the post to a draft and removes its rows: the
    # answer's acting_as names the account then.
    post["deliveries"], post["status"] = [], "draft"
    payload = _build("cancel_scheduled", {"status": "cancelled", "post_status": "draft", "scheduled_post_id": sid,
                                          "post_id": pid, "acting_as": {"bluesky": "Me.bsky.social"}}, {}, facts)
    assert payload["networks"] == ["bluesky"] and payload["back_to_draft"] is True


def test_a_published_post_whose_draft_was_deleted_still_shows_what_went_out():
    """"Nothing published" over a list of published posts — the
    draft gone, its account was never read. The answer's account is asked
    for by id, so the row draws: account, text, permalink."""
    x, gone = str(uuid.uuid4()), str(uuid.uuid4())
    asked = {}

    def load(user_id, post_ids, delivery_ids, connection_ids=()):
        asked["accounts"] = list(connection_ids)
        return _facts({}, {c: _conn("x", "me") for c in connection_ids})

    body = {"account": {"id": x, "platform": "x", "handle": "me"}, "has_more": False, "items": [
        {"id": str(uuid.uuid4()), "post_id": gone, "status": "published", "text": "What went out",
         "delivered_at": "2026-11-17T10:00:00+00:00", "permalink": "https://x.com/me/status/7", "kind": "unknown"}]}
    payload = PPC.post_cards_payload("list_published", body, {}, uuid.uuid4(), load=load)
    assert asked["accounts"] == [x]
    [card] = payload["posts"]
    assert card["text"] == "What went out" and card["account"]["handle"] == "me" and card["state"] == "published"
    assert card["permalinks"] == {"x": "https://x.com/me/status/7"}
    assert "link" not in card, "gone from Postory: no page to open"
    # A status read of the same delivery draws its account and how it ended.
    status = PPC.post_cards_payload("get_publish_status", {
        "kind": "publish", "id": str(uuid.uuid4()), "post_id": gone, "connection_id": x, "status": "success",
        "permalink": "https://x.com/me/status/7"}, {}, uuid.uuid4(), load=load)
    assert status["outcome"] == "published" and status["posts"][0]["account"]["handle"] == "me"
    # A draft read never falls back: a post id the caller cannot read draws nothing.
    assert PPC.post_cards_payload("get_draft", {"draft": {"id": gone}}, {}, uuid.uuid4(), load=load)["posts"] == []


def test_a_queued_delivery_status_gets_a_card(monkeypatch):
    pid, x = str(uuid.uuid4()), str(uuid.uuid4())
    when = "2026-12-10T09:00:00+00:00"
    facts = _facts({pid: _fact([x], status="scheduled", deliveries=[
        {"id": "d", "kind": "schedule", "connection_id": x, "status": "pending", "at": when,
         "published_at": None, "permalink": None, "error": None}])}, {x: _conn("x", "me")})
    monkeypatch.setattr(post_card_facts, "load_facts", lambda *a: facts)
    body = {"kind": "schedule", "id": "d", "post_id": pid, "connection_id": x, "status": "pending",
            "scheduled_at": when}
    meta, _ = widget_result("get_publish_status", body, {}, user_id=uuid.uuid4())
    card = meta[PAYLOAD_KEY]
    assert card["outcome"] == "scheduled" and card["posts"][0]["state"] == "scheduled"
    assert card["posts"][0]["when"] == when
    # A publish-now task still queued is going out, not "scheduled".
    meta, _ = widget_result("get_publish_status", {**body, "kind": "publish"}, {}, user_id=uuid.uuid4())
    assert meta[PAYLOAD_KEY]["outcome"] == "publishing"
    # Every other post-card tool's pending answer still gets none.
    assert widget_result("publish_draft", {"status": "pending", "post_id": pid}, {}, user_id=uuid.uuid4()) is None


def test_a_superseded_failure_status_draws_what_went_out(monkeypatch):
    """A failure the account got later reads as that
    account's delivery (published, its link), never "Not published"."""
    pid, x = str(uuid.uuid4()), str(uuid.uuid4())
    link = "https://x.com/me/status/9"
    facts = _facts({pid: _fact([x], status="archived", deliveries=[
        {"id": "f", "kind": "schedule", "connection_id": x, "status": "failed", "at": "2026-12-01T09:00:00+00:00",
         "published_at": None, "permalink": None, "error": "Reconnect the account."},
        {"id": "p", "kind": "schedule", "connection_id": x, "status": "published", "at": "2026-12-01T11:00:00+00:00",
         "published_at": "2026-12-01T11:00:00+00:00", "permalink": link, "error": None},
        # Queued again after it went out (qa `status_repost_fail.png`): not what the card draws.
        {"id": "q", "kind": "schedule", "connection_id": x, "status": "pending", "at": "2026-12-16T07:34:00+00:00",
         "published_at": None, "permalink": None, "error": None}])}, {x: _conn("x", "me")})
    monkeypatch.setattr(post_card_facts, "load_facts", lambda *a: facts)
    body = {"kind": "schedule", "id": "f", "post_id": pid, "connection_id": x, "status": "failed",
            "superseded": True, "last_error": "Reconnect the account.", "scheduled_at": "2026-12-01T09:00:00+00:00"}
    # get_publish_status, and publish_draft's replay of a superseded direct publish.
    for tool, answer in (("get_publish_status", body),
                         ("publish_draft", {"task_id": "f", "post_id": pid, "connection_id": x, "status": "failed",
                                            "superseded": True, "replayed": True, "last_error": "upload failed"})):
        meta, _ = widget_result(tool, answer, {}, user_id=uuid.uuid4())
        card = meta[PAYLOAD_KEY]
        assert card["outcome"] == "published", tool
        [post] = card["posts"]
        assert post["state"] == "published" and "error" not in post and post["permalinks"] == {"x": link}
        assert post["when"] == "2026-12-01T11:00:00+00:00", tool
    # A live failure stays "Not published" with its reason.
    meta, _ = widget_result("get_publish_status", {**body, "superseded": None}, {}, user_id=uuid.uuid4())
    assert meta[PAYLOAD_KEY]["outcome"] == "failed"
    assert meta[PAYLOAD_KEY]["posts"][0]["error"] == "Reconnect the account."


@pytest.mark.parametrize("tool, body, drawn", [
    # One account: `status` is the queued row's own, `pending`.
    ("schedule_draft", {"scheduled_post_id": "d", "status": "pending", "post_id": "P", "connection_id": "X",
                        "scheduled_at": "2026-12-10T09:00:00+00:00", "already_scheduled": False}, True),
    # The same answer for a delivery already queued (a replay).
    ("schedule_draft", {"scheduled_post_id": "d", "status": "pending", "post_id": "P", "connection_id": "X",
                        "scheduled_at": "2026-12-10T09:00:00+00:00", "already_scheduled": True}, True),
    ("get_publish_status", {"kind": "schedule", "id": "d", "post_id": "P", "connection_id": "X",
                            "status": "pending", "scheduled_at": "2026-12-10T09:00:00+00:00"}, True),
    # A publish-now not landed yet: the model polls get_publish_status, which draws it.
    ("publish_draft", {"status": "pending", "post_id": "P", "connection_id": "X", "task_id": "t"}, False),
])
def test_every_post_card_tool_whose_success_says_pending(monkeypatch, tool, body, drawn):
    """The pending gate (`widget_result`) is for a read's auto-refresh
    `pending`; a write whose normal success is a queued delivery keeps its card."""
    pid, x = str(uuid.uuid4()), str(uuid.uuid4())
    when = "2026-12-10T09:00:00+00:00"
    facts = _facts({pid: _fact([x], status="scheduled", deliveries=[
        {"id": "d", "kind": "schedule", "connection_id": x, "status": "pending", "at": when,
         "published_at": None, "permalink": None, "error": None}])}, {x: _conn("x", "me")})
    monkeypatch.setattr(post_card_facts, "load_facts", lambda *a: facts)
    body = {k: pid if v == "P" else x if v == "X" else v for k, v in body.items()}
    got = widget_result(tool, body, {}, user_id=uuid.uuid4())
    if not drawn:
        assert got is None
        return
    card = got[0][PAYLOAD_KEY]
    assert card["posts"][0]["state"] == "scheduled" and card["posts"][0]["when"] == when


def test_refused_moves_name_their_account_and_keep_their_post():
    """Two identical "needs to be reconnected" lines over no post.
    Each refusal names its account (the error's handle and platform) and its
    delivery's post still draws."""
    pid, th, bs = (str(uuid.uuid4()) for _ in range(3))
    s_th, s_bs = str(uuid.uuid4()), str(uuid.uuid4())
    facts = _facts({pid: _fact([th, bs], status="scheduled")},
                   {th: _conn("threads", "me"), bs: _conn("bluesky", "me.bsky.social")})
    facts["delivery_posts"] = {s_th: pid, s_bs: pid}
    asked = {}

    def load(user_id, post_ids, delivery_ids, connection_ids=()):
        asked["deliveries"] = list(delivery_ids)
        return facts

    reconnect = "This account needs to be reconnected in Postory."
    for action in ("reschedule", "cancel"):
        body = {"action": action, "applied": 0, "refused": 2, "results": [
            {"index": 0, "target_id": s_th, "ok": False,
             "error": {"code": "reconnect_required", "message": reconnect, "handle": "me", "platform": "threads"}},
            {"index": 1, "target_id": s_bs, "ok": False, "error": {
                "code": "reconnect_required", "message": reconnect, "handle": "me.bsky.social",
                "platform": "bluesky"}}]}
        payload = PPC.post_cards_payload("bulk_deliveries", body, {}, uuid.uuid4(), load=load)
        assert asked["deliveries"] == [s_th, s_bs]
        assert payload["refused"] == [{"message": reconnect, "label": "@me · Threads"},
                                      {"message": reconnect, "label": "@me.bsky.social · Bluesky"}]
        assert [c["id"] for c in payload["posts"]] == [pid]


def test_a_delete_answer_draws_no_card():
    """A permanent delete is REST's: no MCP answer is one, and
    a body that says so draws nothing."""
    plan = PPC.plan("bulk_drafts", {"action": "delete", "results": [
        {"index": 0, "post_id": str(uuid.uuid4()), "ok": True, "deleted": True}]}, {})
    assert plan is None


# --------------------------------------------------------------------------- #
# The caller's own rows, from the database
# --------------------------------------------------------------------------- #
@pytest.fixture()
def owner(db, monkeypatch):
    """X, Threads and Bluesky, credits plenty and the slots bought (as
    ``test_generate_post.stack``), so a schedule goes through."""
    from decimal import Decimal


    from tests.factories import make_credit_purchase

    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    for _ in range(2):
        grant_channels(db, user)
    user.calendar_preferences = {"tz": "Europe/Kyiv"}
    x = make_x_connection(db, user, platform_user_id="1", platform_username="me_x",
                          verified_type="blue", created_at=_AT, platform_avatar_url=PBS,
                          platform_display_name="Me on X")
    threads = make_threads_connection(db, user, platform_username="me_threads",
                                      created_at=_AT + timedelta(seconds=1))
    bluesky = make_bluesky_connection(db, user, platform_username="me.bsky.social",
                                      created_at=_AT + timedelta(seconds=2))
    db.flush()
    as_caller(monkeypatch, db, user)
    return user, x, threads, bluesky


def _server() -> FastMCP:
    from app.mcp.server import register_tools

    server = FastMCP("post-cards-test", middleware=[StructuredContentStrip()])
    register_tools(server)
    return server


@pytest.mark.db
async def test_create_and_schedule_over_the_wire(db, fake_redis, owner):
    user, x, threads, bluesky = owner
    ids = [str(x.id), str(threads.id), str(bluesky.id)]
    async with Client(_server()) as client:
        made = await client.call_tool("create_draft", {
            "parts": [{"text": "Part one"}, {"text": "Part two"}], "connection_ids": ids,
            "first_comment": "The link is here"})
        body = json.loads(made.content[0].text)
        # The model's copy is the lean echo, unchanged: the card rides _meta only.
        assert "postory.io/widget" not in made.content[0].text and made.structured_content is None
        assert "text" not in body["draft"]["parts"][0]
        card = made.meta[PAYLOAD_KEY]
        assert card["widget"] == "post_cards" and card["mode"] == "saved" and card["tz"] == "Europe/Kyiv"
        [post] = card["posts"]
        assert post["text"] == "Part one" and post["parts"] == 2 and post["first_comment"] is True
        assert post["networks"] == ["x", "threads", "bluesky"]
        assert post["account"] == {"platform": "x", "handle": "me_x", "name": "Me on X", "avatar_url": PBS}
        assert post["link"] == links.draft_url(body["draft"]["id"]) and post["state"] == "draft"
        # A new draft's event_date is the create default — no
        # planned day, so the card says "Draft", never its creation time.
        assert "when" not in post

        at = (datetime.now(timezone.utc) + timedelta(days=3)).replace(microsecond=0)
        queued = await client.call_tool("schedule_draft", {
            "post_id": body["draft"]["id"], "scheduled_at": at.isoformat()}, raise_on_error=False)
    assert queued.is_error is False
    card = queued.meta[PAYLOAD_KEY]
    answer = json.loads(queued.content[0].text)
    assert card["mode"] == "scheduled"
    assert card["counts"]["deliveries"] == 3, answer
    assert "refused" not in card
    [post] = card["posts"]
    assert post["state"] == "scheduled" and datetime.fromisoformat(post["when"]) == at


@pytest.mark.db
async def test_a_one_account_schedule_answers_pending_and_still_draws_its_card(db, fake_redis, owner):
    """`schedule_draft` for one account answers the row's status,
    `pending` (queued), and got no card in Claude Code and Codex."""
    _user, x, _threads, _bluesky = owner
    async with Client(_server()) as client:
        made = await client.call_tool("create_draft", {"parts": [{"text": "One account"}],
                                                       "connection_ids": [str(x.id)]})
        draft_id = json.loads(made.content[0].text)["draft"]["id"]
        at = (datetime.now(timezone.utc) + timedelta(days=2)).replace(microsecond=0)
        queued = await client.call_tool("schedule_draft", {
            "post_id": draft_id, "scheduled_at": at.isoformat(), "connection_id": str(x.id)},
            raise_on_error=False)
    answer = json.loads(queued.content[0].text)
    assert queued.is_error is False and answer["status"] == "pending", answer
    card = queued.meta[PAYLOAD_KEY]
    assert card["widget"] == "post_cards" and card["mode"] == "scheduled"
    assert card["counts"]["deliveries"] == 1
    [post] = card["posts"]
    assert post["state"] == "scheduled" and post["networks"] == ["x"]
    assert datetime.fromisoformat(post["when"]) == at


@pytest.mark.db
def test_another_users_post_draws_nothing(db, owner):
    user, x, *_ = owner
    other = make_user(db)
    theirs = make_post(db, other, content="not yours", social_connection_id=None)
    mine = make_post(db, user, content="mine", social_connection_id=x.id)
    shadow = make_post(db, user, content="hidden", status="session_shadow", social_connection_id=x.id)
    db.flush()
    facts = post_card_facts.load_facts(user.id, [str(theirs.id), str(mine.id), str(shadow.id)])
    assert list(facts["posts"]) == [str(mine.id)]
    assert facts["tz"] == "Europe/Kyiv"
    body = {"draft": {"id": str(theirs.id)}}
    assert widget_result("get_draft", body, {}, user_id=user.id)[0][PAYLOAD_KEY]["posts"] == []


@pytest.mark.db
def test_a_named_account_is_read_without_its_post_and_only_the_callers(db, owner):
    user, x, *_ = owner
    other = make_user(db)
    theirs = make_x_connection(db, other, platform_user_id="9", platform_username="not_me")
    db.flush()
    gone = str(uuid.uuid4())
    facts = post_card_facts.load_facts(user.id, [gone], (), [str(x.id), str(theirs.id)])
    assert facts["posts"] == {} and list(facts["connections"]) == [str(x.id)]
    body = {"account": {"id": str(x.id), "platform": "x", "handle": "me_x"}, "has_more": False, "items": [
        {"id": str(uuid.uuid4()), "post_id": gone, "status": "published", "text": "What went out",
         "delivered_at": "2026-11-17T10:00:00+00:00", "permalink": "https://x.com/me_x/status/7"}]}
    [card] = widget_result("list_published", body, {}, user_id=user.id)[0][PAYLOAD_KEY]["posts"]
    assert card["account"]["handle"] == "me_x" and card["text"] == "What went out"
    # Another user's account id in an answer draws nothing.
    body["account"]["id"] = str(theirs.id)
    assert widget_result("list_published", body, {}, user_id=user.id)[0][PAYLOAD_KEY]["posts"] == []


@pytest.mark.db
def test_the_read_is_a_constant_number_of_queries(db, owner):
    user, x, threads, _ = owner

    def queries(n: int) -> int:
        ids = []
        for i in range(n):
            post = make_post(db, user, content=f"post {i}", social_connection_id=x.id, status="scheduled")
            make_post_media(db, post, public_url=PBS)
            make_scheduled_post(db, user, post, x)
            ids.append(str(post.id))
        db.flush()
        seen: list = []

        def count(*_args):
            seen.append(1)

        connection = db.connection()
        event.listen(connection.engine, "before_cursor_execute", count)
        try:
            facts = post_card_facts.load_facts(user.id, ids)
        finally:
            event.remove(connection.engine, "before_cursor_execute", count)
        assert len(facts["posts"]) == n
        assert all(p["media"] == [{"url": PBS, "type": "image"}] for p in facts["posts"].values())
        return len(seen)

    assert queries(2) == queries(8)


@pytest.mark.db
async def test_a_failed_or_slow_read_costs_the_card_not_the_call(db, fake_redis, owner, monkeypatch):
    from app.mcp import result_middleware

    def broken(*_args):
        raise RuntimeError("database gone")

    monkeypatch.setattr(post_card_facts, "load_facts", broken)
    async with Client(_server()) as client:
        made = await client.call_tool("create_draft", {"parts": [{"text": "still saved"}],
                                                       "connection_ids": [str(owner[1].id)]})
    assert made.is_error is False and PAYLOAD_KEY not in (made.meta or {})
    assert json.loads(made.content[0].text)["draft"]["id"]

    answered = threading.Event()
    monkeypatch.setattr(post_card_facts, "load_facts",
                        lambda *a: (answered.wait(5), post_card_facts.empty_facts())[1])
    monkeypatch.setattr(result_middleware, "CARD_READ_TIMEOUT_S", 0.05)
    async with Client(_server()) as client:
        made = await client.call_tool("create_draft", {"parts": [{"text": "slow card"}],
                                                       "connection_ids": [str(owner[1].id)]})
    answered.set()
    assert made.is_error is False and PAYLOAD_KEY not in (made.meta or {})


# --------------------------------------------------------------------------- #
# a draft's footer — "Draft", or its planned day; never created_at
# --------------------------------------------------------------------------- #
def test_a_drafts_create_default_date_is_no_planned_day():
    created = datetime(2026, 11, 20, 7, 7, 52, 640618, tzinfo=timezone.utc)
    assert post_card_facts.planned_date(created, created) is None
    assert post_card_facts.planned_date(created + timedelta(seconds=3), created) is None
    planned = datetime(2026, 11, 23, 9, 0, tzinfo=timezone.utc)
    assert post_card_facts.planned_date(planned, created) == planned.isoformat()
    assert post_card_facts.planned_date(None, created) is None


def test_a_draft_card_carries_a_date_only_when_one_was_planned():
    pid, x = str(uuid.uuid4()), str(uuid.uuid4())
    unplanned = _build("create_draft", {"draft": {"id": pid}}, {},
                       _facts({pid: _fact([x], event_date=None)}, {x: _conn("x", "me")}))
    assert unplanned["posts"][0]["state"] == "draft" and "when" not in unplanned["posts"][0]
    planned = _build("create_draft", {"draft": {"id": pid}}, {},
                     _facts({pid: _fact([x], event_date="2026-11-23T09:00:00+00:00")}, {x: _conn("x", "me")}))
    assert planned["posts"][0]["when"] == "2026-11-23T09:00:00+00:00"


def test_the_kit_footer_says_draft_never_a_bare_time():
    from pathlib import Path

    kit = (Path(PPC.__file__).parent / "templates" / "_kit.js").read_text()
    assert "No date yet" not in kit
    assert 'if (!fixed && state === "draft") bits.unshift(STATES.draft);' in kit
    # (C): never "10:…" — each bit unbroken, the line wraps between them.
    assert '"pk-when-bit"' in kit and 'state === "draft") || [])' in kit
    css = (Path(PPC.__file__).parent / "templates" / "_base.css").read_text()
    rule = css[css.index(".pk-when {"):css.index("}", css.index(".pk-when {"))]
    assert "ellipsis" not in rule and "nowrap" not in rule
    assert ".pk-when-bit { white-space: nowrap; }" in css


@pytest.mark.db
def test_load_facts_drops_a_drafts_create_default_date(db, owner):
    user, x, *_ = owner
    created = datetime.now(timezone.utc).replace(microsecond=0)
    fresh = make_post(db, user, social_connection_id=x.id, status="draft", created_at=created,
                      event_date=created)
    planned_at = created + timedelta(days=3)
    planned = make_post(db, user, social_connection_id=x.id, status="draft", created_at=created,
                        event_date=planned_at)
    db.flush()
    facts = post_card_facts.load_facts(user.id, [str(fresh.id), str(planned.id)])
    assert facts["posts"][str(fresh.id)]["event_date"] is None
    assert datetime.fromisoformat(facts["posts"][str(planned.id)]["event_date"]) == planned_at


# --------------------------------------------------------------------------- #
# the preview is the words as one run, two lines (the landing's)
# --------------------------------------------------------------------------- #
def _template(name: str) -> str:
    from pathlib import Path

    return (Path(PPC.__file__).parent / "templates" / name).read_text()


def test_the_preview_collapses_whitespace_and_clamps_two_lines():
    import re

    kit = _template("_kit.js")
    # One helper turns every run of whitespace (paragraph breaks too) into one space.
    helper = re.search(r"function previewText\(text\) \{(.*?)\n  \}", kit, re.S).group(1)
    assert 'text.replace(/\\s+/g, " ").trim()' in helper
    pattern = re.compile(r"\s+")
    post = "3 glaze tips:\n\n1. Test every glaze.\n\n2. Apply it evenly.\t\n"
    assert pattern.sub(" ", post).strip() == "3 glaze tips: 1. Test every glaze. 2. Apply it evenly."
    # The post card: two lines of it unless the card asks for more, then the post's own lines, its paragraphs apart
    # (they ran together in ChatGPT) by a margin, so the clamp's "…" never stands on a blank line.
    assert "text = previewText(p.text);" in kit and "if (most > 2) fillText(copy, p.text);" in kit
    assert "String(most)" in kit and '"6"' not in kit and "src ? 2 : 6" not in kit
    css = _template("_base.css")
    rule = re.search(r"\.pk-text \{(.*?)\}", css, re.S).group(1)
    assert re.search(r"\.pk-para \+ \.pk-para \{ margin-top: [.\d]+em; \}", css)
    assert "-webkit-line-clamp: 2" in rule and "white-space: normal" in rule and "pre-line" not in rule
    # The calendar's chips read the same run of words.
    calendar = _template("calendar.html")
    assert "K.previewText(slot.text)" in calendar and "pre-line" not in calendar


# --------------------------------------------------------------------------- #
# a scheduled post wears only the networks it goes to
# --------------------------------------------------------------------------- #
def _five_accounts():
    pid = str(uuid.uuid4())
    ids = [str(uuid.uuid4()) for _ in range(5)]
    x, th, bs, li, x2 = ids
    conns = {x: _conn("x", "me"), th: _conn("threads", "me"), bs: _conn("bluesky", "me.bsky.social"),
             li: _conn("linkedin", "Me"), x2: _conn("x", "postory_io")}
    when = "2026-11-24T09:00:00+00:00"
    rows = [{"id": f"d-{a}", "kind": "schedule", "connection_id": a, "status": "pending", "at": when,
             "published_at": None, "permalink": None, "error": None} for a in (x, bs, li)]
    return pid, ids, conns, rows


def test_a_refused_account_draws_no_network_badge_but_a_draft_keeps_all():
    pid, (x, th, bs, li, x2), conns, rows = _five_accounts()
    facts = _facts({pid: _fact([x, th, bs, li, x2], status="scheduled", deliveries=rows)}, conns)
    refusal = {"code": "reconnect_required", "message": "Reconnect this account."}
    lines = [{"ok": True, "post_id": pid, "connection_id": a, "scheduled_post_id": f"d-{a}", "status": "pending"}
             for a in (x, bs, li)] + [{"ok": False, "post_id": pid, "connection_id": a, "label": lbl,
                                       "error": refusal} for a, lbl in ((th, "@me · Threads"), (x2, "@postory_io · X"))]
    for tool, body in (("schedule_draft", {"post_id": pid, "deliveries": lines}),
                       ("bulk_deliveries", {"action": "schedule", "results": lines}),
                       ("create_draft", {"drafts": [{"id": pid}], "deliveries": lines})):
        payload = _build(tool, body, {"post_id": pid}, facts)
        [card] = payload["posts"]
        assert card["networks"] == ["x", "bluesky", "linkedin"], tool
        assert payload["counts"] == {"deliveries": 3} and len(payload["refused"]) == 2
    # One account: its own badge.
    one = _build("schedule_draft", {"post_id": pid, "scheduled_post_id": f"d-{bs}", "status": "pending",
                                    "connection_id": bs}, {"post_id": pid}, facts)
    assert one["posts"][0]["networks"] == ["x", "bluesky", "linkedin"]
    # A cancelled row is no live delivery either.
    cancelled = [{**r, "status": "cancelled"} if r["connection_id"] == li else r for r in rows]
    gone = _build("get_draft", {"draft": {"id": pid}}, {},
                  _facts({pid: _fact([x, th, bs, li, x2], status="scheduled", deliveries=cancelled)}, conns))
    assert gone["posts"][0]["networks"] == ["x", "bluesky"]
    # A draft with no delivery wears every version's network.
    draft = _build("get_draft", {"draft": {"id": pid}}, {}, _facts({pid: _fact([x, th, bs, li, x2])}, conns))
    assert draft["posts"][0]["networks"] == ["x", "threads", "bluesky", "linkedin"]


def test_a_post_the_pace_refused_everywhere_draws_no_badge_and_its_lines_name_it():
    """create_draft's `posts` with `scheduled_at`, the second post
    refused on every account by the 10-minute spacing: it stays a draft with
    no network badge (it goes nowhere), and each refusal line names its post
    and its account; the first post keeps its badges."""
    one, two, x, bs = (str(uuid.uuid4()) for _ in range(4))
    conns = {x: _conn("x", "me"), bs: _conn("bluesky", "me.bsky.social")}
    when = "2026-11-23T10:00:00+00:00"
    rows = [{"id": f"d-{a}", "kind": "schedule", "connection_id": a, "status": "pending", "at": when,
             "published_at": None, "permalink": None, "error": None} for a in (x, bs)]
    facts = _facts({one: _fact([x, bs], status="scheduled", deliveries=rows), two: _fact([x, bs])}, conns)
    pace = {"code": "posting_too_often", "message": "Posts on this account go out at least 10 minutes apart."}
    lines = [{"ok": True, "post_id": one, "connection_id": a, "scheduled_post_id": f"d-{a}", "status": "pending",
              "label": lbl} for a, lbl in ((x, "@me · X"), (bs, "@me.bsky.social · Bluesky"))]
    lines += [{"ok": False, "post_id": two, "connection_id": a, "label": lbl, "error": pace}
              for a, lbl in ((x, "@me · X"), (bs, "@me.bsky.social · Bluesky"))]
    for tool, body in (("create_draft", {"drafts": [{"id": one}, {"id": two}], "deliveries": lines}),
                       ("bulk_deliveries", {"action": "schedule", "results": lines})):
        payload = _build(tool, body, {}, facts)
        first, second = payload["posts"]
        assert first["networks"] == ["x", "bluesky"] and first["state"] == "scheduled", tool
        assert second["networks"] == [] and second["state"] == "draft", tool
        assert payload["counts"] == {"deliveries": 2}
        assert payload["refused"] == [{"message": pace["message"], "label": "Post 2 · @me · X"},
                                      {"message": pace["message"], "label": "Post 2 · @me.bsky.social · Bluesky"}]
        assert payload["networks"] == ["x", "bluesky"]
    # One post, one call: the card is that post, so its lines name the account alone.
    solo = _build("schedule_draft", {"post_id": two, "deliveries": lines[2:]}, {"post_id": two}, facts)
    assert solo["posts"][0]["networks"] == [] and solo["refused"][0]["label"] == "@me · X"
