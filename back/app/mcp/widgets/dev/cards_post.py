"""Harness states for the ``post_cards`` card.

Same shape as ``cards_v2``: ``err`` is the harness's ``error_result``. Each
state is a tool's own answer (the shape ``drafts_ops``, ``schedule_ops``,
``bulk_delivery_ops``, ``publish_outcome`` … return) run through the REAL
builder (``widgets.widget_result``); only the database read is replaced —
``post_card_facts.load_facts`` answers from ``FACTS`` below, a made-up studio
(no user's data), and the pictures are the kit gallery's ``data:`` crops
(``cards_kit.image``), which the harness CSP allows. A real payload only ever
carries https URLs on the card's CSP origins.

Fixtures only: a live answer is rendered with the harness's ``--saved FILE``
(the CallToolResult the MCP HTTP path returned, its ``_meta`` as is).

The studio has a LinkedIn account too (its "handle" is the member's name).
``--new-network`` (harness) first registers ``NewNetwork``, a made-up registry
entry with no icon in the kit, as a new network's entry would arrive: its
states show the card's fallback (the network's initial on a plain tile).
"""

from __future__ import annotations

import json
from typing import Callable

from app.mcp.widgets import PAYLOAD_KEY, widget_result
from app.mcp.widgets.dev.cards_kit import LONG, image
from app.services.networks import registry
from app.services.networks.base import Capabilities, MediaRules, NetworkProvider, TextRules
from app.services.networks.settings_models import NetworkSettings

USER = "00000000-0000-4000-8000-0000000000c0"
X = "0a000000-0000-4000-8000-000000000001"
TH = "0a000000-0000-4000-8000-000000000002"
BS = "0a000000-0000-4000-8000-000000000003"
LI = "0a000000-0000-4000-8000-000000000004"
NEW = "0a000000-0000-4000-8000-000000000005"
ALL3 = [X, TH, BS]


class _NewSettings(NetworkSettings):
    pass


class NewNetwork(NetworkProvider):
    """A made-up network (``--new-network``): one post, no first comment, no icon."""

    platform = "mastodon"
    label = "Mastodon"
    order = 90
    text = TextRules(counting="code_points", limit=500)
    media = MediaRules(max_items_per_part=4, max_images=4, max_videos=1, max_gifs=0, mix_images_and_video=False)
    capabilities = Capabilities()
    settings_model = _NewSettings


def register_new_network() -> None:
    """Dev only: the harness process alone (a CLI run) gets the made-up entry."""
    registry.PROVIDERS.setdefault(NewNetwork.platform, NewNetwork())


def _pid(n: int) -> str:
    return f"0b000000-0000-4000-8000-0000000000{n:02d}"


def _sid(n: int, account: int = 0) -> str:
    return f"0c000000-0000-4000-8000-00000000{n:02d}{account:02d}"


def _connections() -> dict:
    av = image("avatar")
    return {
        X: {"platform": "x", "handle": "kilnstudio", "name": "Kiln Studio", "avatar_url": av},
        TH: {"platform": "threads", "handle": "kiln.studio", "name": "Kiln Studio", "avatar_url": av},
        BS: {"platform": "bluesky", "handle": "kiln.bsky.social", "name": "Kiln Studio", "avatar_url": av},
        LI: {"platform": "linkedin", "handle": "Kiln Studio", "name": "Kiln Studio", "avatar_url": av},
        NEW: {"platform": "mastodon", "handle": "kiln@mastodon.social", "name": "Kiln Studio"},
    }


TEASER = ("Something new is taking shape at Kiln Studio. Our spring collection is all about thoughtful forms, "
          "everyday rituals, and pieces you'll want to reach for again and again. More soon.")
BEHIND = ("From the first sketch to the final glaze, every detail matters. We're working on Kiln Studio's spring "
          "collection with one idea in mind: make the everyday feel a little more special.")
SLOW = ("Slow mornings. Favorite corners. Objects that make a space feel like yours. That's the feeling behind "
        "Kiln Studio's spring collection. What would you love to see in it?")
