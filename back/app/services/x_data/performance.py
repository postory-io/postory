"""How one X account's posts (or replies) performed over a period — SQL only.

The archive is the source: ``x_imported_posts`` / ``x_imported_replies`` hold
the counts each row carried when it was last saved. Nothing here calls X and
nothing loads the archive into Python — five aggregate statements and one
six-row ``SELECT`` for the top and bottom items, whatever the archive's size.

Definitions:

* **engagement** = likes + replies + reposts + quotes — the same sum
  ``list_posts(sort="engagement")`` ranks by, and NOT a
  reply-weighted score;
* **engagement rate** = engagement / views, over the items with views > 0
  only — a ratio of sums, so one viral post weighs what its views say;
* **the period is the user's calendar** (``calendar_timezone.user_zone``):
  weekdays, hours and days are local, and ``days=30`` starts at local midnight
  29 days ago.

A placeholder (``placeholders.upgradable_clause`` — a provisional row Postory
just published, or a legacy stub) carries zeros that mean "unknown", so it is
counted in ``excluded.no_metrics`` and in nothing else.

Each count is a snapshot as of the row's ``metrics_as_of``
(``x_import_items.metrics_as_of``); a row saved within 48 hours of being posted
undercounts, and ``early_snapshots`` says how many there are — counting only
posts that are now OLDER than 48 hours. A younger post's counts are still
moving whenever they are read, so a refresh cannot make them final, and
counting it would have offered a paid refresh forever (a refreshed young row
re-dates to now, which is still inside its first 48 hours).
``early_oldest_posted_at`` is the oldest such post, which is how far back a
refresh has to reach.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import Date, and_, cast, extract, func, not_, select, text
from sqlalchemy.orm import Session

from app.models.x_import import XImportRun

from .classify import MODELS
from .placeholders import snowflake_permalink, upgradable_clause
from .platform_metrics import platforms_of

#: Shortest and longest period, in days: 92 is the longest three calendar
#: months ("the last 3 months" as dates was refused at 90; ChatGPT).
MIN_DAYS, MAX_DAYS = 1, 366
#: Items a weekday or an hour needs before it can be called "best".
MIN_BUCKET = 3
#: How many best and worst items the summary names.
TOP_N = 3
#: Characters of an item's text the summary carries.
TEXT_CAP = 140
#: A count saved sooner than this after posting is still growing.
EARLY_SNAPSHOT = timedelta(hours=48)
#: What ``previous.change_pct`` compares.
CHANGE_KEYS = ("items", "views", "engagement", "engagement_rate")
#: A previous period with fewer items than this is no baseline: 2 posts against
#: 19 reads "+850%" (visible on /analytics), so its
#: ``change_pct`` is null — beside the coverage rule (``history_coverage``).
MIN_BASELINE_ITEMS = 3

WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


class PeriodError(ValueError):
    """The requested period is not one this summary answers."""


@dataclass(frozen=True)
class Period:
    since: datetime
    until: datetime
    tz: str
    zone: ZoneInfo

    @property
    def previous(self) -> "Period":
        span = self.until - self.since
        day = self.since.astimezone(self.zone).date()
        if self.until.astimezone(self.zone).date() == day:  # today so far: yesterday by the same hour
            since = _local_midnight(day - timedelta(days=1), self.zone)
            return Period(since, since + span, self.tz, self.zone)
        return Period(self.since - span, self.since, self.tz, self.zone)


def _local_midnight(day: date, zone: ZoneInfo) -> datetime:
    return datetime.combine(day, time.min, tzinfo=zone).astimezone(timezone.utc)


def days_since(zone: ZoneInfo, days: int, now: datetime) -> datetime:
    """Where ``days=N`` starts: local midnight on ``zone`` of the day N-1 days
    before today, so the period is today plus the N-1 days before it. Every
    ``days`` read shares this one start: this summary, the web app's
    Analytics and the AI-app / ``/api/v1`` reads (``mcp/common.parse_period``;
    they read the last N*24 hours before)."""
    today = now.astimezone(zone).date()
    return _local_midnight(today - timedelta(days=days - 1), zone)


def reach_days(period: Period, now: Optional[datetime] = None) -> int:
    """How many local days back the period starts, today counted."""
    today = (now or datetime.now(timezone.utc)).astimezone(period.zone).date()
    return (today - period.since.astimezone(period.zone).date()).days + 1


def resolve_period(
    tz: str,
    zone: ZoneInfo,
    *,
    days: Optional[int],
    since: Optional[str],
    until: Optional[str],
    now: Optional[datetime] = None,
) -> Period:
    """``days`` back from now, or ``since``..``until`` as inclusive local dates.

    ``days=30`` is today plus the 29 local days before it, ``days=1`` today so far. ``since`` alone runs
    to now. Raises :class:`PeriodError` with a message fit for the user.
    """
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(zone).date()
    if days is not None and (since is not None or until is not None):
        raise PeriodError("Pass either days or since/until, not both.")
    if days is not None:
        if isinstance(days, bool) or not isinstance(days, int) or not MIN_DAYS <= days <= MAX_DAYS:
            raise PeriodError(f"days must be an integer from {MIN_DAYS} to {MAX_DAYS}.")
        return Period(days_since(zone, days, now), now, tz, zone)
    if since is None:
        if until is not None:
            raise PeriodError("until needs since.")
        return resolve_period(tz, zone, days=30, since=None, until=None, now=now)
    try:
        first = date.fromisoformat(since)
        last = date.fromisoformat(until) if until is not None else today
    except (TypeError, ValueError):
        raise PeriodError("since/until must be ISO dates like 2026-09-01.")
    if last < first:
        raise PeriodError("since must be on or before until.")
    if (last - first).days + 1 > MAX_DAYS:
        raise PeriodError(f"A period can span at most {MAX_DAYS} days.")
    end = min(_local_midnight(last + timedelta(days=1), zone), now)
    return Period(_local_midnight(first, zone), end, tz, zone)


def engagement_of(model):
    """SQL: likes + replies + reposts + quotes."""
    return model.likes + model.replies + model.reposts + model.quotes


def _rate(engagement: int, views: int) -> Optional[float]:
    return round(100.0 * engagement / views, 2) if views else None


def _avg(total: int, items: int) -> Optional[float]:
    return round(total / items, 1) if items else None


def thin_baseline(items) -> bool:
    """Whether a previous period's item count is too small to compare against."""
    return (items or 0) < MIN_BASELINE_ITEMS


