"""Harness states for the performance card — ``get_performance_summary`` and
``get_post_stats``.

The bodies are shaped like the tools' answers (``performance_ops`` over
``services/x_data/performance.summarize``, ``stats_ops.post_stats``) and go
through the REAL builder (``payloads_performance``). Invented text and
numbers; no user's data. ``res`` / ``err`` are the harness's ``call_result`` /
``error_result`` (this module never imports the harness: it runs as
``__main__``).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Callable

from app.mcp.widgets.dev.fixtures import BSKY, HANDLE, _acting_as, _freshness, _iso, freshness_after

_TOP = [
    "Shipped: you can now ask Claude to plan a week of posts and it drafts them straight into Postory.",
    "Thread on what 354 posts taught me about hooks \U0001f9f5 The first line is the whole post.",
    "Before / after of the new calendar. Week view finally shows threads as one card.",
]
_BOTTOM = [
    "Reminder: office hours at 3pm today.",
    "Small fix shipped for the calendar export.",
    "Weekend reading list, part 4.",
]


def _ranked(texts, now, views, engagement, platform: str, offset: int) -> list[dict]:
    out = []
    for n, text in enumerate(texts):
        pid = f"18{offset + n:02d}44710399550{n:03d}"
        url = {"x": f"https://x.com/{HANDLE}/status/{pid}",
               "bluesky": f"https://bsky.app/profile/{BSKY}/post/3perf{offset + n:04d}"}[platform]
        item = {"id": pid, "url": url, "text": text[:140], "posted_at": _iso(now - timedelta(days=3 + n * 6)),
                "views": views[n], "engagement": engagement[n],
                "engagement_rate_pct": round(100 * engagement[n] / views[n], 2) if views[n] else None,
                "media_type": ("IMAGE", "TEXT", "CAROUSEL")[n], "metrics_as_of": _iso(now - timedelta(hours=2))}
        out.append(item)
    return out


def summary_body(*, platform: str = "x", tz: str = "Europe/Warsaw") -> dict:
    """``days=30`` as ``performance.resolve_period`` answers it: from the local
    midnight 29 days before today (in ``tz``) to now; the daily rows are local
    dates. Warsaw: ``period.since`` is 22:00Z or 23:00Z the day before."""
    from zoneinfo import ZoneInfo

    now = datetime.now(timezone.utc).replace(microsecond=0)
    local_today = now.astimezone(ZoneInfo(tz)).replace(hour=0, minute=0, second=0)
    local_since = local_today - timedelta(days=29)
    since = local_since.astimezone(timezone.utc)
    daily = []
    for d in range(30):
        if d % 3 == 1:
            continue  # a day with no post: no entry, as the tool answers
        views = [1200, 3400, 900, 5600, 2100, 800, 12030, 4100, 2600, 1900][d % 10] + d * 37
        daily.append({"date": (local_since + timedelta(days=d)).date().isoformat(), "items": 1 + d % 2,
                      "views": views, "engagement": views // 23})
    body = {
        "stream": "posts",
        "period": {"since": _iso(since), "until": _iso(now), "tz": tz},
        "totals": {"items": 24, "views": 96210, "likes": 1840, "replies": 312, "reposts": 266,
                   "quotes": 41, "engagement": 2459},
        "averages": {"views": 4008.8, "engagement": 102.5, "engagement_rate_pct": 2.56},
        "excluded": {"no_metrics": 1, "no_views": 0},
        "metrics_as_of": {"oldest": _iso(now - timedelta(hours=3)), "newest": _iso(now - timedelta(hours=1)),
                          "early_snapshots": 0, "early_oldest_posted_at": None},
        "previous": {"since": _iso(since - timedelta(days=30)), "until": _iso(since),
                     "totals": {"items": 19, "views": 71400, "engagement": 2010},
                     "averages": {"views": 3757.9, "engagement": 105.8, "engagement_rate_pct": 2.82},
                     "change_pct": {"items": 26.3, "views": 34.7, "engagement": 22.3, "engagement_rate": -9.2}},
        "top": _ranked(_TOP, now, [48210, 12030, 9310], [1014, 412, 325], platform, 0),
        "bottom": _ranked(_BOTTOM, now, [450, 610, 870], [3, 5, 9], platform, 10),
        "best_weekday": {"weekday": "Tue", "items": 5, "avg_views": 6120.0, "avg_engagement": 151.2,
                         "engagement_rate_pct": 2.47},
        "best_hour": {"hour": 9, "items": 4, "avg_views": 7010.5, "avg_engagement": 188.0,
                      "engagement_rate_pct": 2.68},
        "by_weekday": [], "by_hour": [],
        "by_media_type": {
            "IMAGE": {"items": 9, "avg_views": 6210.0, "avg_engagement": 160.1, "engagement_rate_pct": 2.58},
            "TEXT": {"items": 12, "avg_views": 2410.3, "avg_engagement": 58.2, "engagement_rate_pct": 2.41},
            "VIDEO": {"items": 3, "avg_views": 4100.0, "avg_engagement": 98.7, "engagement_rate_pct": 2.4},
        },
        "daily": daily,
        "followers": {"start": 1204, "end": 1287, "change": 83, "daily": []},
        "observed": {"history_since": "2026-09-01", "days_with_data": 30},
        "freshness": _freshness(now),
        "acting_as": _acting_as(),
        "note": "Model-only note — never on the card.",
    }
    if platform == "bluesky":
        from app.services.x_data.platform_metrics import strip_views

        body = strip_views(body)
        body["views_available"] = False
        body["acting_as"] = {"postory": "demo@example.com", "bluesky": BSKY, "plan": "pro"}
        body.pop("followers")
    return body


def summary_after_refresh(kind: str) -> dict:
    """The full summary with the freshness its read's refresh left
    (``fixtures.freshness_after``: refreshed, refreshing, no_credit, stale)."""
    body = summary_body()
    body["freshness"] = freshness_after(datetime.now(timezone.utc).replace(microsecond=0), kind)
    return body


def uncovered_summary_body(*, wholly: bool = False) -> dict:
    """A previous period that starts before the held history
    (``performance_ops._uncovered_previous``): change_pct null and
    ``previous.held_since``; a period wholly before it has null totals too."""
    body = summary_body()
    previous = body["previous"]
    since = datetime.fromisoformat(previous["since"])
    held = since + timedelta(days=30 if wholly else 12)
    previous["change_pct"] = dict.fromkeys(previous["change_pct"])
    previous["held_since"] = held.date().isoformat()
    if wholly:
        previous["totals"] = dict.fromkeys(previous["totals"])
        previous["averages"] = dict.fromkeys(previous["averages"])
    return body


def thin_summary_body() -> dict:
    """A previous period of 2 posts: too few to compare (``thin_baseline``)."""
    body = summary_body()
    body["previous"]["totals"] = {"items": 2, "views": 3100, "engagement": 71}
    body["previous"]["change_pct"] = dict.fromkeys(body["previous"]["change_pct"])
    return body


def empty_summary_body() -> dict:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    since = now - timedelta(days=7)
    return {
        "stream": "posts",
        "period": {"since": _iso(since), "until": _iso(now), "tz": "Europe/Warsaw"},
        "totals": {"items": 0, "views": 0, "likes": 0, "replies": 0, "reposts": 0, "quotes": 0, "engagement": 0},
        "averages": {"views": None, "engagement": None, "engagement_rate_pct": None},
        "excluded": {"no_metrics": 0, "no_views": 0},
        "previous": {"since": _iso(since - timedelta(days=7)), "until": _iso(since),
                     "totals": {"items": 0, "views": 0, "engagement": 0},
                     "averages": {"views": None, "engagement": None, "engagement_rate_pct": None},
                     "change_pct": {"items": None, "views": None, "engagement": None, "engagement_rate": None}},
        "freshness": _freshness(now),
        "acting_as": _acting_as(),
    }


def post_stats_body(*, platform: str = "x") -> dict:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    posted = now - timedelta(days=12)
    daily = []
    views = likes = 0
    for d in range(12):
        views += [9000, 6100, 3200, 1900, 900, 700, 500, 410, 300, 220, 160, 120][d]
        likes += [210, 120, 60, 28, 14, 9, 6, 4, 3, 2, 1, 1][d]
        daily.append({"date": (posted + timedelta(days=d)).date().isoformat(), "likes": likes,
                      "reposts": likes // 7, "replies": likes // 12, "quotes": likes // 40,
                      "engagement": likes + likes // 7 + likes // 12 + likes // 40, "views": views})
    last = daily[-1]
    body = {
        "platform": platform, "platform_post_id": "1801447103995500000", "stream": "posts",
        "url": f"https://x.com/{HANDLE}/status/1801447103995500000",
        "posted_at": _iso(posted), "text": _TOP[0][:140],
        "totals": {"likes": last["likes"], "reposts": last["reposts"], "replies": last["replies"],
                   "quotes": last["quotes"], "engagement": last["engagement"], "views": last["views"],
                   "engagement_rate_pct": round(100 * last["engagement"] / last["views"], 2)},
        "metrics_as_of": _iso(now - timedelta(hours=2)),
        "days": 30, "daily": daily, "history_since": "2026-09-01", "acting_as": _acting_as(),
    }
    if platform == "bluesky":
        body["url"] = f"https://bsky.app/profile/{BSKY}/post/3perf0001"
        body["totals"].pop("views"), body["totals"].pop("engagement_rate_pct")
        for day in body["daily"]:
            day.pop("views")
        body["views_available"] = False
        body["acting_as"] = {"postory": "demo@example.com", "bluesky": BSKY, "plan": "pro"}
    return body


def post_stats_pending_body() -> dict:
    """A post Postory has no counts for yet (``stats_counts_pending``)."""
    return {"platform": "x", "platform_post_id": "1801447103995500999", "metrics_available": False,
            "note": "Postory has not saved this post's counts yet.", "hint_id": "stats_counts_pending",
            "days": 30, "daily": [], "history_since": None, "acting_as": _acting_as()}


def accounts_body() -> dict:
    """``performance_ops.performance_accounts``'s answer: three networks, one over an hour old."""
    x, bsky = summary_body(), summary_body(platform="bluesky")
    threads = {"platform": "threads", "handle": HANDLE}

    def line(n: int, platform: str, handle: str, totals: dict, **more) -> dict:
        return {"connection_id": f"0000000{n}-0000-4000-8000-00000000000{n}", "platform": platform,
                "handle": handle, "label": f"@{handle} · {platform}", "totals": totals, **more}

    accounts = [
        line(1, "x", HANDLE, {"items": 21, "views": 84210, "likes": 1904, "replies": 212, "reposts": 161,
                              "quotes": 22, "engagement": 2299},
             engagement_rate_pct=2.73, change_pct={"items": 5.0, "views": 18.4, "engagement": 9.1},
             followers={"start": 12104, "end": 12391, "change": 287}),
        line(2, "threads", threads["handle"], {"items": 14, "views": 9120, "likes": 402, "replies": 61,
                                               "reposts": 18, "quotes": 3, "engagement": 484},
             engagement_rate_pct=5.31, change_pct={"views": -12.2, "engagement": -4.0},
             followers={"start": 1288, "end": 1287, "change": -1}, freshness={"stale": True}),
        line(3, "bluesky", BSKY, {"items": 9, "likes": 118, "replies": 14, "reposts": 9, "quotes": 1,
                                  "engagement": 142}, views_available=False),
    ]
    top = [{**x["top"][0], "handle": HANDLE, "platform": "x", "connection_id": accounts[0]["connection_id"]},
           {**x["top"][1], "handle": HANDLE, "platform": "x", "connection_id": accounts[0]["connection_id"]},
           {**bsky["top"][0], "handle": BSKY, "platform": "bluesky", "connection_id": accounts[2]["connection_id"]}]
    return {"stream": "posts", "period": x["period"],
            "totals": {"items": 44, "views": 93330, "likes": 2424, "replies": 287, "reposts": 188, "quotes": 26,
                       "engagement": 2925},
            "top": top, "accounts": accounts, "accounts_note": "", "freshness_note": ""}


