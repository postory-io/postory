"""``get_performance_summary``'s work, off the event loop.

The numbers are ``services/x_data/performance.py``'s; this module resolves the
account and the user's clock, maps a bad period onto ``invalid_argument``, and
adds what every archive read carries — the ``freshness`` block — plus one note
when the counts are known to be low, and what the daily metric history says
over the period (``services/analytics_overview``): ``followers`` (start, end and
the day it was read, change; left out before any follower reading) and ``observed`` (the days
Postory read the counts, what each reading added, ``history_since``).

Several accounts, none named and no default: every one at once, short
(:func:`performance_accounts`): one ``accounts`` entry per
account with its totals, change and followers, the sums over them all and the
best posts of them all, never a full summary each. ``merged_archive`` says
which accounts; naming one by ``connection_id`` gives its full summary.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional
from uuid import UUID

from app.mcp import merged_archive
from app.mcp.archive_freshness import freshness_block
from app.mcp.auth import McpCaller
from app.mcp.common import invalid_argument
from app.mcp.scopes import SCOPE_IMPORT, label
from app.services.x_data import history_coverage, platform_metrics


def _parse(value: Optional[str]) -> Optional[datetime]:
    return datetime.fromisoformat(value) if value else None


def _note(body: dict, stream: str, has_import_scope: bool, rest: bool = False) -> Optional[str]:
    """What the model must say about the counts, or None when nothing.
    ``rest``: the caller is on ``/api/v1``, so the refresh is named by its
    route, not the MCP tool."""
    from app.services.x_data.execute import REFRESH_DAYS, REFRESH_MAX_POSTS

    parts = []
    as_of = body.get("metrics_as_of") or {}
    early = as_of.get("early_snapshots") or 0
    if early and _parse(as_of.get("early_oldest_posted_at")) is not None:
        start = "POST /api/v1/imports" if rest else "start_import"
        if not has_import_scope:
            where = (
                f"this API key lacks the '{label(SCOPE_IMPORT)}' permission, so it cannot refresh them"
                if rest else f"this app was not given '{label(SCOPE_IMPORT)}', so it cannot refresh them"
            )
        elif stream == "posts":
            where = (
                f"a refresh ({start}, 1 credit; 0 while the last one is under an hour old) "
                f"re-reads the counts of the posts of the last {REFRESH_DAYS} days, "
                f"{REFRESH_MAX_POSTS} at most"
            )
        else:
            where = "a refresh re-reads posts' counts only, not these"
        parts.append(
            f"{early} item(s) had their counts saved within 48 h of posting, so "
            f"their numbers are low; {where}."
        )
    no_metrics = (body.get("excluded") or {}).get("no_metrics") or 0
    if no_metrics:
        parts.append(
            f"{no_metrics} item(s) have no counts yet and are left out, not counted as zero."
        )
        if not (body.get("totals") or {}).get("items") and "previous" in body:
            parts.append(
                "No item in this period has counts yet, so there is no change to report: "
                "change_pct is null, not a fall."
            )
    return " ".join(parts) or None


def _thin_previous(body: dict, stream: str) -> Optional[str]:
    """Why ``change_pct`` is null against a previous period of under 3 items."""
    previous = body.get("previous")
    if not previous or not (body.get("totals") or {}).get("items"):
        return None
    from app.services.x_data.performance import thin_baseline

    items = (previous.get("totals") or {}).get("items") or 0
    # None before is no comparison at all, and needs no note.
    if not items or not thin_baseline(items):
        return None
    return (
        f"The previous period holds only {items} {stream}, too few to compare "
        "against, so there is no change to report; change_pct is null."
    )


def _uncovered_previous(body: dict, stream: str, held: Optional[datetime]) -> Optional[str]:
    """Null what the previous period cannot say when it starts before the held history.

    The rule is ``x_data/history_coverage`` (shared with ``/analytics``):
    ``held`` is where the stream's held history starts (``held_since``), and a
    previous period before it gets ``change_pct`` null. Here a period wholly
    before it also nulls its totals and averages (keys kept), so no 0 reads as
    a count, and the note says why. ``previous.held_since`` (the held history's
    first day, ``YYYY-MM-DD``) is the same fact for code — the card reads it,
    never the note; it is present only on an uncovered period.
    """
    previous = body.get("previous")
    found = history_coverage.null_uncovered_change(previous, held)
    if found is None:
        return None
    previous["held_since"] = held.date().isoformat()
    wholly = found == history_coverage.WHOLLY
    if wholly:
        for block in ("totals", "averages"):
            previous[block] = dict.fromkeys(previous[block])
    span = f"{previous['since'][:10]}–{previous['until'][:10]}"
    return (
        f"Postory holds {stream} only from {held.date().isoformat()}, so the "
        f"previous period ({span}) is not covered"
        f"{'' if wholly else ' fully'}: "
        + ("its totals are not the user's activity" if wholly
           else "its totals are only what is held")
        + " and there is no change to report; change_pct is null."
    )


def _followers_note(body: dict) -> Optional[str]:
    """Why ``followers.change`` is null: one reading is a count, not a change."""
    followers = body.get("followers")
    if not followers or followers["change"] is not None:
        return None
    return (
        f"Followers: {followers['end']} is the count read on {followers['end_date']}; there is "
        "no second reading to compare it with in this period, so the change is not known, not zero."
    )


def _platform_note(body: dict, platform: Optional[str], period) -> Optional[str]:
    """What the platform cannot count, said once (``x_data/platform_metrics``)."""
    if platform == "bluesky":
        return platform_metrics.BLUESKY_VIEWS_NOTE
    start = platform_metrics.measured_since(platform)
    if start is None:
        return None
    reach = period.previous.since if "previous" in body else period.since
    return platform_metrics.THREADS_EARLY_NOTE if reach < start else None


def _history(db, connection_id: UUID, period, stream: str, views: bool) -> dict:
    """``followers`` (when any count was read) and ``observed`` over ``period``."""
    from app.services import analytics_overview

    first, last = analytics_overview.window_days(period)
    out: dict = {}
    account = analytics_overview.account_window(db, connection_id, first, last)
    if account["start"] is not None:
        out["followers"] = {
            "start": account["start"],
            "end": account["end"],
            "end_date": account["end_date"],
            "change": account["change"],
            "daily": [
                {"date": d["date"], "followers": d["followers"]}
                for d in account["daily"] if d["followers"] is not None
            ],
        }
    out["observed"] = analytics_overview.observed_window(
        db, connection_id, first, last, stream=stream, views=views
    )
    return out


def _period(db, caller: McpCaller, days, since, until):
    from app.models.user import User
    from app.services.calendar_timezone import user_zone
    from app.services.plan_limits import plan_features
    from app.services.x_data import performance

    user = db.get(User, caller.user_id)
    tz, zone = user_zone(user)
    try:
        period = performance.resolve_period(tz, zone, days=days, since=since, until=until)
    except performance.PeriodError as exc:
        raise invalid_argument(str(exc))
    plan_features.require_up_to(user, "analytics_days", performance.reach_days(period))
    return period


def _summary(db, caller: McpCaller, connection, period, stream: str, compare_previous: bool) -> dict:
    """One account's whole summary over ``period``."""
    from app.services.x_data import performance

    platform = connection.platform
    body = performance.summarize(
        db, connection.id, period, stream=stream, compare_previous=compare_previous,
        measured_from=platform_metrics.measured_since(platform),
    )
    body.update(_history(db, connection.id, period, stream, platform != "bluesky"))
    has_import = SCOPE_IMPORT in caller.scopes
    body["freshness"] = freshness_block(
        db, connection, (stream,), has_import_scope=has_import
    )
    note = " ".join(
        n for n in (
            _platform_note(body, platform, period),
            _note(body, stream, has_import, rest=caller.transport == "rest"),
            _followers_note(body),
            _thin_previous(body, stream),
            _uncovered_previous(
                body, stream, history_coverage.held_since(db, connection, stream)
            ),
        ) if n
    )
    if platform == "bluesky":
        body = platform_metrics.strip_views(body)
        body["views_available"] = False
    if note:
        body["note"] = note
    return body


