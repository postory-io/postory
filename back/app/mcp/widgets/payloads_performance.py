"""The performance card's payload — ``get_performance_summary`` and ``get_post_stats``.

Same allowlist rules as ``payloads.py`` (its docstring): only what
``performance.html`` draws, key by key; post text capped and written with
``textContent``; a post link only where it lands on X, Threads or Bluesky
(``_post_link``). Read-only: the card calls no tool, so ``args`` is empty and
no id it gets is ever handed back.

Honest gaps, never zeros: a Bluesky answer has no view keys at all
(``platform_metrics.strip_views``) and carries ``views_available: false``, so
the card writes "n/a" where views would be; a post with no counts
(``metrics_available: false``: an old Threads post, a post not read yet) has no
numbers here, and the card says so. A number the tool leaves null (a change
over an uncovered previous period, a rate with no views) stays absent, and
``baseline`` says why a change is missing, from structured facts only:
``held_since`` (the tool's ``previous.held_since``: Postory holds the
stream only from that day, so the period before is not covered) or ``items``
(the period before holds under ``performance.MIN_BASELINE_ITEMS``: too few to
compare). ``freshness`` (``payload_common._freshness``) says when the data was
refreshed and what this read paid for it.

* ``kind: "summary"`` — one account over a period: totals, the engagement
  rate, the change against the previous period, followers, the day-by-day
  series (by the day the posts went out), the best weekday and hour, results
  by media type, the top and bottom three posts.
* ``kind: "accounts"`` — several accounts over a period, short:
  the sums, one row per account (its numbers, change and followers) and the
  best posts of them all; never a full summary per account.
* ``kind: "post"`` — one post: its latest counts and its daily readings.
"""

from __future__ import annotations

from datetime import datetime
from typing import Callable, Optional

from app.mcp import networks
from app.mcp.widgets import payload_faces as faces
from app.mcp.widgets.payload_common import (
    PAYLOAD_VERSION,
    _compact,
    _freshness,
    _int,
    _link_platform,
    _num,
    _post_link,
    _str,
)

#: The post text a card shows (``performance.TEXT_CAP`` and ``stats_ops.TEXT_CAP``).
TEXT_CAP = 140
#: A period spans 366 days at most (``performance.MAX_DAYS``); a post's history 180.
DAILY_CAP = 400
COUNTS = ("views", "likes", "replies", "reposts", "quotes", "engagement")
CHANGES = ("items", "views", "engagement", "engagement_rate")
MEDIA_TYPES = ("TEXT", "IMAGE", "VIDEO", "CAROUSEL", "GIF", "LINK")
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

#: The allowlists — the tests read these.
SUMMARY_KEYS = (
    "v", "widget", "kind", "args", "account", "views_available", "stream", "period", "days",
    "ranged", "totals", "rate", "change", "followers", "daily", "best", "media", "top",
    "bottom", "no_metrics", "freshness", "baseline",
)
ACCOUNTS_KEYS = (
    "v", "widget", "kind", "args", "account", "stream", "period", "days", "ranged", "totals", "accounts",
    "top", "stale", "no_metrics",
)
ACCOUNT_ROW_KEYS = (
    "platform", "handle", "name", "avatar_url", "totals", "rate", "change", "followers", "views_available",
    "no_metrics",
)
POST_KEYS = ("v", "widget", "kind", "args", "account", "views_available", "post", "days", "daily", "freshness")
BASELINE_KEYS = ("held_since", "items")
TOP_ITEM_KEYS = (
    "id", "text", "text_truncated", "posted_at", "permalink", "platform", "views", "engagement",
    "rate", "media_type",
)


def _text(value) -> str:
    return value[:TEXT_CAP] if isinstance(value, str) else ""


def _counts(block, keys=COUNTS) -> dict:
    block = block if isinstance(block, dict) else {}
    return {k: block[k] for k in keys if _int(block.get(k)) is not None and block[k] >= 0}


