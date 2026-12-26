"""The calendar card's harness states: a week like the app's.

Every state is a raw ``list_scheduled`` dict (the shape the tool answers:
``items`` with each row's account, ``drafts`` and ``published`` from
``include``, ``account``, ``period``) run through the REAL builder
(``payloads_calendar.calendar_payload``). Fixtures carry no user, so the one
seam the builder reads the database through, ``payloads_calendar._lookup``,
answers the fixture's own avatars, display names, pictures, label colours and
timezone; and the pictures are the kit gallery's inline images
(``cards_kit.image``), which ``_media_url`` lets through here alone (a real
payload only ever holds https URLs on the card's CSP origins).

The dates follow today: the busy week is this week (Monday to Sunday in
``TZ``), so the card opens on it; the previous and next weeks answer the
card's own ``list_scheduled`` calls from its arrows (``calls``, keyed by
``list_scheduled|since|<the week's start>``, as ``host.html`` looks them up).

``--live EMAIL`` reads the account's own rows instead (``harness._Live``):
the week the account's first call opens on, then each arrow press a real read.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Callable
from uuid import UUID, uuid5
from zoneinfo import ZoneInfo

from app.mcp.widgets import payloads_calendar
from app.mcp.widgets.dev import cards_kit

#: The fixture user's own clock (the card's week runs on it).
TZ = "Europe/Warsaw"
_NS = UUID("6b3d0f1e-5a0c-4f4e-9d38-1f6a2b7c9e01")

ACCOUNTS = {
    "x": {"id": str(uuid5(_NS, "x")), "platform": "x", "handle": "kilnstudio", "name": "Kiln Studio"},
    "threads": {"id": str(uuid5(_NS, "threads")), "platform": "threads", "handle": "kiln.studio",
                "name": "Kiln Studio"},
    "bluesky": {"id": str(uuid5(_NS, "bluesky")), "platform": "bluesky", "handle": "kilnstudio.bsky.social",
                "name": "Kiln Studio"},
    # LinkedIn's "handle" is the member's name (its registry entry: no "@").
    "linkedin": {"id": str(uuid5(_NS, "linkedin")), "platform": "linkedin", "handle": "Kiln Studio",
                 "name": "Kiln Studio"},
}
PHOTOS = ("spring-1", "glaze-tiles", "spring-2", "glaze-dip", "spring-3")


def _id(name: str) -> str:
    return str(uuid5(_NS, name))


def _monday(today: date | None = None) -> date:
    zone = ZoneInfo(TZ)
    day = today or datetime.now(zone).date()
    return day - timedelta(days=day.weekday())


def _at(monday: date, day: int, hh: int, mm: int = 0) -> str:
    local = datetime.combine(monday + timedelta(days=day), time(hh, mm), ZoneInfo(TZ))
    return local.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def week_since(monday: date) -> str:
    """The ``since`` the card sends for the week of ``monday`` (JS toISOString)."""
    local = datetime.combine(monday, time(0, 0), ZoneInfo(TZ)).astimezone(timezone.utc)
    return local.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _delivery(name: str, net: str, at: str, text: str, status: str = "pending", **extra) -> dict:
    acc = ACCOUNTS[net]
    row = {"id": _id("d-" + name), "post_id": _id("p-" + name), "text": text, "part_count": 1,
           "scheduled_at": at, "status": status, "mode": "publish", "connection_id": acc["id"],
           "platform": net, "handle": acc["handle"], "created_via": "mcp"}
    row.update(extra)
    return row


def _draft(name: str, net: str, at: str, text: str, targets: tuple = (), **extra) -> dict:
    acc = ACCOUNTS[net]
    row = {"id": _id("p-" + name), "status": "draft", "text": text, "event_date": at}
    if targets:
        row["targets"] = [{"connection_id": ACCOUNTS[t]["id"], "platform": t, "handle": ACCOUNTS[t]["handle"]}
                          for t in (net, *targets)]
    else:
        row["target"] = {"connection_id": acc["id"], "platform": net, "handle": acc["handle"]}
    row.update(extra)
    return row


def _published(name: str, net: str, at: str, text: str, permalink: str, **extra) -> dict:
    acc = ACCOUNTS[net]
    row = {"id": _id("pub-" + name), "source": "publish_now", "post_id": _id("p-" + name), "status": "published",
           "delivered_at": at, "text": text, "permalink": permalink, "connection_id": acc["id"],
           "platform": net, "handle": acc["handle"]}
    row.update(extra)
    return row


#: post name -> (media count, first picture or "video"), labels (name, colour).
MEDIA: dict[str, tuple] = {}
LABELS: dict[str, list] = {}


def busy_week(monday: date) -> dict:
    MEDIA.update({"launch": (3, "spring-1"), "glaze": (1, "glaze-tiles"), "behind": (1, "spring-2"),
                  "teaser": (1, "video"), "sale": (2, "glaze-dip"), "recap": (1, "spring-3")})
    LABELS.update({"launch": [("Launch", "spot")], "glaze": [("Workshop", "surface-lavender")],
                   "teaser": [("Launch", "spot"), ("Video", "surface-mint")],
                   "sale": [("Promo", "wait")], "tips": [("Tips", "surface-sage")]})
    items = [
        _delivery("launch", "x", _at(monday, 0, 10),
                  "Something new is taking shape at Kiln Studio. Our spring collection lands Thursday — "
                  "first look below.", part_count=3),
        _delivery("glaze", "threads", _at(monday, 0, 17, 30),
                  "Raw glaze looks nothing like the final colour. A dull grey coat turns into this deep blue."),
        _delivery("tips", "bluesky", _at(monday, 1, 9),
                  "Three things we learned firing 400 mugs this winter: patience, airflow, and labels on every shelf."),
        _delivery("behind", "x", _at(monday, 2, 12),
                  "From the first sketch to the final glaze, every detail matters. Here is the bench today."),
        _delivery("teaser", "threads", _at(monday, 3, 8, 15), "Thursday. 10:00. Bring coffee. ☕"),
        _delivery("sale", "x", _at(monday, 3, 10), "The spring collection is live — 10% off this weekend only."),
        # One post to four accounts at one time: one chip (the app's calendarGroups).
        *[_delivery("sale", net, _at(monday, 3, 10), "The spring collection is live — 10% off this weekend only.",
                    id=_id("d-sale-" + net)) for net in ("threads", "bluesky", "linkedin")],
        *[_delivery("launch", net, _at(monday, 0, 10),
                    "Something new is taking shape at Kiln Studio. Our spring collection lands Thursday — "
                    "first look below.", part_count=3, id=_id("d-launch-" + net)) for net in ("threads", "bluesky")],
        _delivery("quote", "bluesky", _at(monday, 4, 11),
                  "“Slow mornings. Favourite corners. Objects that make a space feel like yours.”"),
        _delivery("live", "x", _at(monday, 4, 15), "Going live from the studio at 3pm — questions welcome.",
                  status="publishing"),
        _delivery("broken", "bluesky", _at(monday, 0, 8),
                  "Monday morning glaze test — which one wins?", status="failed",
                  last_error="Bluesky refused the image: it is larger than 1 MB."),
        _delivery("recap", "threads", _at(monday, 5, 18), "Week one of the spring collection, in five pictures."),
        _delivery("thanks", "x", _at(monday, 6, 19), "Thank you for an incredible launch week. More soon."),
    ]
    drafts = [
        _draft("idea", "x", _at(monday, 1, 14), "Idea: a short thread on how we pick clay suppliers.",
               targets=("threads", "bluesky")),
        _draft("poll", "threads", _at(monday, 2, 16), "Poll: matte or gloss for the next batch?"),
        _draft("draft-sun", "bluesky", _at(monday, 6, 10), ""),
    ]
    published = [
        _published("hello", "x", _at(monday, 0, 7, 30), "Good morning from the kiln room.",
                   "https://x.com/kilnstudio/status/1858000000000000001"),
        _published("open", "bluesky", _at(monday, 1, 18),
                   "Open studio this Saturday — come throw a pot with us.",
                   "https://bsky.app/profile/kilnstudio.bsky.social/post/3lbxyz2abc"),
    ]
    # Today splits the week as it would: what was due before now went out
    # (its post link on its network), what is after is still queued.
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    for row in items:
        if row["status"] == "pending" and row["scheduled_at"] < now:
            row["status"] = "published"
            row["permalink"] = {
                "x": "https://x.com/kilnstudio/status/1858000000000000009",
                "threads": "https://www.threads.com/@kiln.studio/post/DCdef456",
                "bluesky": "https://bsky.app/profile/kilnstudio.bsky.social/post/3lbqrs9xyz",
                "linkedin": "https://www.linkedin.com/feed/update/urn:li:share:7260000000000000009",
            }[row["platform"]]
    # A scheduled delivery that went out (also in `published`): drawn once.
    items.append(_delivery("out", "threads", _at(monday, 1, 8), "New mugs on the shelf.", status="published",
                           permalink="https://www.threads.com/@kiln.studio/post/DCabc123"))
    published.append({**_published("out", "threads", _at(monday, 1, 8), "New mugs on the shelf.",
                                   "https://www.threads.com/@kiln.studio/post/DCabc123"),
                      "id": _id("d-out"), "source": "scheduled"})
    return _body(monday, items, drafts, published)


def _body(monday: date, items: list, drafts: list | None = None, published: list | None = None) -> dict:
    body = {
        "items": items, "has_more": False, "next_cursor": None,
        "account": {**{k: ACCOUNTS["x"][k] for k in ("id", "platform", "handle")}},
        "period": {"since": week_since(monday), "until": week_since(monday + timedelta(days=7))},
        "acting_as": {"postory": "owner@example.com", "x": "kilnstudio"},
    }
    if drafts is not None:
        body["drafts"] = drafts
    if published is not None:
        body["published"] = published
    return body


def linkedin_week(monday: date) -> dict:
    """The busy week with a LinkedIn account beside the three:
    a queued post, a draft for X and LinkedIn, and one that went out."""
    MEDIA.update({"li-launch": (1, "spring-1")})
    body = busy_week(monday)
    body["items"] = [*body["items"],
                     _delivery("li-launch", "linkedin", _at(monday, 3, 9),
                               "Our spring collection is live. Here is what three months of glaze tests taught us "
                               "about making everyday objects."),
                     _delivery("li-hiring", "linkedin", _at(monday, 5, 11),
                               "We are hiring a studio assistant for the summer season.")]
    body["drafts"] = [*body["drafts"],
                      _draft("li-idea", "x", _at(monday, 4, 13), "How a small studio plans a launch week.",
                             targets=("linkedin",))]
    body["published"] = [*body["published"],
                         _published("li-hello", "linkedin", _at(monday, 0, 9), "A new season at Kiln Studio.",
                                    "https://www.linkedin.com/feed/update/urn:li:share:7260000000000000001")]
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    for row in body["items"]:
        if row["platform"] == "linkedin" and row["status"] == "pending" and row["scheduled_at"] < now:
            row["status"] = "published"
            row["permalink"] = "https://www.linkedin.com/feed/update/urn:li:share:7260000000000000009"
    return body


def last_week(monday: date) -> dict:
    prev = monday - timedelta(days=7)
    MEDIA.update({"autumn": (1, "glaze-dip")})
    items = [
        _delivery("autumn", "x", _at(prev, 1, 10), "The last of the autumn glazes — thank you all.", status="published",
                  permalink="https://x.com/kilnstudio/status/1857000000000000002"),
        _delivery("missed", "threads", _at(prev, 3, 9), "Kiln day! Doors open at nine.", status="failed",
                  last_error="Threads asked to reconnect the account before it can post."),
    ]
    published = [_published("fri", "bluesky", _at(prev, 4, 12), "Friday studio playlist is up.",
                            "https://bsky.app/profile/kilnstudio.bsky.social/post/3lbprev01")]
    return _body(prev, items, [], published)


def long_week(monday: date) -> dict:
    LABELS.update({"long-1": [("A label with a very long name that will not fit", "block"), ("Second", "ink"),
                              ("Third", "run")]})
    long_text = ("This is a very long post that goes on and on, with a link https://example.com/a/very/long/path "
                 "and #hashtags #ceramics #pottery #handmade and @mentions, to prove the card clamps it "
                 "cleanly in every layout without pushing the column wider than the week. ") * 2
    items = [_delivery(f"long-{i}", ("x", "threads", "bluesky")[i % 3], _at(monday, 2, 9 + i), long_text,
                       part_count=12 if i == 1 else 1) for i in range(1, 9)]
    for row in items:
        row["text"] = row["text"][:140]
        row["text_truncated"] = True
    return _body(monday, items, [], [])


def _lookup(user_id, connection_ids, post_ids) -> dict:
    """The fixture's faces, pictures, label colours and clock (module docstring)."""
    names = {_id("p-" + n): n for n in {*MEDIA, *LABELS}}
    media, labels = {}, {}
    for pid in post_ids:
        name = names.get(str(pid))
        if name in MEDIA:
            count, pic = MEDIA[name]
            media[pid] = (count, None, "video") if pic == "video" else (count, cards_kit.image(pic), "image")
        if name in LABELS:
            labels[pid] = LABELS[name]

    class Row:
        def __init__(self, acc: dict):
            self.id = UUID(acc["id"])
            self.platform = acc["platform"]
            self.platform_username = acc["handle"]
            self.platform_display_name = acc["name"]
            self.platform_avatar_url = cards_kit.image("avatar")

    accounts = {UUID(a["id"]): Row(a) for a in ACCOUNTS.values() if UUID(a["id"]) in set(connection_ids)}
    # One account without a picture: the kit draws its initials.
    bsky = UUID(ACCOUNTS["bluesky"]["id"])
    if bsky in accounts:
        accounts[bsky].platform_avatar_url = None
    # "poll" was saved with no day chosen: its date is its creation default,
    # so its chip shows its day and no time (post_card_facts.planned_date).
    planned = {pid: pid != UUID(_id("p-poll")) for pid in post_ids}
    return {"tz": TZ, "accounts": accounts, "media": media, "labels": labels, "planned": planned}