WORKSHOP = [
    ("glaze-dip", "We're hosting a glaze workshop at Kiln Studio 🎨 One session to learn how glazes really work: "
                  "dipping, brushing, layering colors, and what the kiln does to them."),
    ("glaze-tiles", "Raw glaze looks nothing like the final color. A dull grey coat can come out of the kiln a deep "
                    "ocean blue 🌊"),
    ("spring-2", "What you'll try at the Kiln Studio glaze workshop:\n→ dipping vs. brushing\n→ layering two glazes "
                 "for depth\n→ test tiles to preview results"),
    ("spring-3", "People at the table copying a colour combo someone found by accident."),
    ("spring-1", "“Pick the exact colour of your own mug,” with a nudge to book."),
]
THREAD = "1/ Four things we learned firing 300 test tiles this month. A thread 🧵"
THREAD_REST = [
    "2/ Thickness beats recipe. The same glaze, one dip or two, came out as two different colours.",
    "3/ The top shelf runs hotter.\n\nWe stopped fighting it and gave it to the glazes that like it.",
    "4/ Write everything on the back of the tile. Your memory is not a glaze log.",
]


def _post(text: str, *, photo: str | None = None, accounts=ALL3, status: str = "draft", event: str | None = None,
          rest: tuple | list = (), first_comment: bool = False, own: tuple = (), deliveries: list | None = None) -> dict:
    parts, rest = 1 + len(rest), list(rest)
    return {
        "status": status, "event_date": event, "text": text, "parts": parts, "rest": rest, "first_comment": first_comment,
        "accounts": list(accounts),
        "versions": {cid: {"text": text if cid not in own else "Our own words for this network: " + text[:80],
                           "parts": parts, "rest": rest, "own": cid in own} for cid in accounts},
        "media": [{"url": image(photo), "type": "image"}] if photo else [],
        "deliveries": deliveries or [],
    }


def _queued(n: int, at: str, accounts=ALL3, status: str = "pending", **extra) -> list:
    return [{"id": _sid(n, i), "kind": "schedule", "connection_id": cid, "status": status, "at": at,
             "published_at": extra.get("published_at"), "permalink": extra.get("permalinks", {}).get(cid),
             "error": extra.get("error")} for i, cid in enumerate(accounts)]


def facts() -> dict:
    posts = {
        _pid(1): _post(TEASER, photo="spring-1", status="scheduled", deliveries=_queued(1, "2026-11-23T10:00:00Z")),
        _pid(2): _post(BEHIND, photo="spring-2", status="scheduled", deliveries=_queued(2, "2026-11-25T10:00:00Z")),
        _pid(3): _post(SLOW, photo="spring-3", status="scheduled", deliveries=_queued(3, "2026-11-27T10:00:00Z")),
        _pid(9): _post(THREAD, photo="glaze-tiles", rest=THREAD_REST, first_comment=True, own=(TH, BS),
                       event="2026-11-26T09:00:00Z"),
        _pid(10): _post("Kiln Studio is open late on Thursdays this month. Bring a friend, bring a mug idea.",
                        accounts=[X], event="2026-11-21T18:00:00Z"),
        _pid(11): _post(LONG, accounts=[TH], event="2026-11-24T09:00:00Z"),
        _pid(12): _post("Our first comment carries the booking link, so the post itself stays clean.",
                        photo="glaze-dip", accounts=[X, BS], first_comment=True, event="2026-11-22T12:00:00Z"),
        _pid(13): _post(TEASER, photo="spring-1", status="published", accounts=[X, BS], deliveries=_queued(
            13, "2026-11-19T09:30:00Z", accounts=[X, BS], status="published", published_at="2026-11-19T09:30:00Z",
            permalinks={X: "https://x.com/kilnstudio/status/1858000000000000001",
                        BS: "https://bsky.app/profile/kiln.bsky.social/post/3lb2kilnpost"})),
        _pid(14): _post(BEHIND, photo="spring-2", status="draft", accounts=[TH], deliveries=_queued(
            14, "2026-11-19T08:00:00Z", accounts=[TH], status="failed",
            error="Threads refused the image: it is larger than 8 MB.")),
        _pid(15): _post(SLOW, photo="spring-3", status="archived", accounts=[X], event="2026-11-10T10:00:00Z"),
        _pid(20): _post(TEASER, photo="spring-1", status="scheduled", accounts=[X, LI],
                        deliveries=_queued(20, "2026-11-23T10:00:00Z", accounts=[X, LI])),
        _pid(21): _post(BEHIND, photo="spring-2", accounts=[LI], event="2026-11-24T09:00:00Z"),
        # Written for four accounts; Threads refused, so three are queued.
        _pid(24): _post(SLOW, photo="spring-3", status="scheduled", accounts=[X, TH, BS, LI],
                        deliveries=_queued(24, "2026-11-24T09:00:00Z", accounts=[X, BS, LI])),
        _pid(22): _post(SLOW, photo="spring-3", accounts=[X, NEW], event="2026-11-25T09:00:00Z"),
        _pid(23): _post("Kiln Studio is open late on Thursdays this month.", accounts=[NEW],
                        event="2026-11-26T09:00:00Z"),
    }
    for i, (photo, text) in enumerate(WORKSHOP, start=4):
        # The first is just saved: no planned day, so its card says "Draft".
        posts[_pid(i)] = _post(text, photo=photo, event=None if i == 4 else f"2026-11-{16 + 2 * i:02d}T10:00:00Z")
    return {"tz": "Europe/Kyiv", "connections": _connections(), "posts": posts,
            "delivery_posts": {_sid(n, a): _pid(n) for n in (1, 2, 3) for a in range(3)}}