def _change(now_value, before_value) -> Optional[float]:
    if now_value is None or not before_value:
        return None
    return round(100.0 * (now_value - before_value) / before_value, 1)


def _iso(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).isoformat()


def _measured(model, measured_from: Optional[datetime]):
    """Rows whose counts are real: no placeholder, and (Threads) a post on or
    after the first day its platform gives counts for
    (``platform_metrics.measured_since``) — earlier rows hold zeros that mean
    "not available", never "nobody engaged"."""
    clause = not_(upgradable_clause(model))
    if measured_from is None:
        return clause
    return and_(clause, model.posted_at >= measured_from)


def _in_period(model, connection_id: UUID, period: Period) -> list:
    return [
        model.social_connection_id == connection_id,
        model.posted_at >= period.since,
        model.posted_at < period.until,
    ]


def _totals(
    db: Session, model, connection_id: UUID, period: Period, now: datetime,
    measured_from: Optional[datetime] = None,
) -> dict:
    """Totals, averages, exclusions and the ``metrics_as_of`` range: one row."""
    measured = _measured(model, measured_from)
    viewed = and_(measured, model.views > 0)
    eng = engagement_of(model)
    as_of = func.greatest(
        model.created_at, func.coalesce(XImportRun.started_at, model.created_at)
    )
    # Saved inside the first 48 h AND past them now: a refresh would change it.
    early = and_(
        measured,
        as_of < model.posted_at + EARLY_SNAPSHOT,
        model.posted_at <= now - EARLY_SNAPSHOT,
    )
    row = db.execute(
        select(
            func.count(model.id).filter(measured),
            func.coalesce(func.sum(model.views).filter(measured), 0),
            func.coalesce(func.sum(model.likes).filter(measured), 0),
            func.coalesce(func.sum(model.replies).filter(measured), 0),
            func.coalesce(func.sum(model.reposts).filter(measured), 0),
            func.coalesce(func.sum(model.quotes).filter(measured), 0),
            func.coalesce(func.sum(eng).filter(viewed), 0),
            func.count(model.id).filter(not_(measured)),
            func.count(model.id).filter(and_(measured, model.views == 0)),
            func.min(as_of).filter(measured),
            func.max(as_of).filter(measured),
            func.count(model.id).filter(early),
            func.min(model.posted_at).filter(early),
        )
        .select_from(model)
        .outerjoin(XImportRun, XImportRun.id == model.import_run_id)
        .where(*_in_period(model, connection_id, period))
    ).one()
    (items, views, likes, replies, reposts, quotes, eng_viewed,
     no_metrics, no_views, oldest, newest, early_count, early_oldest) = row
    engagement = likes + replies + reposts + quotes
    return {
        "totals": {
            "items": items, "views": views, "likes": likes, "replies": replies,
            "reposts": reposts, "quotes": quotes, "engagement": engagement,
        },
        "averages": {
            "views": _avg(views, items),
            "engagement": _avg(engagement, items),
            "engagement_rate_pct": _rate(eng_viewed, views),
        },
        "excluded": {"no_metrics": no_metrics, "no_views": no_views},
        "metrics_as_of": {
            "oldest": _iso(oldest), "newest": _iso(newest), "early_snapshots": early_count,
            "early_oldest_posted_at": _iso(early_oldest),
        },
    }


