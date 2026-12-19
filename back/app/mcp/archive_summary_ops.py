"""``get_archive_summary``'s work: what Postory holds per account, how fresh.

Split from ``tools_accounts.py`` at the 500-line cap (when the
archive opened to Threads and Bluesky), on the seam that module's own rule
draws: the tool's schema and words stay there, the DB body is here. The rules
the body follows are that module's docstring's.

A Threads or Bluesky account holds the streams its platform walks
(``classify.platform_streams``), so its summary carries those and the facts
its platform cannot count (``_platform_facts``).
"""

from __future__ import annotations

from typing import Optional

from app.mcp.archive_freshness import stream_block
from app.mcp.common import ARCHIVE_PLATFORMS, iso, iso_values, merged_read_connections
from app.mcp.import_ops import price
from app.services.x_data.classify import CONTENT_STREAMS, platform_streams


def _platform_facts(platform: Optional[str]) -> dict:
    """What the platform's API cannot give, as keys an agent can state."""
    from app.services.x_data.pages_threads import INSIGHTS_START

    if platform == "bluesky":
        return {"views_available": False}
    if platform == "threads":
        return {"metrics_since": INSIGHTS_START.isoformat()}
    return {}


def _credits(value):
    """The 2-dp / null-for-infinite rule, exactly as ``publish_ops._credits``.

    Credits are summed floats, so a balance arrives as ``1670.1799999999998``
    and a model reads it out verbatim; an unlimited plan is ``None`` and stays
    ``null`` rather than becoming a number. Restated here rather than imported
    because that helper is private to the publish path.
    """
    from math import isfinite

    if isinstance(value, float):
        return round(value, 2) if isfinite(value) else None
    return value


#: The counters `serialize_run` publishes, under the names `new` uses.
_NEW_COUNTERS = {
    "posts": "new_posts",
    "replies": "new_replies",
    "received_replies": "new_received_replies",
}


def _last_run_payload(run) -> Optional[dict]:
    """The last terminal run, trimmed to what an agent can act on.

    ``new`` reports the streams the run WALKED and nothing else. It used to list
    every counter, so a posts-only run answered "0 new replies to your posts" —
    which an agent reads as "those are up to date" when nothing looked at them,
    and is the opposite of the truth. The walked set is
    ``serialize_run``'s ``streams`` (``result_json["streams"]``); an older row
    that never recorded one is ``None``, and there all are reported, since
    "we cannot tell which ran" must not silently become "none of them did".

    A counter that is non-zero for a stream OUTSIDE that set is a by-product,
    not a no-op — the posts walk saves the replies it meets on the way — so it
    is still reported, under ``also_saved``, which an agent cannot mistake for
    coverage. Absent when there is nothing in it.
    """
    from app.services.x_data import read

    if run is None:
        return None
    serialized = read.serialize_run(run)
    walked = serialized.get("streams")
    walked = set(walked) if walked else set(_NEW_COUNTERS)
    new: dict[str, int] = {}
    also: dict[str, int] = {}
    for stream, key in _NEW_COUNTERS.items():
        count = serialized[key]
        if stream in walked:
            new[stream] = count
        elif count:
            also[stream] = count
    payload = {
        "id": serialized["id"],
        "kind": serialized["kind"],
        "trigger": serialized["trigger"],
        "mode": serialized["mode"],
        "status": serialized["status"],
        "completed_at": iso(serialized["completed_at"]),
        "new": new,
        "credits_charged": _credits(serialized["credits_charged"]),
    }
    if also:
        payload["also_saved"] = also
    return payload


def _active_run_payload(run) -> Optional[dict]:
    """The run in flight: enough to report progress, no counters to misread."""
    if run is None:
        return None
    return {
        "id": str(run.id),
        "kind": run.kind,
        "step": run.progress_step,
        "pct": run.progress_pct,
        "started_at": iso(run.started_at),
    }


def _can_refresh(active, user, connection) -> dict:
    """``{ok, reason}`` — may a refresh start now (``active_run`` / ``read_only``)."""
    from app.services.access import is_read_only

    if active is not None:
        return {"ok": False, "reason": "active_run"}
    if user is not None and user.id == connection.user_id and is_read_only(user):
        return {"ok": False, "reason": "read_only"}
    return {"ok": True, "reason": None}


