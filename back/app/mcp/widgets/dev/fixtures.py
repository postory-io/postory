"""Realistic tool bodies for the card harness — the RAW dicts the tools return.

Shaped exactly like ``list_posts`` / ``search_posts`` answers
(``tools_content``, ``tools_search``) so the harness runs them through the
real payload builder (the calendar's: ``cards_calendar``). Invented text and
ids; no user's data lives in the repo (``--live`` reads the dev DB instead).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

HANDLE = "postory_demo"

_TEXTS = [
    ("Shipped: you can now ask Claude to plan a week of posts and it drafts "
     "them straight into Postory. Nothing publishes until you say yes.", "IMAGE"),
    ("Hot take: most \"growth hacks\" on X are just posting at the same time "
     "every day. Consistency beats cleverness.", "TEXT"),
    ("Thread on what 354 posts taught me about hooks \U0001f9f5\n\n"
     "1/ The first line is the whole post. If it doesn't stop the scroll, "
     "nothing after it matters.", "TEXT"),
    ("Before / after of the new calendar. Week view finally shows threads as "
     "one card instead of five.", "CAROUSEL"),
    ("Tiny demo: reconnecting an X account in 12 seconds.", "VIDEO"),
    ("Question for founders: do you reply to every comment, or only the "
     "first hour? Genuinely curious what works for you.", "TEXT"),
    ("<b>This is not bold</b> & <script>alert(1)</script> — third-party "
     "text renders as text, never markup.", "TEXT"),
]


def _iso(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _post(i: int, now: datetime) -> dict:
    text, media = _TEXTS[i % len(_TEXTS)]
    item = {
        "id": f"18{i:02d}4471039955{i:04d}",
        "text": text,
        "timestamp": _iso(now - timedelta(days=i * 2 + 1, hours=i * 3)),
        "permalink": f"https://x.com/{HANDLE}/status/18{i:02d}4471039955{i:04d}",
        "views": [48210, 12030, 9310, 5120, 3890, 2210, 870, 450][i % 8],
        "likes": [812, 190, 244, 98, 61, 40, 12, 5][i % 8],
        "replies": [64, 41, 22, 9, 30, 71, 2, 1][i % 8],
        "reposts": [120, 12, 58, 7, 4, 3, 0, 0][i % 8],
        "quotes": [18, 3, 9, 0, 1, 2, 0, 0][i % 8],
        "metrics_as_of": _iso(now - timedelta(hours=2)),
    }
    if media != "TEXT":
        item["media_type"] = media
        item["media_urls"] = [f"https://pbs.twimg.com/media/demo{i}.jpg"]
    if i == 5:
        item["is_quote_post"] = True
    return item


def _freshness(now: datetime) -> dict:
    return {
        "stale": False,
        "last_refreshed_at": _iso(now - timedelta(minutes=38)),
        "age_minutes": 38,
        "hint": "Archive refreshed 38 minutes ago.",
    }


def freshness_after(now: datetime, kind: str, stream: str = "posts") -> dict:
    """The block as ``auto_refresh.annotate`` leaves it after the read's refresh:
    ``refreshed`` (landed, 1 credit), ``refreshing`` (still walking at the
    deadline), ``no_credit`` (no credit for it: the archive as it was) or
    ``stale`` (no refresh tried: an app without the import permission)."""
    if kind == "refreshed":
        return {"stale": False, "last_refreshed_at": _iso(now - timedelta(seconds=20)), "age_minutes": 0,
                "refreshed": {"run_id": "00000000-0000-4000-8000-0000000000f2", "credits_charged": 1.0,
                              "new": {"posts": 2}},
                "hint": "The account's data was older than an hour, so it was refreshed before this read."}
    stamp = _iso(now - timedelta(hours=26))
    block = {"stale": True, stream: {"last_refresh_at": stamp, "age_hours": 26, "age_minutes": 1560},
             "hint": "Archive last refreshed 26 hours ago."}
    if kind == "refreshing":
        block["refreshing"] = {"run_id": "00000000-0000-4000-8000-0000000000f3",
                               "connection_id": "00000000-0000-4000-8000-0000000000c1",
                               "started_at": _iso(now - timedelta(seconds=80)), "credits_held": 1.0}
    elif kind == "no_credit":
        block["refresh_needs_credit"] = {"price": 1.0, "credits_available": 0,
                                         "buy_url": "https://postory.example.com/pricing"}
    return block


def _acting_as() -> dict:
    return {"postory": "demo@example.com", "x": HANDLE, "plan": "pro"}


def list_posts_body(*, sort: str = "recent", page: int = 1, total: int = 12) -> dict:
    """One page of five; page 2 is the last."""
    now = datetime.now(timezone.utc)
    pool = [_post(i, now) for i in range(10)]
    if sort == "engagement":
        pool.sort(key=lambda p: -(p["likes"] + p["replies"] + p["reposts"] + p["quotes"]))
    elif sort != "recent":
        pool.sort(key=lambda p: -p[sort])
    items = pool[(page - 1) * 5: page * 5]
    body = {
        "items": items,
        "has_more": page == 1,
        "freshness": _freshness(now),
        "acting_as": _acting_as(),
    }
    if page == 1:
        body["next_cursor"] = "eyJvIjo1fQ"
    if total:
        body["total"] = total
    return body


def search_posts_body(*, limit: int = 10) -> dict:
    now = datetime.now(timezone.utc)
    items = []
    for n, i in enumerate((2, 0, 5, 1, 3, 6, 4)[: min(limit, 7)]):
        item = _post(i, now)
        item["similarity"] = round(0.91 - n * 0.06, 3)
        items.append(item)
    return {
        "items": items,
        "limit_reached": limit < 25 and len(items) >= min(limit, 7),
        "freshness": _freshness(now),
        "acting_as": _acting_as(),
    }


def empty_posts_body() -> dict:
    now = datetime.now(timezone.utc)
    return {"items": [], "has_more": False, "freshness": _freshness(now),
            "acting_as": _acting_as()}


def no_import_posts_body() -> dict:
    """An account that holds no post yet (``initial_import_needed``, nothing
    ``saved``): the one "not imported" case."""
    body = empty_posts_body()
    body["freshness"] = {**body["freshness"], "initial_import_needed": True,
                         "missing_streams": ["posts"], "saved": {"posts": 0}}
    return body


def importing_posts_body() -> dict:
    """Nothing held yet and the first import walking now."""
    body = no_import_posts_body()
    body["freshness"]["refreshing"] = {"run_id": "00000000-0000-4000-8000-0000000000f1",
                                       "connection_id": "00000000-0000-4000-8000-0000000000c1",
                                       "started_at": _iso(datetime.now(timezone.utc))}
    return body


def no_match_posts_body() -> dict:
    """An archive two-thirds imported that a ``q`` found nothing in: "No posts
    match", never "not imported" (@postory_io with q=tea)."""
    body = empty_posts_body()
    body["freshness"] = {**body["freshness"], "initial_import_needed": True,
                         "missing_streams": ["posts"], "saved": {"posts": 212}}
    return body


