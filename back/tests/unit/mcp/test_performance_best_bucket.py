"""``get_performance_summary``'s best weekday / hour.

Buckets with enough posts rank by average engagement, then average views, then
posts; with no engagement and no views anywhere there is no best. Proven on a
real call where every post had 0 engagement and the bucket with more posts but
fewer views was named best.
"""

from __future__ import annotations

from app.services.x_data.performance import _best


def _row(key: str, items: int, avg_views, avg_engagement) -> dict:
    return {"key": key, "items": items, "avg_views": avg_views,
            "avg_engagement": avg_engagement, "engagement_rate_pct": None}


def test_engagement_tie_goes_to_the_bucket_with_more_views():
    days = [_row("Sat", 5, 2.6, 0.0), _row("Fri", 3, 4.0, 0.0)]
    hours = [_row("15", 5, 2.6, 0.0), _row("22", 3, 4.0, 0.0)]
    assert _best(days)["key"] == "Fri"
    assert _best(hours)["key"] == "22"


def test_engagement_still_decides_over_views():
    rows = [_row("Mon", 3, 100.0, 1.0), _row("Tue", 3, 5.0, 2.0)]
    assert _best(rows)["key"] == "Tue"


def test_no_engagement_and_no_views_means_no_best():
    rows = [_row("Mon", 5, 0.0, 0.0), _row("Tue", 3, None, None)]
    assert _best(rows) is None


def test_thin_buckets_are_not_eligible():
    rows = [_row("Mon", 2, 50.0, 9.0), _row("Tue", 3, 1.0, 0.0)]
    assert _best(rows)["key"] == "Tue"
    assert _best([_row("Mon", 2, 50.0, 9.0)]) is None


def test_bluesky_without_views_ranks_by_engagement_then_items():
    rows = [_row("Mon", 3, None, 1.5), _row("Tue", 6, None, 1.5), _row("Wed", 4, None, 0.5)]
    assert _best(rows)["key"] == "Tue"