def _top(item) -> Optional[dict]:
    if not isinstance(item, dict):
        return None
    permalink = _post_link(item.get("url"))
    media = _str(item.get("media_type"), 20)
    return _compact({
        "id": _str(item.get("id"), 100),
        "text": _text(item.get("text")),
        "text_truncated": True if item.get("text_truncated") is True else None,
        "posted_at": _str(item.get("posted_at"), 40),
        "permalink": permalink,
        "platform": _link_platform(permalink),
        "views": _int(item.get("views")),
        "engagement": _int(item.get("engagement")),
        "rate": _num(item.get("engagement_rate_pct")),
        "media_type": media if media in MEDIA_TYPES else None,
    })


def _bucket(row) -> Optional[dict]:
    """A weekday/hour/media bucket: items and the averages the card draws."""
    if not isinstance(row, dict) or _int(row.get("items")) is None:
        return None
    return _compact({
        "items": row["items"],
        "avg_views": _num(row.get("avg_views"), 1),
        "avg_engagement": _num(row.get("avg_engagement"), 1),
        "rate": _num(row.get("engagement_rate_pct")),
    })


def _best(body: dict) -> dict:
    out: dict = {}
    weekday = body.get("best_weekday")
    if isinstance(weekday, dict) and weekday.get("weekday") in WEEKDAYS:
        out["weekday"] = {"weekday": weekday["weekday"], **(_bucket(weekday) or {})}
    hour = body.get("best_hour")
    if isinstance(hour, dict) and _int(hour.get("hour")) is not None and 0 <= hour["hour"] <= 23:
        out["hour"] = {"hour": hour["hour"], **(_bucket(hour) or {})}
    return out


def _date(value) -> Optional[str]:
    """A ``YYYY-MM-DD`` day, else None."""
    if not isinstance(value, str) or len(value) != 10:
        return None
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        return None
    return value


def _daily(rows, keys) -> list:
    out = []
    for row in rows if isinstance(rows, list) else []:
        day = _date(row.get("date")) if isinstance(row, dict) else None
        if day:
            out.append({"date": day, **_counts(row, keys)})
    return out[-DAILY_CAP:]


def _period_days(period: dict, arguments: Optional[dict]) -> Optional[int]:
    """The "last N days" the card names: the call's own ``days`` (default 30,
    the tool's), never a span re-measured from the period's instants (``days=30``
    runs from a local midnight to now, so it rounds to 29 or 31). A ranged call
    counts its inclusive local dates."""
    args = arguments if isinstance(arguments, dict) else {}
    days = args.get("days")
    if isinstance(days, int) and not isinstance(days, bool) and days >= 1:
        return days
    if not (args.get("since") or args.get("until")):
        return 30
    try:
        since = datetime.fromisoformat(period["since"])
        until = datetime.fromisoformat(period["until"])
    except (KeyError, TypeError, ValueError):
        return None
    return max(1, round((until - since).total_seconds() / 86400))


def _views_hidden(body: dict) -> bool:
    platform, _ = faces.acting(body)
    return body.get("views_available") is False or (platform is not None and not networks.has_views(platform))


def _baseline(body: dict, change: dict) -> Optional[dict]:
    """Why the change against the period before is missing, or None.

    Only when no change is kept and the period itself holds items: the held
    history starts after the period before began (``previous.held_since``), or
    that period holds 1–2 items (``thin_baseline``). None before at all is no
    comparison and needs no word.
    """
    from app.services.x_data.performance import thin_baseline

    previous = body.get("previous") if isinstance(body.get("previous"), dict) else None
    if previous is None or change or not (_int((body.get("totals") or {}).get("items")) or 0) > 0:
        return None
    held = _date(previous.get("held_since"))
    if held:
        return {"held_since": held}
    items = _int((previous.get("totals") or {}).get("items"))
    if items and items > 0 and thin_baseline(items):
        return {"items": items}
    return None