def _load(user_id, post_ids, delivery_ids=(), connection_ids=()) -> dict:
    """``post_card_facts.load_facts`` for the harness: the owned posts asked for."""
    every = facts()
    wanted = list(post_ids) + [every["delivery_posts"][d] for d in delivery_ids if d in every["delivery_posts"]]
    return {**every, "posts": {p: every["posts"][p] for p in wanted if p in every["posts"]}}


def _install() -> None:
    from app.mcp.widgets import payloads_post_cards as ppc
    from app.mcp.widgets import post_card_facts

    post_card_facts.load_facts = _load
    real = ppc._media_source_link
    # The kit's inline crops stand in for https media (module docstring).
    ppc._media_source_link = lambda url: url if isinstance(url, str) and url.startswith("data:image/") else real(url)


def _result(tool: str, body: dict, args: dict, *, meta: bool = True) -> dict:
    result: dict = {"content": [{"type": "text", "text": json.dumps(body)}], "isError": False}
    card = widget_result(tool, body, args, user_id=USER) if meta else None
    if card and card[0]:
        result["_meta"] = card[0]
    return result


def _lean(pid: str, accounts=ALL3, **extra) -> dict:
    """``drafts_ops.draft_body(lean=True)``: no text, ids and the accounts."""
    return {"draft": {"id": pid, "status": "draft", "parts": [{"n": 1, "id": None, "media_ids": []}],
                      "url": f"https://postory.example.com/posts?post={pid}", **extra}}


def _scheduled(pids: list, accounts=ALL3) -> dict:
    lines = [{"index": i * len(accounts) + a, "target_id": pid, "ok": True, "scheduled_post_id": _sid(int(pid[-2:]), a),
              "status": "pending", "post_id": pid, "connection_id": cid, "already_scheduled": False}
             for i, pid in enumerate(pids) for a, cid in enumerate(accounts)]
    return {"action": "schedule", "results": lines, "applied": len(lines), "refused": 0,
            "note": "Queued.", "credits": 9.0}


