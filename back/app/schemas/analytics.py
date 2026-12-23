"""``GET /api/analytics/overview`` — the ``/analytics`` page's one payload.

Built by ``services/analytics_overview.overview``. Every view number is
Optional with a null default: Bluesky has no views, and the service leaves
those keys out, so the page reads null — never a 0 that looks like a count.
``observed`` and ``account`` come from the daily metric history, which starts
at ``history_since`` (null before the first reading).
"""

from enum import Enum, IntEnum
from typing import Optional

from pydantic import BaseModel


class AnalyticsDays(IntEnum):
    """The periods the page offers back from today (``analytics_overview.OVERVIEW_DAYS``)."""

    week = 7
    month = 30
    quarter = 90
    year = 365


class AnalyticsDay(str, Enum):
    """The single days the page offers, on the user's calendar."""

    today = "today"
    yesterday = "yesterday"


class AnalyticsPeriod(BaseModel):
    since: str
    until: str
    tz: str


class AnalyticsTotals(BaseModel):
    items: int
    views: Optional[int] = None
    likes: int
    replies: int
    reposts: int
    quotes: int
    engagement: int


class AnalyticsAverages(BaseModel):
    views: Optional[float] = None
    engagement: Optional[float] = None
    engagement_rate_pct: Optional[float] = None


class AnalyticsPreviousTotals(BaseModel):
    items: int
    views: Optional[int] = None
    engagement: int


class AnalyticsChange(BaseModel):
    """Percent change against the period before (null: nothing to compare)."""

    items: Optional[float] = None
    views: Optional[float] = None
    engagement: Optional[float] = None
    engagement_rate: Optional[float] = None


class AnalyticsPrevious(BaseModel):
    totals: AnalyticsPreviousTotals
    change_pct: AnalyticsChange


class AnalyticsExcluded(BaseModel):
    no_metrics: int
    no_views: Optional[int] = None


class AnalyticsTopPost(BaseModel):
    id: str
    url: Optional[str] = None
    text: str
    text_truncated: bool = False
    posted_at: Optional[str] = None
    views: Optional[int] = None
    engagement: int
    engagement_rate_pct: Optional[float] = None
    media_type: Optional[str] = None
    metrics_as_of: Optional[str] = None


class AnalyticsBucket(BaseModel):
    items: int
    avg_views: Optional[float] = None
    avg_engagement: Optional[float] = None
    engagement_rate_pct: Optional[float] = None


class AnalyticsHour(AnalyticsBucket):
    """A local hour of the day (the user's timezone)."""

    hour: int


class AnalyticsFormat(AnalyticsBucket):
    media_type: str


class AnalyticsPostingDay(BaseModel):
    """Posts made on a local day and their latest counts."""

    date: str
    items: int
    views: Optional[int] = None
    engagement: int


class AnalyticsAccountDay(BaseModel):
    date: str
    followers: Optional[int] = None
    following: Optional[int] = None
    posts: Optional[int] = None


class AnalyticsAccount(BaseModel):
    """Follower readings over the period; start/end null before any, change
    null without two readings to compare. ``end_date``: the day ``end`` was read."""

    history_since: Optional[str] = None
    start: Optional[int] = None
    end: Optional[int] = None
    end_date: Optional[str] = None
    change: Optional[int] = None
    daily: list[AnalyticsAccountDay]


class AnalyticsGained(BaseModel):
    views: Optional[int] = None
    engagement: Optional[int] = None


class AnalyticsObservedDay(BaseModel):
    """A day Postory read the counts: what it saw, and what it added."""

    date: str
    posts: int
    views: Optional[int] = None
    engagement: Optional[int] = None
    views_gained: Optional[int] = None
    engagement_gained: Optional[int] = None


class AnalyticsObserved(BaseModel):
    history_since: Optional[str] = None
    history_incomplete: bool
    days_with_data: int
    gained: AnalyticsGained
    daily: list[AnalyticsObservedDay]


class AnalyticsOverview(BaseModel):
    connection_id: str
    platform: str
    views_available: bool
    #: How many days the period holds: 1 for ``day``.
    days: int
    day: Optional[AnalyticsDay] = None
    period: AnalyticsPeriod
    history_since: Optional[str] = None
    history_incomplete: bool
    totals: AnalyticsTotals
    averages: AnalyticsAverages
    previous: AnalyticsPrevious
    excluded: AnalyticsExcluded
    metrics_as_of: Optional[str] = None
    top_posts: list[AnalyticsTopPost]
    best_hour: Optional[AnalyticsHour] = None
    by_hour: list[AnalyticsHour]
    formats: list[AnalyticsFormat]
    daily: list[AnalyticsPostingDay]
    account: AnalyticsAccount
    observed: AnalyticsObserved
