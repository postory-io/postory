"""Reads over the daily metric history, and the ``/analytics`` page's overview.

The history (``models/metric_day.py``, written only by ``x_data/metric_days``)
is sparse: a row exists for each day a number was actually read. These readers
never invent a day — a series lists the days with data — and carry a value
forward only where a window's start needs one (the follower count the window
opened with). Dates are the observation's UTC day.

What is computed here and nowhere else:

* **an account window** — followers/following/posts per observed day, and the
  follower change over the window (start = the last reading before its first
  day, else its first reading inside it; end = its last reading). A change
  needs two readings, one of them inside the window: a count carried forward
  is the last known one, never a measured "no change";
* **observed growth** — per post, what each reading added since that post's
  previous reading (``LAG`` over the post's days), summed per day. The archive
  keeps only the latest counts, so this is the only "real change" there is;
* **one post's days** — its counts on each observed day.

Engagement is ``performance.engagement_of`` (likes + replies + reposts +
quotes), the one formula. Bluesky has no views: the view keys are left out
(the web schema answers them null, never 0; the MCP omits them).

:func:`overview` is the page's whole read: ``performance.summarize`` for the
period (totals, change, top posts, hours, formats), plus the account window
and the observed growth. Its change is null when the previous period starts
before the held history (``x_data/history_coverage``, the MCP summary's rule). Nothing here calls a provider or writes a row.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.metric_day import AccountMetricDay, PostMetricDay
from app.services.x_data import history_coverage, metric_days, performance, platform_metrics

#: The periods the page offers.
OVERVIEW_DAYS = (7, 30, 90, 365)


def _iso(value: Optional[date]) -> Optional[str]:
    return value.isoformat() if value is not None else None


def _int(value) -> Optional[int]:
    return int(value) if value is not None else None


def window_days(period: performance.Period) -> tuple[date, date]:
    """A summary period as the first and last calendar day it covers (local)."""
    first = period.since.astimezone(period.zone).date()
    last = (period.until - timedelta(microseconds=1)).astimezone(period.zone).date()
    return first, max(first, last)


# --------------------------------------------------------------------------- #
# Account days
# --------------------------------------------------------------------------- #
def account_window(db: Session, connection_id: UUID, first: date, last: date) -> dict:
    """The account's readings from ``first`` to ``last`` and the follower change.

    ``{history_since, start, end, end_date, change, daily[{date, followers,
    following, posts}]}`` — ``start``/``end`` None when no follower count was
    read by ``last``; ``end_date`` is the day ``end`` was read, before
    ``first`` when nothing was read inside; ``change`` None without two
    readings to compare; ``daily`` holds only days with a reading.
    """
    t = AccountMetricDay
    rows = db.execute(
        select(t.day, t.followers_count, t.following_count, t.posts_count)
        .where(t.social_connection_id == connection_id, t.day <= last)
        .order_by(t.day)
    ).all()
    before = [r for r in rows if r.day < first and r.followers_count is not None]
    inside = [r for r in rows if r.day >= first]
    counted = [r for r in inside if r.followers_count is not None]
    start = before[-1] if before else (counted[0] if counted else None)
    end = counted[-1] if counted else start
    compared = end is not None and end is not start
    return {
        "history_since": _iso(rows[0].day) if rows else None,
        "start": start.followers_count if start is not None else None,
        "end": end.followers_count if end is not None else None,
        "end_date": _iso(end.day) if end is not None else None,
        "change": end.followers_count - start.followers_count if compared else None,
        "daily": [
            {
                "date": r.day.isoformat(),
                "followers": r.followers_count,
                "following": r.following_count,
                "posts": r.posts_count,
            }
            for r in inside
        ],
    }


# --------------------------------------------------------------------------- #
# Post days
# --------------------------------------------------------------------------- #
def observed_window(
    db: Session,
    connection_id: UUID,
    first: date,
    last: date,
    *,
    stream: str = "posts",
    views: bool = True,
) -> dict:
    """What the readings from ``first`` to ``last`` saw, and what they added.

    ``{history_since, history_incomplete, days_with_data, gained{views,
    engagement}, daily[{date, posts, views, engagement, views_gained,
    engagement_gained}]}``. ``posts`` is how many posts were read that day,
    ``views``/``engagement`` their counts then, ``*_gained`` what those
    readings added since each post's previous one (a post's first reading
    adds nothing: there is nothing to compare it with). ``views=False``
    (Bluesky) leaves every view key out.
    """
    t = PostMetricDay
    eng = performance.engagement_of(t)
    by_post = {"partition_by": t.platform_post_id, "order_by": t.day}
    days = (
        select(
            t.day.label("day"),
            t.views.label("views"),
            eng.label("engagement"),
            (t.views - func.lag(t.views).over(**by_post)).label("views_gained"),
            (eng - func.lag(eng).over(**by_post)).label("engagement_gained"),
        )
        .where(t.social_connection_id == connection_id, t.stream == stream, t.day <= last)
        .subquery()
    )
    rows = db.execute(
        select(
            days.c.day,
            func.count(),
            func.sum(days.c.views),
            func.sum(days.c.engagement),
            func.sum(days.c.views_gained),
            func.sum(days.c.engagement_gained),
        )
        .where(days.c.day >= first)
        .group_by(days.c.day)
        .order_by(days.c.day)
    ).all()
    since = metric_days.history_since(db, connection_id)
    daily = []
    for day, posts, day_views, day_eng, views_gained, eng_gained in rows:
        entry = {
            "date": day.isoformat(),
            "posts": int(posts),
            "engagement": _int(day_eng),
            "engagement_gained": _int(eng_gained),
        }
        if views:
            entry["views"] = _int(day_views)
            entry["views_gained"] = _int(views_gained)
        daily.append(entry)
    gained = {
        "engagement": sum(d["engagement_gained"] or 0 for d in daily) if daily else None,
    }
    if views:
        gained["views"] = sum(d["views_gained"] or 0 for d in daily) if daily else None
    return {
        "history_since": _iso(since),
        "history_incomplete": since is None or since > first,
        "days_with_data": len(daily),
        "gained": gained,
        "daily": daily,
    }


def post_days(
    db: Session,
    connection_id: UUID,
    stream: str,
    platform_post_id: str,
    first: date,
    *,
    views: bool = True,
) -> list[dict]:
    """One post's counts on each day it was read, from ``first``, oldest first."""
    t = PostMetricDay
    rows = db.execute(
        select(t.day, t.likes, t.reposts, t.replies, t.quotes, t.views,
               performance.engagement_of(t))
        .where(
            t.social_connection_id == connection_id,
            t.stream == stream,
            t.platform_post_id == platform_post_id,
            t.day >= first,
        )
        .order_by(t.day)
    ).all()
    out = []
    for day, likes, reposts, replies, quotes, day_views, engagement in rows:
        entry = {
            "date": day.isoformat(),
            "likes": likes,
            "reposts": reposts,
            "replies": replies,
            "quotes": quotes,
            "engagement": engagement,
        }
        if views:
            entry["views"] = day_views
        out.append(entry)
    return out