def _fixture_seams() -> None:
    from app.mcp import links

    # The site's own origin, so the card's https-only links show (a dev
    # stack's http://localhost front is not one a card may open).
    links._base = lambda: "https://postory.example.com"
    payloads_calendar._lookup = _lookup
    payloads_calendar._caller_id = lambda user_id: UUID(int=1)
    real = payloads_calendar._media_source_link
    payloads_calendar._media_url = lambda url: url if isinstance(url, str) and url.startswith(
        "data:image/") else real(url)


def states(src, call_result: Callable, error_result: Callable) -> tuple[dict, dict]:
    monday = _monday()
    week = {"status": "all", "include": ["drafts", "published"], "since": week_since(monday),
            "until": week_since(monday + timedelta(days=7)), "limit": 100}
    if src.live:
        return _live(src, call_result, error_result)
    _fixture_seams()
    tool = "list_scheduled"
    busy = busy_week(monday)
    # One slot and the long day sit in next week: still queued whatever day
    # the harness runs (this week's past hours draw a queued post overdue).
    later = monday + timedelta(days=7)
    ahead = {**week, "since": week_since(later), "until": week_since(later + timedelta(days=7))}
    one = _body(later, [_delivery("launch", "x", _at(later, 3, 10),
                                  "Something new is taking shape at Kiln Studio.")], [], [])
    empty = _body(monday, [], [], [])
    # What the server answers for tag="Launch": only the posts with it.
    launch = {_id("p-" + n) for n, tags in LABELS.items() if any(t == "Launch" for t, _ in tags)}
    tagged = {**busy, **{k: [r for r in busy[k] if str(r.get("post_id") or r.get("id")) in launch]
                         for k in ("items", "drafts", "published")}}
    upcoming = {k: v for k, v in busy.items() if k not in ("period", "drafts", "published")}
    # The last row of page one is one account of a post that goes to three at
    # once; "Load more" brings the other two and they join its chip ((B)).
    split = "A first look at the spring collection, on all three networks tonight."
    upcoming = {**upcoming, "items": [i for i in busy["items"] if i["status"] == "pending"]
                + [_delivery("split", "x", _at(monday, 6, 21), split)],
                "has_more": True, "next_cursor": "fixture-page-2"}
    # A month asked for (the model's "what's planned in December"): the
    # range starts mid-week on an empty week, its posts a week later — the
    # card opens on the posts' week (``open_week``), never the empty one.
    m_start = monday + timedelta(days=15)
    month = {**week, "since": m_start.isoformat(), "until": (m_start + timedelta(days=30)).isoformat()}
    in_month = monday + timedelta(days=21)
    month_body = {**_body(in_month, [], [_draft("dec-1", "x", _at(in_month, 1, 10), "Winter glaze notes, part one."),
                                         _draft("dec-2", "threads", _at(in_month, 3, 16),
                                                "Studio closed for the holidays from the 23rd.")], []),
                  "period": {"since": month["since"], "until": month["until"]}}
    # Asked for days that hold nothing; the next post is two weeks on.
    gap = {**week, "since": (monday + timedelta(days=8)).isoformat(), "until": (monday + timedelta(days=10)).isoformat()}
    gap_body = {**_body(later, [], [], []), "period": {"since": gap["since"], "until": gap["until"]},
                "next_post_at": _at(in_month, 1, 10)}
    page2 = _body(later, [*(_delivery("split", net, _at(monday, 6, 21), split, id=_id("d-split-" + net))
                            for net in ("bluesky", "linkedin")),
                          _delivery("next-1", "x", _at(later, 1, 10), "Next week: the summer glaze preview."),
                          _delivery("next-2", "threads", _at(later, 3, 12), "Studio hours change next week.")])
    page2 = {k: v for k, v in page2.items() if k != "period"}
    st: dict = {
        "full": {"tool": tool, "args": week, "result": call_result(tool, busy, week)},
        "empty week": {"tool": tool, "args": week, "result": call_result(tool, empty, week)},
        "with LinkedIn": {"tool": tool, "args": week, "result": call_result(tool, linkedin_week(monday), week)},
        "one slot": {"tool": tool, "args": ahead, "result": call_result(tool, one, ahead)},
        "long text": {"tool": tool, "args": ahead, "result": call_result(tool, long_week(later), ahead)},
        # The model's plain call (no range, no include), one page of more.
        "upcoming (no range)": {"tool": tool, "args": {"status": "active"},
                                "result": call_result(tool, upcoming, {"status": "active"})},
        # Nothing queued: the card reads the week's drafts and published posts itself.
        "nothing queued (plain call)": {"tool": tool, "args": {}, "result": call_result(
            tool, {k: v for k, v in _body(monday, []).items() if k != "period"}, {})},
        "month range (posts a week in)": {"tool": tool, "args": month,
                                          "result": call_result(tool, month_body, month)},
        "empty days, next post later": {"tool": tool, "args": gap, "result": call_result(tool, gap_body, gap)},
        "label filter": {"tool": tool, "args": {**week, "tag": "Launch"},
                         "result": call_result(tool, tagged, {**week, "tag": "Launch"})},
        "raw fallback (no _meta)": {"tool": tool, "args": week,
                                    "result": call_result(tool, busy, week, with_meta=False)},
        "loading": {"tool": tool, "args": week, "result": None},
        "error": {"tool": tool, "args": week, "result": error_result()},
    }
    calls = {f"{tool}||p2|": call_result(tool, page2, {"status": "active"})}
    for offset, body in ((-7, last_week(monday)), (0, busy), (7, _body(monday + timedelta(days=7), [], [], [])),
                         (14, _body(monday + timedelta(days=14), [], [], [])),
                         (21, {**month_body, "period": _body(in_month, [])["period"]}),
                         # A week with more rows than one read brings: the card says so.
                         (28, {**_body(monday + timedelta(days=28), [
                             _delivery("crowded", "x", _at(monday + timedelta(days=28), 2, 10), "Kiln day, every hour."),
                         ], [], []), "has_more": True}),
                         (-14, _body(monday - timedelta(days=14), [], [], []))):
        start = monday + timedelta(days=offset)
        args = {**week, "since": week_since(start), "until": week_since(start + timedelta(days=7))}
        calls[f"{tool}|since|{args['since']}"] = call_result(tool, body, args)
    return st, calls


def _live(src, call_result: Callable, error_result: Callable) -> tuple[dict, dict]:
    """The account's own rows: this week and the weeks round it, real reads."""
    tool = "list_scheduled"
    monday = _monday()
    st: dict = {}
    calls: dict = {}
    for offset in (-14, -7, 0, 7, 14):
        start = monday + timedelta(days=offset)
        args = {"status": "all", "include": ["drafts", "published"], "since": week_since(start),
                "until": week_since(start + timedelta(days=7)), "limit": 100}
        body = src.list_scheduled(args, None)
        result = call_result(tool, body, args)
        calls[f"{tool}|since|{args['since']}"] = result
        if offset == 0:
            st["full"] = {"tool": tool, "args": args, "result": result}
    st["loading"] = {"tool": tool, "args": st["full"]["args"], "result": None}
    st["error"] = {"tool": tool, "args": st["full"]["args"], "result": error_result()}
    return st, calls


__all__ = ["TZ", "busy_week", "linkedin_week", "states", "week_since"]