def _bucket(items: int, views: int, eng: int, eng_viewed: int) -> dict:
    return {
        "items": items,
        "avg_views": _avg(views, items),
        "avg_engagement": _avg(eng, items),
        "engagement_rate_pct": _rate(eng_viewed, views),
    }


def _best(rows: list[dict]) -> Optional[dict]:
    """The bucket with enough items ranked by average engagement, then average
    views (an engagement tie, e.g. all 0, goes to the bucket people saw more),
    then items. ``None`` counts as 0, so Bluesky (no views) ranks by engagement
    then items. When no eligible bucket has any engagement or any views there
    is no best: ``None``."""
    eligible = [r for r in rows if r["items"] >= MIN_BUCKET]
    if not any((r["avg_engagement"] or 0) > 0 or (r["avg_views"] or 0) > 0 for r in eligible):
        return None
    return max(
        eligible,
        key=lambda r: (r["avg_engagement"] or 0, r["avg_views"] or 0, r["items"]),
    )


def _grouped(
    db: Session, model, connection_id: UUID, period: Period, *keys,
    measured_from: Optional[datetime] = None,
) -> list:
    """``(*keys, items, views, engagement, engagement_over_viewed)`` per group,
    grouped by position so the timezone parameter never has to match itself."""
    measured = _measured(model, measured_from)
    eng = engagement_of(model)
    positions = [text(str(i + 1)) for i in range(len(keys))]
    return db.execute(
        select(
            *keys,
            func.count(model.id),
            func.coalesce(func.sum(model.views), 0),
            func.coalesce(func.sum(eng), 0),
            func.coalesce(func.sum(eng).filter(model.views > 0), 0),
        )
        .where(*_in_period(model, connection_id, period), measured)
        .group_by(*positions)
        .order_by(*positions)
    ).all()


