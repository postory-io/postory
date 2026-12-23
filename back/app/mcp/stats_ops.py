"""``get_post_stats``'s work, off the event loop: one post's latest counts and its days.

The post is named one of two ways:

* ``post_id`` — a Postory post (or one of its deliveries: a
  ``scheduled_post_id`` or a publish ``task_id``). Its account is the one the
  delivery went to; a post sent to several accounts needs ``connection_id``,
  and without it the answer is ``account_choice_required`` over THOSE accounts
  (``accounts.account_choice``). The delivery's ``platform_post_id`` (part 1 of
  a thread) is the post on the platform;
* ``platform_post_id`` — an id or a link (``post_refs``), on the named account,
  else the one account whose archive holds that post (``_holder``), else the one
  ``accounts._one_account`` resolves, narrowed to the link's platform.

The latest counts are the archive row's (``x_imported_posts``, else
``x_imported_replies``); ``daily`` is ``post_metric_days``
(``services/analytics_overview.post_days``). Saved data only: nothing here
calls a platform or writes a row.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

from sqlalchemy import or_, select

from app.mcp import identity, networks, post_refs
from app.mcp.accounts import (
    ARCHIVE_PLATFORMS,
    _one_account,
    account_choice,
    connections_for,
    platform_name,
)
from app.mcp.auth import McpCaller
from app.mcp.common import invalid_argument
from app.mcp.errors import McpFailure
from app.services.x_import_mcp import owned_connections

#: Characters of the post's text the answer carries.
TEXT_CAP = 140
#: ``days`` bounds: the history keeps a post's days for 180 days.
DAYS_MIN, DAYS_MAX, DAYS_DEFAULT = 1, 180, 30


def _delivered(db, caller: McpCaller, post_id: UUID) -> dict:
    """``{connection_id: platform_post_id}`` for every delivery of ``post_id``
    (the post's own id or a delivery's) that reached the platform."""
    from app.models.publish_task import PublishTask
    from app.models.scheduled_post import ScheduledPost

    out: dict = {}
    for model in (ScheduledPost, PublishTask):
        rows = db.execute(
            select(model.social_connection_id, model.platform_post_id).where(
                model.user_id == caller.user_id,
                or_(model.post_id == post_id, model.id == post_id),
                model.platform_post_id.isnot(None),
                model.social_connection_id.isnot(None),
            )
        ).all()
        for connection_id, platform_post_id in rows:
            out.setdefault(connection_id, platform_post_id)
    return out


def _undelivered(db, caller: McpCaller, post_id: UUID):
    """``(delivery id, status)`` of the caller's latest delivery of ``post_id``
    (the post's own id or a delivery's) that has no platform id, or None.
    The caller's own rows only: no answer about anyone else's id."""
    from app.models.publish_task import PublishTask
    from app.models.scheduled_post import ScheduledPost

    latest = None
    for model in (ScheduledPost, PublishTask):
        row = db.execute(
            select(model.id, model.status, model.created_at)
            .where(
                model.user_id == caller.user_id,
                or_(model.post_id == post_id, model.id == post_id),
                model.platform_post_id.is_(None),
            )
            .order_by(model.created_at.desc())
            .limit(1)
        ).first()
        if row is not None and (latest is None or row.created_at > latest.created_at):
            latest = row
    return (latest.id, latest.status) if latest is not None else None


def _by_post(db, caller: McpCaller, post_id: UUID, connection_id: Optional[UUID]):
    """The account and platform id a Postory post was delivered as."""
    delivered = _delivered(db, caller, post_id)
    accounts = [
        c for c in owned_connections(db, caller.user_id)
        if c.id in delivered and c.platform in ARCHIVE_PLATFORMS
    ]
    if connection_id is not None:
        accounts = [c for c in accounts if c.id == connection_id]
    if not accounts and not delivered:
        pending = _undelivered(db, caller, post_id)
        if pending is not None:
            # The post exists and has a delivery that has not landed (still
            # running, queued or failed): say so and name that delivery, not
            # "not published" alone (a publish may still be retrying).
            delivery_id, status = pending
            raise McpFailure(
                f"That post is not on the platform yet: its latest delivery is {status}.",
                code="not_found",
                hint="Read that delivery with get_publish_status (task_id): it says whether it is "
                "still running, queued or failed and why. Stats exist only once it is published; "
                "do not publish it again while it is still running.",
                hint_id="stats_post_undelivered",
                task_id=str(delivery_id),
                delivery_status=status,
            )
    if not accounts:
        raise McpFailure(
            "That post has not been published to "
            + ("that account." if connection_id is not None
               else f"any {networks.names(networks.archive_platforms())} account."),
            code="not_found",
            hint="post_id is a Postory post id from list_published, list_drafts or list_scheduled; "
            "for a post made on the platform pass platform_post_id.",
            hint_id="stats_post_id",
        )
    if len(accounts) > 1:
        raise account_choice(accounts)
    return identity.noted(accounts[0]), str(delivered[accounts[0].id])


def _holder(db, caller: McpCaller, value: str, platforms: tuple[str, ...]):
    """The ONE account on ``platforms`` whose saved archive holds the post
    ``value`` names, or None (no account or several: the usual account rules).
    A bare X id must not ask which account when only one could have it."""
    from app.services.delivery_stats import archive_row

    holders = []
    for connection in connections_for(db, caller, platforms):
        try:
            pid = post_refs.resolve(db, connection, value, "platform_post_id")
        except McpFailure:
            continue  # not an id or link of this account's: the rules below say why
        if archive_row(db, connection.id, pid)[1] is not None:
            holders.append(connection)
    return identity.noted(holders[0]) if len(holders) == 1 else None


#: A post whose counts Postory has not saved yet (no archive row, a write-back
#: placeholder or a legacy stub): the next posts refresh brings them.
_PENDING = {
    "note": (
        "Postory has not saved this post's counts yet; they arrive with the "
        "account's next posts refresh (list_posts refreshes them)."
    ),
    "hint_id": "stats_counts_pending",
}


def _counts(db, row, platform: str) -> dict:
    """The row's latest counts (``delivery_stats.latest_totals``, the calendar
    popover's) with the engagement sums MCP adds, or ``metrics_available: false``."""
    from app.services.delivery_stats import latest_totals
    from app.services.x_import_items import metrics_as_of

    counts = latest_totals(row, platform)
    if counts is None:
        # Said why and what brings them, as for a post not saved yet: a bare
        # false left a real user's app with nothing to tell (a post
        # Postory had just published: its write-back row has no counts yet).
        from app.services.x_data.platform_metrics import THREADS_EARLY_NOTE, metrics_known

        if not metrics_known(platform, row.posted_at):
            return {"metrics_available": False, "note": THREADS_EARLY_NOTE}
        return {"metrics_available": False, **_PENDING}
    engagement = row.likes + row.replies + row.reposts + row.quotes
    totals = {
        "likes": row.likes,
        "reposts": row.reposts,
        "replies": row.replies,
        "quotes": row.quotes,
        "engagement": engagement,
    }
    if "views" in counts:
        totals["views"] = counts["views"]
        totals["engagement_rate_pct"] = (
            round(100.0 * engagement / counts["views"], 2) if counts["views"] else None
        )
    as_of = metrics_as_of(db, [row]).get(row.id)
    return {"totals": totals, "metrics_as_of": as_of.isoformat() if as_of else None}