# --------------------------------------------------------------------------- #
# The page
# --------------------------------------------------------------------------- #
def _one_day(tz: str, zone, day: str, now: datetime) -> performance.Period:
    """``today`` (so far) or ``yesterday`` on the user's calendar."""
    if day not in ("today", "yesterday"):
        raise ValueError("day must be today or yesterday")
    date_ = now.astimezone(zone).date() - timedelta(days=day == "yesterday")
    return performance.resolve_period(tz, zone, days=None, since=date_.isoformat(), until=date_.isoformat(), now=now)


def overview(
    db: Session, connection, user, days: int, *, day: Optional[str] = None, now: Optional[datetime] = None,
) -> dict:
    """Everything ``/analytics`` shows for one account over ``days`` (:data:`OVERVIEW_DAYS`),
    or over one ``day`` (``today``, ``yesterday``) in their place.

    Totals, change, top posts, hours and formats are ``performance.summarize``
    over posts made in the period (the user's calendar); ``account`` and
    ``observed`` are the history readers above. Bluesky: every view number
    is left out, which the response schema answers null.
    """
    from app.services.calendar_timezone import user_zone

    if days not in OVERVIEW_DAYS:
        raise ValueError(f"days must be one of {OVERVIEW_DAYS}")
    now = now or datetime.now(timezone.utc)
    platform = connection.platform
    views = platform not in platform_metrics.NO_VIEW_PLATFORMS
    tz, zone = user_zone(user)
    if day is not None:
        days, period = 1, _one_day(tz, zone, day, now)
    else:
        period = performance.resolve_period(tz, zone, days=days, since=None, until=None, now=now)
    summary = performance.summarize(
        db, connection.id, period, stream="posts", compare_previous=True, now=now,
        measured_from=platform_metrics.measured_since(platform),
    )
    first, last = window_days(period)
    observed = observed_window(db, connection.id, first, last, views=views)
    previous = summary["previous"]
    # A previous period before the held history is no baseline: no change to show.
    history_coverage.null_uncovered_change(
        previous, history_coverage.held_since(db, connection, "posts")
    )
    body = {
        "connection_id": str(connection.id),
        "platform": platform,
        "views_available": views,
        "days": days,
        "day": day,
        "period": summary["period"],
        "history_since": observed["history_since"],
        "history_incomplete": observed["history_incomplete"],
        "totals": summary["totals"],
        "averages": summary["averages"],
        "previous": {"totals": previous["totals"], "change_pct": previous["change_pct"]},
        "excluded": summary["excluded"],
        "metrics_as_of": summary["metrics_as_of"]["newest"],
        "top_posts": summary.get("top", []),
        "best_hour": summary.get("best_hour"),
        "by_hour": summary.get("by_hour", []),
        "formats": [
            {"media_type": media, **bucket}
            for media, bucket in (summary.get("by_media_type") or {}).items()
        ],
        "daily": summary.get("daily", []),
        "account": account_window(db, connection.id, first, last),
        "observed": observed,
    }
    return body if views else platform_metrics.strip_views(body)


__all__ = [
    "OVERVIEW_DAYS",
    "account_window",
    "observed_window",
    "overview",
    "post_days",
    "window_days",
]