def _timing(
    db: Session, model, connection_id: UUID, period: Period,
    measured_from: Optional[datetime] = None,
) -> dict:
    local = func.timezone(period.tz, model.posted_at)
    rows = _grouped(
        db, model, connection_id, period,
        extract("isodow", local), extract("hour", local), measured_from=measured_from,
    )
    days: dict[int, list[int]] = {}
    hours: dict[int, list[int]] = {}
    for dow, hour, *counts in rows:
        for store, key in ((days, int(dow)), (hours, int(hour))):
            acc = store.setdefault(key, [0, 0, 0, 0])
            for i, value in enumerate(counts):
                acc[i] += int(value)
    by_weekday = [{"weekday": WEEKDAYS[d - 1], **_bucket(*days[d])} for d in sorted(days)]
    by_hour = [{"hour": h, **_bucket(*hours[h])} for h in sorted(hours)]
    return {
        "best_weekday": _best(by_weekday),
        "best_hour": _best(by_hour),
        "by_weekday": by_weekday,
        "by_hour": by_hour,
    }


def hour_scores(
    db: Session, connection_id: UUID, period: Period, *, stream: str = "posts",
    measured_from: Optional[datetime] = None,
) -> dict[int, float]:
    """``{local hour: average engagement}`` for hours with :data:`MIN_BUCKET`
    items or more — what ``get_posting_slots`` ranks free slots by."""
    return hour_profile(
        db, connection_id, period, stream=stream, measured_from=measured_from
    )[0]


def hour_profile(
    db: Session, connection_id: UUID, period: Period, *, stream: str = "posts",
    measured_from: Optional[datetime] = None,
) -> tuple[dict[int, float], Optional[float]]:
    """``(hour_scores, baseline)`` — the scores plus the average engagement of
    every measured item in the period (``None`` with none), so a caller can say
    how far a best hour sits above the account's usual post."""
    model = MODELS[stream]
    by_hour = _timing(db, model, connection_id, period, measured_from)["by_hour"]
    scores = {
        row["hour"]: row["avg_engagement"] or 0.0
        for row in by_hour
        if row["items"] >= MIN_BUCKET
    }
    items = sum(row["items"] for row in by_hour)
    total = sum((row["avg_engagement"] or 0.0) * row["items"] for row in by_hour)
    return scores, (total / items if items else None)


def _media(db: Session, model, connection_id: UUID, period: Period, measured_from=None) -> dict:
    rows = _grouped(
        db, model, connection_id, period, model.media_type, measured_from=measured_from
    )
    return {media: _bucket(*map(int, counts)) for media, *counts in rows}


def _daily(db: Session, model, connection_id: UUID, period: Period, measured_from=None) -> list[dict]:
    day = cast(func.timezone(period.tz, model.posted_at), Date)
    rows = _grouped(db, model, connection_id, period, day, measured_from=measured_from)
    return [
        {"date": d.isoformat(), "items": int(n), "views": int(v), "engagement": int(e)}
        for d, n, v, e, _viewed in rows
    ]


