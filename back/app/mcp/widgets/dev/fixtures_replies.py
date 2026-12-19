"""Reply-card tool bodies for the harness — the RAW dicts the tools return.

Shaped like ``list_received_replies`` / ``get_replies_to_answer``
(``received_ops``), ``list_replies`` / ``search_replies`` /
``search_replies_by_parent`` (``tools_content``, ``tools_search``) and both
``answer_replies`` calls (``reply_plan_ops``, ``reply_send_ops``). Each body
also carries what the card must NOT receive — ``examples``, a
``confirmation_token``, the raw ``approval_url`` — so the harness shows the
builder dropping it. Invented text and ids.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

from app.mcp import links
from app.mcp.widgets.dev.fixtures import HANDLE, _acting_as, _freshness, _iso, freshness_after

_PEOPLE = [
    ("growthnerd", "Maya | growth", 18400, True),
    ("indiehacker_ro", "Radu", 2210, False),
    ("spam4you", "FREE FOLLOWERS", 3, False),
    ("devrel_sam", "Sam <b>not bold</b>", 950, False),
    ("marta_builds", "Marta", 12900, False),
]
_REPLIES = [
    "This is exactly what I needed. Does the draft keep my wording or rewrite it?",
    "How long did it take to see results from posting at the same time daily?",
    "Get 10k followers FAST, DM me!!!",
    "<script>alert(1)</script> is just text here — replies render as text.",
    "Would love a thread on the hooks data. Which first-line pattern won?",
]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _received(i: int, now: datetime, *, answered: bool = False) -> dict:
    user, name, followers, verified = _PEOPLE[i % len(_PEOPLE)]
    status = f"19{i:02d}88120044{i:04d}"
    item = {
        "id": status,
        "text": _REPLIES[i % len(_REPLIES)],
        "posted_at": _iso(now - timedelta(hours=i * 5 + 1)),
        "permalink": f"https://x.com/{user}/status/{status}",
        "author": {"username": user, "display_name": name, "followers": followers, "verified": verified},
        "metrics": {"likes": [12, 3, 0, 1, 7][i % 5], "replies": [2, 0, 0, 0, 1][i % 5]},
        "in_reply_to": {"text": "Thread on what 354 posts taught me about hooks \U0001f9f5",
                        "kind": "post", "posted_at": _iso(now - timedelta(days=1))},
    }
    if i % 5 == 2:
        item["low_quality"] = True
    if answered:
        item["answered"] = True
        item["my_answer"] = {"text": "It keeps your wording — you edit it before it is sent.",
                             "posted_at": _iso(now - timedelta(hours=i)),
                             "permalink": f"https://x.com/{HANDLE}/status/19{i:02d}9912004{i:04d}"}
    return item


def received_body(*, unanswered_only: bool = True, page: int = 1) -> dict:
    now = _now()
    start = 0 if page == 1 else 4
    items = [_received(i, now, answered=(not unanswered_only and i % 2 == 1)) for i in range(start, start + 4)]
    body = {"items": items, "has_more": page == 1, "total": 8, "freshness": _freshness(now),
            "acting_as": _acting_as()}
    if page == 1:
        body["next_cursor"] = "eyJwIjoiMjAyNi0wOS0yNSJ9"
    return body


def received_bluesky_body() -> dict:
    """Display-only fixture: a Bluesky author with no display name."""
    body = received_body()
    body["acting_as"] = {"postory": "fixture@example.invalid", "bluesky": "owner.bsky.social"}
    body["items"] = body["items"][:1]
    item = body["items"][0]
    item["permalink"] = "https://bsky.app/profile/creator-lab.bsky.social/post/abc123"
    item["reply_url"] = item["permalink"]
    item["author"] = {"username": "creator-lab.bsky.social", "display_name": None}
    body["has_more"] = False
    body["total"] = 1
    body.pop("next_cursor", None)
    return body


def to_answer_body() -> dict:
    now = _now()
    items = [_received(i, now) for i in (0, 1, 4)]
    for item in items:
        item["reply_url"] = f"https://x.com/intent/post?in_reply_to={item['id']}"
    return {"items": items, "has_more": False, "acting_as": _acting_as(),
            "examples": [{"text": "a past answer the model imitates — never on the card"}]}


def received_after_refresh(kind: str) -> dict:
    """The first page with the freshness its read's refresh left
    (``fixtures.freshness_after``)."""
    body = received_body()
    body["freshness"] = freshness_after(_now(), kind, stream="received_replies")
    return body


def empty_received_body() -> dict:
    return {"items": [], "has_more": False, "freshness": _freshness(_now()), "acting_as": _acting_as()}


def _mine(i: int, now: datetime) -> dict:
    user, name, _f, _v = _PEOPLE[(i + 1) % len(_PEOPLE)]
    status = f"17{i:02d}55120044{i:04d}"
    return {
        "id": status,
        "text": ["Great point — consistency is 80% of it.", "Yes! Thread coming Friday.",
                 "We tried that; the first hour matters most.", "Thanks Marta \U0001f64f"][i % 4],
        "timestamp": _iso(now - timedelta(days=i + 1)),
        "permalink": f"https://x.com/{HANDLE}/status/{status}",
        "likes": [14, 3, 22, 1][i % 4], "replies": [1, 0, 4, 0][i % 4], "views": [900, 210, 3100, 80][i % 4],
        "is_nested": i % 3 == 2,
        "parent": {"text": _REPLIES[(i + 1) % len(_REPLIES)], "author_username": user,
                   "author_display_name": name, "timestamp": _iso(now - timedelta(days=i + 1, hours=2))},
    }


def list_replies_body(*, page: int = 1) -> dict:
    now = _now()
    start = 0 if page == 1 else 4
    body = {"items": [_mine(i, now) for i in range(start, start + 4)], "has_more": page == 1,
            "total": 8, "acting_as": _acting_as(),
            "freshness": {**_freshness(now), "newest_saved_reply_at": _iso(now - timedelta(days=1))}}
    if page == 1:
        body["next_cursor"] = "eyJpIjoiMTcwMyJ9"
    return body


def search_replies_body() -> dict:
    now = _now()
    items = [{**_mine(i, now), "similarity": s} for i, s in ((2, 0.83), (0, 0.71))]
    return {"items": items, "limit_reached": True, "acting_as": _acting_as(),
            "coverage_note": "Searched your 1,240 imported replies; replies before March 2024 are not imported."}


def by_parent_body() -> dict:
    now = _now()
    groups = []
    for g, (sim, idx) in enumerate(((0.79, (0, 1)), (0.64, (2,)))):
        rows = [_mine(i, now) for i in idx]
        groups.append({"parent": rows[0]["parent"], "similarity": sim, "replies": rows,
                       "replies_total": len(rows) + (3 if g == 0 else 0)})
    return {"items": groups, "acting_as": _acting_as()}


def no_import_replies_body() -> dict:
    fresh = {**_freshness(_now()), "initial_import_needed": True, "saved": {"replies": 0}}
    return {"items": [], "has_more": False, "freshness": fresh, "acting_as": _acting_as()}


def no_match_replies_body() -> dict:
    """Replies held, none matching ``q``: "No replies match", not "not imported"."""
    fresh = {**_freshness(_now()), "initial_import_needed": True, "saved": {"replies": 64}}
    return {"items": [], "has_more": False, "freshness": fresh, "acting_as": _acting_as()}


#: Two archive accounts (a read over every account).
_MERGED = (("00000000-0000-4000-8000-0000000000c1", "x", HANDLE),
           ("00000000-0000-4000-8000-0000000000c2", "threads", "postory_studio"))


def merged_by_parent_body() -> dict:
    """``search_replies_by_parent`` over every account: each group names its
    account, its replies show that account's network and face."""
    body = by_parent_body()
    for n, group in enumerate(body["items"]):
        cid, platform, handle = _MERGED[n % 2]
        group.update(connection_id=cid, platform=platform, handle=handle)
        if platform == "threads":
            for r in group["replies"]:
                r["permalink"] = None
    body.pop("acting_as", None)
    body["accounts"] = [{"connection_id": c, "platform": p, "handle": h} for c, p, h in _MERGED]
    return body