def states(res: Callable[..., dict], err: Callable[[], dict]) -> tuple[dict, dict]:
    summary, stats = "get_performance_summary", "get_post_stats"
    args = {"days": 30}
    post = {"post_id": "9a1d2b3c-0000-4000-8000-000000000001"}

    def state(tool, a, result):
        return {"tool": tool, "args": a, "result": result}

    out = {
        "full": state(summary, args, res(summary, summary_body(), args)),
        "period in UTC": state(summary, args, res(summary, summary_body(tz="UTC"), args)),
        "period in Tokyo (UTC+9)": state(summary, args, res(summary, summary_body(tz="Asia/Tokyo"), args)),
        "Bluesky (no views)": state(summary, args, res(summary, summary_body(platform="bluesky"), args)),
        "empty": state(summary, {"days": 7}, res(summary, empty_summary_body(), {"days": 7})),
        "refreshed · 1 credit": state(summary, args, res(summary, summary_after_refresh("refreshed"), args)),
        "refresh still running": state(summary, args, res(summary, summary_after_refresh("refreshing"), args)),
        "no credit to refresh": state(summary, args, res(summary, summary_after_refresh("no_credit"), args)),
        "stale (no refresh)": state(summary, args, res(summary, summary_after_refresh("stale"), args)),
        "previous not covered": state(summary, args, res(summary, uncovered_summary_body(), args)),
        "too few before": state(summary, args, res(summary, thin_summary_body(), args)),
        "several accounts": state(summary, args, res(summary, accounts_body(), args)),
        "raw — several accounts": state(summary, args, res(summary, accounts_body(), args, with_meta=False)),
        "post stats": state(stats, post, res(stats, post_stats_body(), post)),
        "post stats — Bluesky": state(stats, post, res(stats, post_stats_body(platform="bluesky"), post)),
        "post stats — no counts yet": state(stats, post, res(stats, post_stats_pending_body(), post)),
        "raw fallback (no _meta)": state(summary, args, res(summary, summary_body(), args, with_meta=False)),
        "raw — post stats": state(stats, post, res(stats, post_stats_body(), post, with_meta=False)),
        "raw — refreshed, not covered": state(summary, args, res(
            summary, {**uncovered_summary_body(), "freshness": freshness_after(
                datetime.now(timezone.utc).replace(microsecond=0), "refreshed")}, args, with_meta=False)),
        "loading": state(summary, args, None),
        "error": state(summary, args, err()),
    }
    return out, {}


__all__ = [
    "accounts_body", "empty_summary_body", "post_stats_body", "states", "summary_after_refresh", "summary_body",
    "thin_summary_body", "uncovered_summary_body",
]