def _ranked(
    db: Session, model, connection_id: UUID, period: Period, n: int, measured_from=None
) -> tuple:
    """``(top, bottom)`` items by engagement, then views, then recency; bottom
    never repeats top. An engagement tie (on a small account mostly 0) goes to
    the post people saw more, not the newest one; views sort NULLS LAST both
    ways (an unmeasured row is neither best nor worst). Bluesky keeps 0 views,
    so it ranks by engagement, then recency."""
    from app.services.x_import_items import metrics_as_of

    measured = _measured(model, measured_from)
    eng = engagement_of(model)
    base = select(model).where(*_in_period(model, connection_id, period), measured)
    top = db.execute(
        base.order_by(eng.desc(), model.views.desc().nulls_last(), model.posted_at.desc()).limit(n)
    ).scalars().all()
    taken = [row.id for row in top]
    bottom_q = base.order_by(
        eng.asc(), model.views.asc().nulls_last(), model.posted_at.desc()
    ).limit(n)
    if taken:
        bottom_q = bottom_q.where(model.id.notin_(taken))
    bottom = db.execute(bottom_q).scalars().all()
    as_of = metrics_as_of(db, [*top, *bottom])
    # A row with no permalink gets an x.com link only on X: a Threads media id
    # is all digits too, and its x.com link would 404.
    unlinked = any(not row.permalink for row in (*top, *bottom))
    on_x = not unlinked or platforms_of(db, [connection_id]).get(connection_id) in (None, "x")

    def item(row) -> dict:
        engagement = row.likes + row.replies + row.reposts + row.quotes
        body = (row.text or "").strip()
        out = {
            "id": row.platform_post_id,
            "url": row.permalink or (snowflake_permalink(row.platform_post_id) if on_x else None),
            "text": body[:TEXT_CAP],
            "posted_at": _iso(row.posted_at),
            "views": row.views,
            "engagement": engagement,
            "engagement_rate_pct": _rate(engagement, row.views),
            "media_type": row.media_type,
            "metrics_as_of": _iso(as_of.get(row.id)),
        }
        if len(body) > TEXT_CAP:
            out["text_truncated"] = True
        return out

    return [item(r) for r in top], [item(r) for r in bottom]


def summarize(
    db: Session,
    connection_id: UUID,
    period: Period,
    *,
    stream: str = "posts",
    compare_previous: bool = True,
    now: Optional[datetime] = None,
    measured_from: Optional[datetime] = None,
) -> dict:
    """The whole summary for one account, one stream, one period.

    ``measured_from`` (``platform_metrics.measured_since``): rows posted before
    it hold no counts and are excluded like placeholders (Threads)."""
    now = now or datetime.now(timezone.utc)
    model = MODELS[stream]
    out: dict = {
        "stream": stream,
        "period": {"since": _iso(period.since), "until": _iso(period.until), "tz": period.tz},
    }
    current = _totals(db, model, connection_id, period, now, measured_from)
    out.update(current)
    if compare_previous:
        prev = _totals(db, model, connection_id, period.previous, now, measured_from)
        # Nothing measured yet, only items still waiting for counts: a change
        # would read "-100%" for posts that exist, so there is none. Nor is
        # there one against a thin baseline (MIN_BASELINE_ITEMS).
        unmeasured = (
            (not current["totals"]["items"] and current["excluded"]["no_metrics"])
            or thin_baseline(prev["totals"]["items"])
        )
        out["previous"] = {
            "since": _iso(period.previous.since),
            "until": _iso(period.previous.until),
            "totals": {k: prev["totals"][k] for k in ("items", "views", "engagement")},
            "averages": prev["averages"],
            "change_pct": dict.fromkeys(CHANGE_KEYS) if unmeasured else {
                "items": _change(current["totals"]["items"], prev["totals"]["items"]),
                "views": _change(current["totals"]["views"], prev["totals"]["views"]),
                "engagement": _change(
                    current["totals"]["engagement"], prev["totals"]["engagement"]
                ),
                "engagement_rate": _change(
                    current["averages"]["engagement_rate_pct"],
                    prev["averages"]["engagement_rate_pct"],
                ),
            },
        }
    if not current["totals"]["items"]:
        return out
    m = measured_from
    out["top"], out["bottom"] = _ranked(db, model, connection_id, period, TOP_N, m)
    out.update(_timing(db, model, connection_id, period, m))
    out["by_media_type"] = _media(db, model, connection_id, period, m)
    out["daily"] = _daily(db, model, connection_id, period, m)
    return out


__all__ = [
    "MAX_DAYS",
    "MIN_BASELINE_ITEMS",
    "MIN_BUCKET",
    "MIN_DAYS",
    "Period",
    "PeriodError",
    "days_since",
    "engagement_of",
    "hour_profile",
    "hour_scores",
    "resolve_period",
    "summarize",
    "thin_baseline",
]