def merged_received_body() -> dict:
    """``list_received_replies`` over every account: each reply names the
    account it came to."""
    body = received_body()
    for n, item in enumerate(body["items"]):
        cid, platform, handle = _MERGED[(n // 2) % 2]
        item.update(connection_id=cid, platform=platform, handle=handle)
        if platform == "threads":
            item["permalink"] = item["reply_url"] = f"https://www.threads.com/@{item['author']['username']}/post/DAbc{n}"
    for key in ("acting_as", "total", "freshness"):
        body.pop(key, None)
    body["accounts"] = [{"connection_id": c, "platform": p, "handle": h} for c, p, h in _MERGED]
    return body


def answer_plan_body(*, approval: bool) -> dict:
    """``answer_replies`` call 1. With ``approval`` the raw ``approval_url``
    rides along, as the tool returns it; the card gets it rebuilt."""
    lines = []
    for i, (user, text) in enumerate((("growthnerd", _REPLIES[0]), ("indiehacker_ro", _REPLIES[1]))):
        answer = ["It keeps your wording — you edit it before it is sent.",
                  "About three weeks of daily posting before the numbers moved."][i]
        lines.append({"index": i, "will_send": True, "offset_seconds": i * 90,
                      "preview": {"reply_to": {"author": user, "text": text},
                                  "parts": [{"text": answer, "chars": len(answer)}]}})
    lines.append({"index": 2, "will_send": False,
                  "preview": {"reply_to": {"author": "spam4you", "text": _REPLIES[2]}, "parts": []},
                  "error": {"code": "reply_target_unavailable",
                            "message": "That reply was deleted on X, so it can't be answered."}})
    body = {"items": lines, "will_send": 2, "refused": 1,
            "cost": {"deliveries": 2, "credits_per_delivery": 3, "credits_total": 6},
            "spacing_seconds": 90, "expires_in": 900, "confirmation_token": "tok_never_on_the_card",
            "acting_as": _acting_as()}
    if approval:
        body["approval_required"] = True
        body["approval_status"] = "pending"
        body["approval_url"] = links.approval_url(secrets.token_urlsafe(32))
    else:
        body["approval_required"] = False
        body["approval_status"] = "needs_chat_yes"
    return body


def answer_reconnect_body() -> dict:
    """``answer_replies`` call 1 on an account whose token died: every line is
    refused by preflight, as ``reply_plan_ops._plan_item`` refuses it — no
    preview, the reply named only by the ref the model passed (a link names
    its author, a bare id no one), the issue saying why, ``reconnect_url``."""
    refusal = {
        "code": "preflight_failed", "message": "This reply cannot be sent as it is.",
        "issues": [{"field": "social_connection_id", "code": "reconnect_required",
                    "message": f"Reconnect @{HANDLE} before publishing."}],
        "reconnect_url": links.accounts_url(),
        "hint": "Go to the Channels page and click Reconnect on that account to update its token.",
    }
    return {
        "items": [
            {"index": 0, "reply_to": "https://x.com/growthnerd/status/1900881200440000",
             "will_send": False, "error": refusal},
            {"index": 1, "reply_to": "1900881200440001", "will_send": False, "error": refusal},
        ],
        "will_send": 0, "refused": 2, "spacing_seconds": 90, "acting_as": _acting_as(),
    }


def answer_outcome_body(*, queued: bool = True, replayed: bool = False) -> dict:
    now = _now()
    plan = answer_plan_body(approval=False)
    body = {"results": [
        {"index": 0, "ok": True, "kind": "sent", "status": "success",
         "permalink": f"https://x.com/{HANDLE}/status/1999000111222333444",
         "preview": plan["items"][0]["preview"],
         "note": "Model instruction: tell the user this was posted."},
        {"index": 1, "ok": True, "kind": "queued", "status": "pending",
         "scheduled_at": _iso(now + timedelta(minutes=2)),
         "preview": plan["items"][1]["preview"]},
        {"index": 2, "ok": False, "kind": "sent", "status": "failed",
         "preview": {"reply_to": {"author": "reader", "text": "Can you explain?"},
                     "parts": [{"text": "Yes, here's the short version.", "chars": 30}]},
         "error": {"code": "publish_failed", "message": "X refused this reply."}},
    ], "sent": 1, "queued": 1, "failed": 1, "spacing_seconds": 60, "acting_as": _acting_as()}
    if not queued:  # the queued reply went out at once instead
        body["results"][1] = {**body["results"][0], "index": 1, "preview": plan["items"][1]["preview"]}
        body.update(sent=2, queued=0)
    if replayed:
        body["replayed"] = True
    return body


__all__ = [
    "answer_outcome_body", "answer_plan_body", "by_parent_body", "empty_received_body",
    "list_replies_body", "merged_received_body", "no_import_replies_body", "received_after_refresh", "received_body",
    "received_bluesky_body",
    "search_replies_body",
    "to_answer_body",
]