def _account_row(entry) -> Optional[dict]:
    """One account of the merged answer (``performance_ops._account_line``)."""
    known = networks.provider(entry.get("platform")) if isinstance(entry, dict) else None
    if known is None:
        return None
    followers = entry.get("followers") if isinstance(entry.get("followers"), dict) else {}
    change = entry.get("change_pct") if isinstance(entry.get("change_pct"), dict) else {}
    hidden = entry.get("views_available") is False
    row = {
        "platform": known.platform,
        "handle": _str(entry.get("handle"), 64),
        **faces.row_face(entry),
        "totals": _counts(entry.get("totals"), ("items", *COUNTS)),
        "rate": None if hidden else _num(entry.get("engagement_rate_pct")),
        "change": _compact({k: _num(change.get(k), 1) for k in ("views", "engagement")}) or None,
        "followers": _compact({k: _int(followers.get(k)) for k in ("end", "change")}) or None,
        "views_available": False if hidden else None,
        "no_metrics": _int(entry.get("no_metrics")) or None,
    }
    return _compact(row)


def accounts_payload(body: dict, arguments: Optional[dict]) -> dict:
    """Several accounts at once → one short card."""
    period = body.get("period") if isinstance(body.get("period"), dict) else {}
    entries = [e for e in body["accounts"] if isinstance(e, dict)]
    top = []
    for item in (body.get("top") if isinstance(body.get("top"), list) else [])[:3]:
        shown = _top(item)
        if shown:
            known = networks.provider(item.get("platform"))
            owner = {"platform": known.platform, "handle": _str(item.get("handle"), 64), **faces.row_face(item)} if known else None
            top.append({**shown, **({"owner": _compact(owner)} if owner else {})})
    return _compact({
        "v": PAYLOAD_VERSION,
        "widget": "performance",
        "kind": "accounts",
        "args": {},
        "account": {},
        "stream": "replies" if body.get("stream") == "replies" else "posts",
        "period": _compact({"since": _str(period.get("since"), 40), "until": _str(period.get("until"), 40),
                            "tz": _str(period.get("tz"), 64)}),
        "days": _period_days(period, arguments),
        "ranged": isinstance(arguments, dict) and bool(arguments.get("since") or arguments.get("until")),
        "totals": _counts(body.get("totals"), ("items", *COUNTS)),
        "accounts": [row for row in map(_account_row, entries) if row],
        "top": top or None,
        # How many accounts' numbers are over an hour old: the merged read refreshes none.
        "stale": sum(1 for e in entries if (e.get("freshness") or {}).get("stale") is True) or None,
        "no_metrics": sum(_int(e.get("no_metrics")) or 0 for e in entries) or None,
    })