def post_stats(
    caller: McpCaller,
    post_id: Optional[UUID],
    platform_post_id: Optional[str],
    connection_id: Optional[UUID],
    days: int,
) -> dict:
    from app.database import SessionLocal
    from app.services.analytics_overview import post_days
    from app.services.delivery_stats import archive_row
    from app.services.x_data import metric_days

    if (post_id is None) == (not platform_post_id):
        raise invalid_argument(
            "Pass exactly one of post_id or platform_post_id: this reads one post. Every post of an account "
            "with its counts is in the posts list, the account's totals in the performance summary."
        )
    db = SessionLocal()
    try:
        if post_id is not None:
            connection, pid = _by_post(db, caller, post_id, connection_id)
        else:
            # A value that names no post is refused before any account is asked for.
            post_refs.check_shape(platform_post_id, "platform_post_id")
            linked = post_refs.named_platform(platform_post_id)
            platforms = (linked,) if linked and connection_id is None else ARCHIVE_PLATFORMS
            connection = _holder(db, caller, platform_post_id, platforms) if connection_id is None else None
            if connection is None:
                connection = _one_account(db, caller, connection_id, platforms=platforms)
            pid = post_refs.resolve(db, connection, platform_post_id, "platform_post_id")
        platform = connection.platform
        stream, row = archive_row(db, connection.id, pid)
        first = datetime.now(timezone.utc).date() - timedelta(days=days - 1)
        daily = post_days(
            db, connection.id, stream or "posts", pid, first, views=platform != "bluesky"
        )
        if row is None and not daily and platform_post_id:
            raise post_refs._not_found("platform_post_id", "post", platform_name(platform))
        body: dict = {"platform": platform, "platform_post_id": pid}
        if post_id is not None:
            body["post_id"] = str(post_id)
        if row is not None:
            text = (row.text or "").strip()
            body.update({
                "stream": stream,
                "url": row.permalink,
                "posted_at": row.posted_at.isoformat() if row.posted_at else None,
                "text": text[:TEXT_CAP],
            })
            if len(text) > TEXT_CAP:
                body["text_truncated"] = True
            body.update(_counts(db, row, platform))
        else:
            body.update({"metrics_available": False, **_PENDING})
        since = metric_days.history_since(db, connection.id)
        body["days"] = days
        body["daily"] = daily
        body["history_since"] = since.isoformat() if since else None
        if platform == "bluesky":
            body["views_available"] = False
        return body
    finally:
        db.close()


__all__ = ["DAYS_DEFAULT", "DAYS_MAX", "DAYS_MIN", "post_stats"]