def states(err: Callable[[], dict]) -> tuple[dict, dict]:
    _install()
    three = [_pid(1), _pid(2), _pid(3)]
    five = [_pid(i) for i in range(4, 9)]
    write = {"status": "succeeded", "generation_id": "0d000000-0000-4000-8000-000000000001", "credits": {"text": 32.0, "images": 0.0, "total": 32.0},
             "drafts": [{"id": p, "accounts": []} for p in five]}
    partial = _scheduled([_pid(1), _pid(2)])
    partial["results"][2] = {"index": 2, "target_id": _pid(1), "ok": False, "label": "@kiln.bsky.social · Bluesky",
                             "error": {"code": "posting_too_often",
                                       "message": "Posts on this account go 10 minutes apart; the next slot is 10:10."}}
    partial["applied"], partial["refused"] = 5, 1
    # The second post refused on every account by the 10-minute spacing: no
    # badge, and each line names its post and account.
    paced = _scheduled([_pid(1), _pid(4)])
    for a, (h, n) in enumerate((("kilnstudio", "X"), ("kiln.studio", "Threads"), ("kiln.bsky.social", "Bluesky"))):
        paced["results"][3 + a] = {"index": 3 + a, "target_id": _pid(4), "ok": False, "label": f"@{h} · {n}",
                                   "error": {"code": "posting_too_often",
                                             "message": "Posts on this account go 10 minutes apart; the next slot is 10:10."}}
    paced["applied"], paced["refused"] = 3, 3
    one_on_three = {"post_id": _pid(1), "all_ok": True, "note": "Queued.", "deliveries": [
        {"connection_id": cid, "label": f"@{h} · {n}", "ok": True, "scheduled_post_id": _sid(1, a),
         "status": "pending", "scheduled_at": "2026-11-23T08:00:00+00:00", "post_id": _pid(1)}
        for a, (cid, h, n) in enumerate(((X, "kilnstudio", "X"), (TH, "kiln.studio", "Threads"),
                                         (BS, "kiln.bsky.social", "Bluesky")))]}
    preflight = {"post_id": _pid(12), "all_ok": True, "total_credits": 2.0, "deliveries": [
        {"connection_id": X, "label": "@kilnstudio · X", "ok": True, "issues": [], "warnings": [],
         "confirmation_token": "never-in-the-card", "cost": {"credits_per_delivery": 1.0}},
        {"connection_id": BS, "label": "@kiln.bsky.social · Bluesky", "ok": True, "issues": [], "warnings": [],
         "confirmation_token": "never-in-the-card", "cost": {"credits_per_delivery": 1.0}}]}
    not_ready = {"ok": False, "issues": [{"field": "parts[0]", "code": "text_too_long",
                                          "message": "Part 1 is 512 characters; Threads takes 500."}],
                 "warnings": [], "preview": {}, "cost": {"credits_per_delivery": 1.0}}
    published = {"task_id": _sid(13, 0), "status": "success", "post_id": _pid(13), "connection_id": X,
                 "permalink": "https://x.com/kilnstudio/status/1858000000000000001", "platform_post_ids": ["1"],
                 "credits": 1.0, "note": "Live on X."}
    failed = {"task_id": _sid(14, 0), "status": "failed", "post_id": _pid(14), "connection_id": TH,
              "last_error": "Threads refused the image: it is larger than 8 MB.", "needs_reconnect": False}
    rows = [{"id": _sid(13, 0), "source": "publish_now", "post_id": _pid(13), "status": "published",
             "delivered_at": "2026-11-19T09:30:00+00:00", "text": TEASER[:140], "text_truncated": True,
             "permalink": "https://x.com/kilnstudio/status/1858000000000000001", "kind": "post"},
            {"id": _sid(16, 0), "source": "scheduled", "post_id": _pid(16), "status": "published",
             "delivered_at": "2026-11-17T10:00:00+00:00", "text": "A post deleted from Postory since; the card "
             "shows what went out.", "permalink": "https://x.com/kilnstudio/status/1857000000000000002"}]
    cases = [
        ("3 posts scheduled (landing frame)", "bulk_deliveries",
         {"action": "schedule", "items": [{"post_id": p, "scheduled_at": "2026-11-23T10:00:00Z"} for p in three]},
         _scheduled(three)),
        ("5 drafts saved (Claude frame)", "generate_post", {"request": "Five posts for the glaze workshop"}, write),
        ("draft saved", "create_draft", {"parts": [{"text": TEASER}]}, _lean(_pid(4))),
        ("thread + first comment + own text", "create_draft", {}, _lean(_pid(9))),
        ("first comment, two networks", "create_draft", {}, _lean(_pid(12))),
        ("no image (one network)", "create_draft", {}, _lean(_pid(10))),
        ("long text, no image", "get_draft", {"post_id": _pid(11)}, _lean(_pid(11))),
        ("updated", "update_draft", {"post_id": _pid(4)}, _lean(_pid(4))),
        ("one post on 3 networks", "schedule_draft", {"post_id": _pid(1), "scheduled_at": "2026-11-23T10:00:00Z"},
         one_on_three),
        ("scheduled, one refused", "bulk_deliveries", {"action": "schedule"}, partial),
        ("scheduled, a post refused", "bulk_deliveries", {"action": "schedule"}, paced),
        ("rescheduled", "bulk_deliveries", {"action": "reschedule"}, {"action": "reschedule", "applied": 2, "refused": 0,
         "results": [{"index": i, "target_id": _sid(n, 0), "ok": True, "scheduled_post_id": _sid(n, 0),
                      "scheduled_at": "2026-11-26T09:00:00+00:00", "status": "pending"}
                     for i, n in enumerate((1, 2))]}),
        ("cancelled, back to draft", "cancel_scheduled", {"scheduled_post_id": _sid(4, 0)},
         {"status": "cancelled", "post_status": "draft", "scheduled_post_id": _sid(4, 0), "post_id": _pid(4),
          "acting_as": {"x": "kilnstudio", "label": "@kilnstudio · X"}}),
        # A key replayed from a new grant after its delivery was cancelled (row
        # kept): ok, status "cancelled" — the card says "Not scheduled".
        ("schedule retried, delivery cancelled", "schedule_draft",
         {"post_id": _pid(4), "scheduled_at": "2026-11-26T09:00:00+00:00", "idempotency_key": "retry-1"},
         {"scheduled_post_id": _sid(4, 0), "already_scheduled": False, "status": "cancelled",
          "scheduled_at": "2026-11-26T09:00:00+00:00", "post_id": _pid(4),
          "note": "This idempotency_key's delivery was cancelled; nothing is scheduled now."}),
        ("ready to publish (preflight)", "preflight_publish", {"post_id": _pid(12)}, preflight),
        ("not ready (preflight issue)", "preflight_publish", {"post_id": _pid(11)}, not_ready),
        ("published with links", "publish_draft", {"post_id": _pid(13)}, published),
        ("publish failed", "publish_draft", {"post_id": _pid(14)}, failed),
        ("published list", "list_published", {}, {"items": rows, "has_more": False,
                                                  "account": {"id": X, "platform": "x", "handle": "kilnstudio"}}),
        ("published list, drafts deleted", "list_published", {}, {
            "items": [dict(r, id=_sid(17 + i, 0), post_id=_pid(17 + i)) for i, r in enumerate(rows)],
            "has_more": False, "account": {"id": X, "platform": "x", "handle": "kilnstudio"}}),
        ("status: scheduled (pending)", "get_publish_status", {"task_id": _sid(1, 0)}, {
            "kind": "schedule", "id": _sid(1, 0), "platform": "x", "post_id": _pid(1), "connection_id": X,
            "handle": "kilnstudio", "status": "pending", "mode": "auto",
            "scheduled_at": "2026-11-23T10:00:00+00:00", "published_part_count": 0}),
        ("status: published, draft deleted", "get_publish_status", {"task_id": _sid(19, 0)}, {
            "kind": "publish", "id": _sid(19, 0), "platform": "bluesky", "post_id": _pid(19), "connection_id": BS,
            "handle": "kiln.bsky.social", "status": "success", "completed_at": "2026-11-18T16:00:00+00:00",
            "permalink": "https://bsky.app/profile/kiln.bsky.social/post/3lb2kilngone"}),
        ("reschedule refused (reconnect)", "bulk_deliveries", {"action": "reschedule"}, {
            "action": "reschedule", "applied": 0, "refused": 2, "results": [
                {"index": i, "target_id": _sid(n, a), "ok": False, "error": {
                    "code": "reconnect_required", "message": "This account needs to be reconnected in Postory.",
                    "handle": h, "platform": net}}
                for i, (n, a, h, net) in enumerate(((1, 1, "kiln.studio", "threads"),
                                                    (2, 2, "kiln.bsky.social", "bluesky")))]}),
        ("drafts list", "list_drafts", {}, {"items": [{"id": p} for p in five], "has_more": True}),
        ("archived", "bulk_drafts", {"action": "archive"}, {"action": "archive", "applied": 1, "refused": 0, "results": [
            {"index": 0, "post_id": _pid(15), "ok": True, "status": "archived", "message": "Archived."}]}),
        ("Postory writing", "generate_post", {"request": "…"}, {"status": "running", "generation_id": write["generation_id"]}),
        ("empty", "list_drafts", {}, {"items": [], "has_more": False}),
    ]
    li_on_two = {"post_id": _pid(20), "all_ok": True, "note": "Queued.", "deliveries": [
        {"connection_id": cid, "label": label, "ok": True, "scheduled_post_id": _sid(20, a), "status": "pending",
         "scheduled_at": "2026-11-23T08:00:00+00:00", "post_id": _pid(20)}
        for a, (cid, label) in enumerate(((X, "@kilnstudio · X"), (LI, "Kiln Studio · LinkedIn")))]}
    lines = [{"connection_id": cid, "label": label, "ok": True, "scheduled_post_id": _sid(24, a), "status": "pending",
              "scheduled_at": "2026-11-24T09:00:00+00:00", "post_id": _pid(24)}
             for a, (cid, label) in enumerate(((X, "@kilnstudio · X"), (BS, "@kiln.bsky.social · Bluesky"),
                                               (LI, "Kiln Studio · LinkedIn")))]
    lines.insert(1, {"connection_id": TH, "label": "@kiln.studio · Threads", "ok": False,
                     "error": {"code": "reconnect_required",
                               "message": "Threads needs reconnecting before it can post: reconnect it in Postory."}})
    four_one_refused = {"post_id": _pid(24), "all_ok": False, "note": "Queued 3 of 4.", "deliveries": lines}
    cases += [
        ("one post on 4 accounts, Threads refused", "schedule_draft",
         {"post_id": _pid(24), "scheduled_at": "2026-11-24T09:00:00Z"}, four_one_refused),
        ("LinkedIn: one post on X and LinkedIn", "schedule_draft",
         {"post_id": _pid(20), "scheduled_at": "2026-11-23T10:00:00Z"}, li_on_two),
        ("LinkedIn draft", "create_draft", {}, _lean(_pid(21), accounts=[LI])),
        ("LinkedIn too long (preflight)", "preflight_publish", {"post_id": _pid(21)}, {
            "ok": False, "issues": [{"field": "parts[0]", "code": "text_too_long",
                                     "message": "Part 1 is 3,214 characters; LinkedIn takes 3,000."}],
            "warnings": [], "preview": {}, "cost": {"credits_per_delivery": 1.0}}),
    ]
    if NewNetwork.platform in registry.PROVIDERS:
        cases += [("new network beside X (no icon yet)", "create_draft", {}, _lean(_pid(22))),
                  ("new network alone", "create_draft", {}, _lean(_pid(23)))]
    out = {name: {"tool": tool, "args": args, "result": _result(tool, body, args)}
           for name, tool, args, body in cases}
    out = {"full": out["3 posts scheduled (landing frame)"], **out}
    get = {"draft": {"id": _pid(9), "status": "draft", "platform": "x", "handle": "kilnstudio",
                     "parts": [{"n": 1, "text": THREAD}, {"n": 2, "text": "2/ …"}]}}
    out["raw fallback (no _meta)"] = {"tool": "get_draft", "args": {}, "result": _result("get_draft", get, {}, meta=False)}
    out["loading"] = {"tool": "create_draft", "args": {}, "result": None}
    out["error"] = {"tool": "create_draft", "args": {}, "result": err()}
    for state in out.values():
        meta = (state["result"] or {}).get("_meta") or {}
        assert "confirmation_token" not in json.dumps(meta.get(PAYLOAD_KEY) or {})
    return out, {}


CARDS = {"post_cards": lambda res, err: states(err)}

__all__ = ["CARDS", "NewNetwork", "facts", "register_new_network", "states"]