#: Two archive accounts of one user (a read over every account).
MERGED_ACCOUNTS = (
    ("00000000-0000-4000-8000-0000000000c1", "x", HANDLE),
    ("00000000-0000-4000-8000-0000000000c2", "threads", "postory_studio"),
)


def merged_posts_body(*, search: bool = False) -> dict:
    """``list_posts`` / ``search_posts`` with no account named and no default:
    every archive account, each row naming its own."""
    body = search_posts_body(limit=5) if search else list_posts_body()
    for n, item in enumerate(body["items"]):
        cid, platform, handle = MERGED_ACCOUNTS[n % 2]
        if platform == "threads":
            item.update(_on(item, "threads", n))
            item["permalink"] = f"https://www.threads.com/@{handle}/post/DemoPost{n:03d}"
        item.update(connection_id=cid, platform=platform, handle=handle)
    body.pop("acting_as", None)
    body.pop("freshness", None)
    body["accounts"] = [{"connection_id": c, "platform": p, "handle": h,
                         "label": f"@{h} · {'X' if p == 'x' else 'Threads'}"} for c, p, h in MERGED_ACCOUNTS]
    body["accounts_note"] = "No account named and no default: read every account with an archive (2)."
    return body


def error_body() -> dict:
    """What a refused read returns (``errors.error_body`` shape)."""
    return {
        "error": "reconnect_required",
        "message": "Your X connection expired. Reconnect it in Postory, then try again.",
    }


# --------------------------------------------------------------------------- #
# The posts card's other states: three networks, Bluesky with no
# view counts, an old Threads post with no counts, text-only posts.
# --------------------------------------------------------------------------- #
BSKY = "postory-demo.bsky.social"


def _on(item: dict, platform: str, i: int) -> dict:
    """``item`` as a Threads or Bluesky post (its link decides the platform)."""
    out = dict(item)
    if platform == "threads":
        out["permalink"] = f"https://www.threads.com/@{HANDLE}/post/DemoPost{i:03d}"
        out["media_urls"] = [u.replace("pbs.twimg.com/media", "scontent-cdg4-1.cdninstagram.com/v")
                             for u in item.get("media_urls", [])] or None
    elif platform == "bluesky":
        out["permalink"] = f"https://bsky.app/profile/{BSKY}/post/3demo{i:04d}"
        out.pop("views", None)
        out["views_available"] = False
        out["media_urls"] = [u.replace("pbs.twimg.com/media", "cdn.bsky.app/img/feed_thumbnail/plain")
                             for u in item.get("media_urls", [])] or None
    return {k: v for k, v in out.items() if v is not None}


def three_networks_body() -> dict:
    """One page whose posts sit on X, Threads and Bluesky (the card reads each
    post's network off its own link)."""
    body = list_posts_body()
    body["items"] = [_on(item, ("x", "threads", "bluesky")[n % 3], n) for n, item in enumerate(body["items"])]
    body.pop("next_cursor", None)
    body.update(has_more=False, total=5)
    return body


def bluesky_posts_body() -> dict:
    body = list_posts_body()
    body["items"] = [_on(item, "bluesky", n) for n, item in enumerate(body["items"][:4])]
    body["acting_as"] = {"postory": "demo@example.com", "bluesky": BSKY, "plan": "pro"}
    body.pop("next_cursor", None)
    body.update(has_more=False, total=4)
    return body


def threads_old_posts_body() -> dict:
    """Threads counts start 2024-04-13: an older post has none (not zeros)."""
    body = list_posts_body()
    items = [_on(item, "threads", n) for n, item in enumerate(body["items"][:3])]
    old = items[2]
    for key in ("views", "likes", "replies", "reposts", "quotes", "metrics_as_of"):
        old.pop(key, None)
    old["metrics_available"] = False
    old["timestamp"] = "2024-02-02T09:30:00Z"
    body["items"] = items
    body["acting_as"] = {"postory": "demo@example.com", "threads": HANDLE, "plan": "pro"}
    body.pop("next_cursor", None)
    body.update(has_more=False, total=3)
    return body


def text_only_posts_body() -> dict:
    body = list_posts_body()
    for item in body["items"]:
        item.pop("media_urls", None)
        item.pop("media_type", None)
    return body