def summary_payload(tool: str, body: dict, arguments: Optional[dict]) -> dict:
    """``get_performance_summary`` → the account's period at a glance, or
    several accounts' (:func:`accounts_payload`)."""
    if isinstance(body.get("accounts"), list):
        return accounts_payload(body, arguments)
    period = body.get("period") if isinstance(body.get("period"), dict) else {}
    payload: dict = {
        "v": PAYLOAD_VERSION,
        "widget": "performance",
        "kind": "summary",
        "args": {},
        "account": faces.account_face(body, arguments),
        "stream": "replies" if body.get("stream") == "replies" else "posts",
        "period": _compact({"since": _str(period.get("since"), 40), "until": _str(period.get("until"), 40),
                            "tz": _str(period.get("tz"), 64)}),
        "days": _period_days(period, arguments),
        "ranged": isinstance(arguments, dict) and bool(arguments.get("since") or arguments.get("until")),
        "totals": _counts(body.get("totals"), ("items", *COUNTS)),
        "freshness": _freshness(body),
    }
    if _views_hidden(body):
        payload["views_available"] = False
        payload["totals"].pop("views", None)
    averages = body.get("averages") if isinstance(body.get("averages"), dict) else {}
    rate = _num(averages.get("engagement_rate_pct"))
    if rate is not None and "views_available" not in payload:
        payload["rate"] = rate
    previous = body.get("previous") if isinstance(body.get("previous"), dict) else {}
    change = previous.get("change_pct") if isinstance(previous.get("change_pct"), dict) else {}
    kept = {k: _num(change.get(k), 1) for k in CHANGES}
    if "views_available" in payload:
        kept.pop("views"), kept.pop("engagement_rate")
    if any(v is not None for v in kept.values()):
        payload["change"] = _compact(kept)
    baseline = _baseline(body, payload.get("change") or {})
    if baseline:
        payload["baseline"] = baseline
    followers = body.get("followers") if isinstance(body.get("followers"), dict) else {}
    if _int(followers.get("end")) is not None:
        payload["followers"] = _compact({k: _int(followers.get(k)) for k in ("start", "end", "change")})
    views = () if "views_available" in payload else ("views",)
    daily = _daily(body.get("daily"), ("items", *views, "engagement"))
    if daily:
        payload["daily"] = daily
    best = _best(body)
    if best:
        payload["best"] = best
    media = body.get("by_media_type") if isinstance(body.get("by_media_type"), dict) else {}
    rows = [{"type": k, **b} for k, v in media.items() if k in MEDIA_TYPES and (b := _bucket(v))]
    if rows:
        payload["media"] = sorted(rows, key=lambda r: -r["items"])
    for key in ("top", "bottom"):
        items = [t for t in (_top(i) for i in (body.get(key) or [])[:3] if isinstance(body.get(key), list)) if t]
        if "views_available" in payload:
            for item in items:
                item.pop("views", None), item.pop("rate", None)
        if items:
            payload[key] = items
    excluded = body.get("excluded") if isinstance(body.get("excluded"), dict) else {}
    if _int(excluded.get("no_metrics")):
        payload["no_metrics"] = excluded["no_metrics"]
    return _compact(payload)


def post_stats_payload(tool: str, body: dict, arguments: Optional[dict]) -> dict:
    """``get_post_stats`` → one post: its latest counts and its daily readings."""
    permalink = _post_link(body.get("url"))
    hidden = _views_hidden(body)
    totals = body.get("totals") if isinstance(body.get("totals"), dict) else {}
    post: dict = _compact({
        "text": _text(body.get("text")) or None,
        "text_truncated": True if body.get("text_truncated") is True else None,
        "posted_at": _str(body.get("posted_at"), 40),
        "permalink": permalink,
        "platform": _link_platform(permalink) or _str(body.get("platform"), 20),
        "metrics_as_of": _str(body.get("metrics_as_of"), 40),
    })
    if body.get("metrics_available") is False or not totals:
        post["metrics_available"] = False
    else:
        post.update(_counts(totals))
        rate = _num(totals.get("engagement_rate_pct"))
        if rate is not None:
            post["rate"] = rate
    if hidden:
        post.pop("views", None), post.pop("rate", None)
    payload: dict = {
        "v": PAYLOAD_VERSION,
        "widget": "performance",
        "kind": "post",
        "args": {},
        "account": faces.account_face(body, arguments),
        "post": post,
        "days": _int(body.get("days")),
        # The tool reads saved data only today (no block); a read that
        # carries one says its age the summary's way.
        "freshness": _freshness(body) or None,
    }
    if hidden:
        payload["views_available"] = False
    views = () if hidden else ("views",)
    daily = _daily(body.get("daily"), (*views, "likes", "replies", "reposts", "quotes", "engagement"))
    if daily:
        payload["daily"] = daily
    return _compact(payload)


#: tool name → payload builder (assembled into ``payloads.BUILDERS``).
BUILDERS: dict[str, Callable[[str, dict, Optional[dict]], dict]] = {
    "get_performance_summary": summary_payload,
    "get_post_stats": post_stats_payload,
}


__all__ = [
    "ACCOUNTS_KEYS",
    "ACCOUNT_ROW_KEYS",
    "BASELINE_KEYS",
    "BUILDERS",
    "POST_KEYS",
    "SUMMARY_KEYS",
    "TOP_ITEM_KEYS",
    "post_stats_payload",
    "summary_payload",
]