def performance_summary(
    caller: McpCaller,
    connection_id: UUID,
    stream: str,
    days: Optional[int],
    since: Optional[str],
    until: Optional[str],
    compare_previous: bool,
) -> dict:
    from app.database import SessionLocal
    from app.mcp.received_ops import scoped_connections

    db = SessionLocal()
    try:
        connection = scoped_connections(db, [connection_id])[0]
        return _summary(db, caller, connection, _period(db, caller, days, since, until), stream, compare_previous)
    finally:
        db.close()


#: The counts an ``accounts`` entry and the sums keep, and how many best posts.
ACCOUNT_COUNTS = ("items", "views", "likes", "replies", "reposts", "quotes", "engagement")
BEST_POSTS = 3
#: What the merged answer says beyond the accounts read.
DETAIL_NOTE = "For one account's full summary (best times, daily series, formats) call again with its connection_id."


def _account_line(connection, body: dict) -> dict:
    """One account of the merged answer: the numbers a comparison needs."""
    entry = merged_archive.account_entry(connection, body.get("freshness"))
    entry["totals"] = {k: body["totals"][k] for k in ACCOUNT_COUNTS if k in body["totals"]}
    rate = (body.get("averages") or {}).get("engagement_rate_pct")
    if rate is not None:
        entry["engagement_rate_pct"] = rate
    change = {k: v for k, v in ((body.get("previous") or {}).get("change_pct") or {}).items() if v is not None}
    if change:
        entry["change_pct"] = change
    followers = body.get("followers")
    if followers:
        entry["followers"] = {k: followers[k] for k in ("start", "end", "end_date", "change")}
    if body.get("views_available") is False:
        entry["views_available"] = False
    no_metrics = (body.get("excluded") or {}).get("no_metrics")
    if no_metrics:
        entry["no_metrics"] = no_metrics
    return entry