def _load_archive_summary(caller, conn_uuid) -> dict:
    from app.database import SessionLocal
    from app.models.user import User
    from app.services import plan_limits
    from app.services.x_data import content as content_read
    from app.services.x_data import read, received_read, refresh, runs
    from app.services.voice_profile import voice_ready
    from app.services.x_import_mcp import posts_without_metrics, replies_without_metrics

    db = SessionLocal()
    try:
        # None named and no default: every account, as the reads it dates (``merged_archive``).
        connections = merged_read_connections(db, caller, conn_uuid, platforms=ARCHIVE_PLATFORMS)
        user = db.query(User).filter(User.id == caller.user_id).first()
        balance = plan_limits.credits_remaining(db, user) if user else None
        accounts = []
        for conn in connections:
            # Read-repair before anything reads a run row, exactly as
            # `GET /{connection_id}/data` does: a run whose worker died leaves a
            # hold nothing else settles, and would be reported here as live.
            runs.fail_stale_runs(db, connection_id=conn.id)
            # What this platform walks (`platform_streams`).
            streams = platform_streams(conn.platform)
            coverage = content_read._coverage(db, conn.id, streams=CONTENT_STREAMS)
            if "received_replies" in streams:
                coverage["received_replies"] = received_read.coverage(db, conn.id)
            # When the ARCHIVE last gained something — content only
            # (`read._last_updated`).
            stamps = [
                coverage[stream]["newest_at"]
                for stream in CONTENT_STREAMS
                if coverage[stream].get("newest_at")
            ]
            account = {
                "id": str(conn.id),
                "platform": conn.platform,
                "handle": conn.platform_username,
                "last_updated_at": iso(max(stamps)) if stamps else None,
            }
            for stream in streams:
                account[stream] = iso_values(coverage[stream])
            account.update(_platform_facts(conn.platform))
            # Placeholders (`x_data.placeholders`: legacy stubs, posts published
            # since the last refresh): rows counted in `total` whose metrics
            # were never read. An agent ranking "what works"
            # needs to know they exist.
            # Replies carry the same stubs and had no count at all, so a reply
            # archive full of them looked complete.
            account["posts"]["without_metrics"] = posts_without_metrics(db, conn.id)
            account["replies"]["without_metrics"] = replies_without_metrics(db, conn.id)

            # The writing corpus, exactly as `read.summary` computes it: the
            # count the chat agent gates on (`voice_corpus`) — the
            # archive total counts media-only posts the writer cannot learn a
            # voice from. `voice_ready` is written only when true, so "absent"
            # is the default and a `false` never has to be published;
            # `voice_refreshed_at` says how old that corpus is (`null` = never
            # built).
            if voice_ready(db, conn):
                account["voice_ready"] = True
            account["voice_refreshed_at"] = iso(conn.voice_refreshed_at)

            # Every stream, always — the read tools' block covers only the
            # streams a call served. This tool IS the question "how fresh is
            # my data": the account's one refresh stamp, an hour's free cache,
            # the same rule the read tools' block uses.
            account["freshness"] = stream_block(db, conn, streams)
            stamp = refresh.refreshed_at(db, conn)
            account["refreshed_at"] = iso(stamp)
            account["cached_until"] = (
                iso(stamp + refresh.CACHE_TTL) if stamp is not None else None
            )
            account["refresh_price"] = price()
            account["last_run"] = _last_run_payload(
                read._last_terminal_run(db, conn.id)
            )
            active = runs.active_run_for(db, conn.id)
            account["active_run"] = _active_run_payload(active)
            account["can_import"] = _can_refresh(active, user, conn)
            # None when the plan is unlimited — `null`, never a number. The
            # balance is the only money left here; the price list moved out
            # with the preflight pitch it fed (module docstring).
            account["credits_available"] = _credits(balance)
            accounts.append(account)
        return {"accounts": accounts}
    finally:
        db.close()


__all__ = ["_load_archive_summary"]