def performance_accounts(
    caller: McpCaller, ids: list, skipped: list, stream: str, days: Optional[int],
    since: Optional[str], until: Optional[str], compare_previous: bool,
) -> dict:
    """Every account's numbers over one period, short (module docstring)."""
    from app.database import SessionLocal
    from app.mcp.received_ops import scoped_connections

    db = SessionLocal()
    try:
        scoped = scoped_connections(db, ids)
        period = _period(db, caller, days, since, until)
        accounts, best = [], []
        for connection in scoped:
            body = _summary(db, caller, connection, period, stream, compare_previous)
            accounts.append(_account_line(connection, body))
            best.extend(merged_archive.stamp(body.get("top") or [], accounts[-1]))
        best.sort(key=lambda item: (item.get("engagement") or 0, item.get("views") or 0), reverse=True)
        out: dict = {
            "stream": stream,
            "period": body["period"],
            # A network with no views adds none: the sum is the others' views.
            "totals": {k: sum(a["totals"].get(k) or 0 for a in accounts) for k in ACCOUNT_COUNTS},
            "top": best[:BEST_POSTS],
        }
        no_metrics = sum(a.get("no_metrics") or 0 for a in accounts)
        merged_archive.finish(out, accounts, skipped, [], ranked="one entry per account")
        if no_metrics:
            out["excluded"] = {"no_metrics": no_metrics}
            out["accounts_note"] += (
                f" {no_metrics} item(s) have no counts yet (`no_metrics` by account) and are left out, not counted as zero."
            )
        out["accounts_note"] += " " + DETAIL_NOTE
        return out
    finally:
        db.close()


__all__ = ["performance_accounts", "performance_summary"]
