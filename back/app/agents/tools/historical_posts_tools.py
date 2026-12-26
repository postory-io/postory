"""Tool for fetching the user's historical posts from their connected social account."""

import asyncio
import logging
from datetime import datetime, time, timezone
from typing import Any
from uuid import UUID

from google.adk.tools import ToolContext

from app.database import SessionLocal
from app.models.social_connection import SocialConnection
from app.edition_text import sold

logger = logging.getLogger(__name__)

MAX_LIMIT = 20
DEFAULT_LIMIT = 10


def record_posts_check(
    state: Any, mode: str, result: dict[str, Any], *, query: str = "",
    limit: int = DEFAULT_LIMIT, date_from: str = "", date_to: str = "",
) -> None:
    """Remember only one bounded, same-account check fact; never copy post text.
    A network with no post history (``history_kept`` false) is no check: "found 0"
    would read as a search that matched nothing."""
    if not result.get("success") or not state.get("social_connection_id"):
        return
    if result.get("history_kept") is False:
        return
    state["_last_posts_check"] = {
        "connection_id": state.get("social_connection_id"),
        "platform": result.get("platform") or state.get("social_connection_platform"),
        "username": state.get("social_connection_username"),
        "mode": mode,
        "query": (query or "")[:160],
        "date_from": (date_from or "")[:40],
        "date_to": (date_to or "")[:40],
        "limit": max(1, min(limit, MAX_LIMIT)),
        "count": result.get("count", 0),
        # recent/by_date only: every match without the limit (search has none).
        "total_available": result.get("total_available"),
        "ts": datetime.now(timezone.utc).isoformat(),
    }


def _parse_date_bound(raw: str, *, end_of_day: bool, zone=None) -> datetime | None:
    """Parse YYYY-MM-DD or full ISO 8601 into a tz-aware datetime.

    A bare date is the user's local day in ``zone`` (UTC when none is known):
    `end_of_day=False` returns its 00:00:00, `end_of_day=True` its
    23:59:59.999999 — a Warsaw post at 00:05 local is on that local day.
    """
    if not raw:
        return None
    s = str(raw).strip().replace("Z", "+00:00")
    try:
        if len(s) == 10:
            d = datetime.fromisoformat(s).date()
            t = time.max if end_of_day else time.min
            return datetime.combine(d, t, tzinfo=zone or timezone.utc)
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def _no_account_error(user_id: str) -> dict[str, Any]:
    """Build the right "needs an account" error for get_my_posts.

    Distinguishes a user who HAS connected accounts but hasn't selected one in
    this chat (tell them to SELECT one via the picker) from a user with NO
    connected accounts at all (tell them to CONNECT one first). The message is
    consumed by the chat agent, which relays it to the user in their language.
    """
    from app.agents.graph.reply_language import WRITE_FOR_SLOT  # the picker as the UI labels it

    from app.services.plan_limits import paused_connection_ids

    db = SessionLocal()
    try:
        # A channel paused past the plan's channels is no connected account.
        paused = paused_connection_ids(db, UUID(user_id))
        query = db.query(SocialConnection.id).filter(SocialConnection.user_id == UUID(user_id))
        if paused:
            query = query.filter(SocialConnection.id.notin_(paused))
        has_account = query.first() is not None
    finally:
        db.close()

    if has_account:
        return {
            "success": False,
            "needs_account": "select",
            # `error` is consumed by the consultant LLM (it relays/translates).
            "error": (
                "No social account is selected for this chat. Tell the user to "
                "select one of their connected accounts with the \"Write for\" "
                "button at the bottom left of the chat input box, then retry "
                "once it is selected."
            ),
            # `user_message` is shown to the user verbatim by the posts pipeline.
            "user_message": (
                f"Please select one of your connected accounts with the {WRITE_FOR_SLOT} "
                "button at the bottom left of the message box, then try again."
            ),
        }
    return {
        "success": False,
        "needs_account": "connect",
        "error": (
            "The user has no connected social accounts yet. Tell them they need "
            "to connect an account on the Channels page (/settings/channels) "
            "first before you can fetch their post history."
        ),
        "user_message": (
            "You don't have any connected social accounts yet. Connect one on "
            "the Channels page first, then try again."
        ),
    }


async def get_my_posts_impl(
    state: Any,
    mode: str,
    query: str = "",
    limit: int = DEFAULT_LIMIT,
    date_from: str = "",
    date_to: str = "",
) -> dict[str, Any]:
    """Engine-agnostic implementation of get_my_posts (operates on session state).

    Only call this tool when the user EXPLICITLY asks for their past posts
    (e.g., "show me my last 10 posts", "find my posts about pricing",
    "posts from last week"). Do NOT call it proactively for inspiration or
    style — voice matching is handled separately by writers.

    Args:
        mode: "recent"  — most recent N posts by publish date.
              "search"  — posts containing the query's words, best match first.
              "by_date" — posts within a date range (uses publish date).
        query: Required when mode="search". The topic or phrase to search for.
        limit: How many posts to return (default 10, hard max 20).
        date_from: ISO date "YYYY-MM-DD" (or full ISO datetime). Inclusive
                   start. Required for mode="by_date" unless date_to is given.
        date_to:   ISO date "YYYY-MM-DD" (or full ISO datetime). Inclusive
                   end (whole day if date-only). Required for mode="by_date"
                   unless date_from is given.

    Date interpretation:
        Convert relative phrases to absolute dates yourself BEFORE calling,
        using the "Current date and time" from your context.
        Examples:
            "today"          -> date_from=today,        date_to=today
            "yesterday"      -> date_from=yesterday,    date_to=yesterday
            "last week"      -> date_from=Mon prev wk,  date_to=Sun prev wk
            "this month"     -> date_from=1st of month, date_to=today
            "since June 1"   -> date_from=2026-06-01    (omit date_to)
            "before May 10"  -> date_to=2026-05-10      (omit date_from)

    Returns:
        On success: {"success": True, "mode": ..., "posts": [...], "count": N}
        (recent/by_date add "total_available": all matching posts, unlimited).
        Every mode's posts carry their date (posted_at, the user's local
        "YYYY-MM-DD HH:MM") and counts: likes,
        replies, reposts, quotes, and views where the network counts them
        (Bluesky has none); search posts add "engagement" (likes + replies +
        reposts + quotes), so "which of my posts about X did best" is answered
        from them. A post with "metrics_available": false has no counts.
        On failure: {"success": False, "error": "..."}
    """
    logger.info(
        "[TOOL:get_my_posts] mode=%s query=%r limit=%s date_from=%r date_to=%r",
        mode, query, limit, date_from, date_to,
    )

    if mode not in ("recent", "search", "by_date"):
        return {"success": False, "error": "mode must be 'recent', 'search', or 'by_date'."}
    if mode == "search" and not query.strip():
        return {"success": False, "error": "mode='search' requires a non-empty query."}
    if mode == "by_date" and not (date_from or date_to):
        return {
            "success": False,
            "error": "mode='by_date' requires at least one of date_from or date_to.",
        }

    limit = max(1, min(limit, MAX_LIMIT))

    user_id = state.get("_user_id")
    sc_id = state.get("social_connection_id")
    if not user_id:
        return {"success": False, "error": "Unable to determine user."}
    if not sc_id:
        # Sync DB lookup — run off the event loop (this tool also runs on the
        # in-request FastAPI paths, where blocking stalls all requests).
        return await asyncio.to_thread(_no_account_error, user_id)

    df = _parse_date_bound(date_from, end_of_day=False) if date_from else None
    dt = _parse_date_bound(date_to, end_of_day=True) if date_to else None
    if mode == "by_date":
        if date_from and df is None:
            return {"success": False, "error": f"Could not parse date_from={date_from!r}; use YYYY-MM-DD."}
        if date_to and dt is None:
            return {"success": False, "error": f"Could not parse date_to={date_to!r}; use YYYY-MM-DD."}
        if df and dt and df > dt:
            return {"success": False, "error": "date_from must be on or before date_to."}

    # Looked up once, only when a bound or a post needs dating.
    zone = await asyncio.to_thread(_user_zone, str(user_id)) if mode == "by_date" else None
    if zone is not None:
        df = _parse_date_bound(date_from, end_of_day=False, zone=zone) if date_from else None
        dt = _parse_date_bound(date_to, end_of_day=True, zone=zone) if date_to else None

    try:
        if mode in ("recent", "by_date"):
            # Plain sync SQLAlchemy — run off the event loop (this tool also
            # runs on the in-request FastAPI paths, where blocking stalls all
            # requests).
            result = await asyncio.to_thread(
                _fetch_recent_or_by_date, user_id, sc_id, mode, limit, df, dt
            )
        else:
            result = await _search_posts(state, str(sc_id), query, limit)
    except Exception as e:
        logger.exception("[TOOL:get_my_posts] failed")
        return {"success": False, "error": f"Failed to fetch posts: {e}"}
    if result.get("posts"):
        if zone is None:
            zone = await asyncio.to_thread(_user_zone, str(user_id))
        _local_posted_at(result["posts"], zone)
    return result


def _user_zone(user_id: str):
    """The user's zone (``calendar_timezone.user_zone``, as account data dates
    them), None when unknown."""
    from app.models.user import User
    from app.services.calendar_timezone import user_zone

    db = SessionLocal()
    try:
        user = db.get(User, UUID(user_id))
        return user_zone(user)[1] if user is not None else None
    except Exception:
        # The posts still answer in UTC: an unknown zone is no broken turn.
        logger.exception("[TOOL:get_my_posts] zone lookup failed")
        return None
    finally:
        db.close()


def _local_posted_at(posts: list[dict], zone) -> None:
    """Each post's ``posted_at`` as the user's local ``YYYY-MM-DD HH:MM`` (the
    day ``get_my_performance`` names); left UTC ISO when no zone is known. The
    chat said "23–24 Nov UTC / 24 Nov local" from raw UTC stamps."""
    from app.agents.tools.account_data import local_time

    if zone is None:
        return
    for post in posts:
        local = local_time(post.get("posted_at"), zone)
        if local:
            post["posted_at"] = local


def _no_history(mode: str, platform: str | None) -> dict[str, Any]:
    """The answer on a network Postory keeps no post history for (LinkedIn): said
    plainly, so the reply never reads as "no posts matched"."""
    from app.agents.shared.networks import network_name

    name = network_name(platform)
    return {
        "success": True, "mode": mode, "platform": platform, "posts": [], "count": 0,
        "total_available": 0, "metrics_available": False, "history_kept": False,
        "message": (
            f"Postory keeps no post history for {name} accounts, so it has no past "
            f"{name} posts to show or search. Tell the user exactly that; never say no "
            "posts matched or were found."
        ),
    }


#: The counts a search hit carries; ``engagement`` sums all but views.
_COUNT_KEYS = ("likes", "replies", "reposts", "quotes", "views")


def _search_post(item: dict) -> dict[str, Any]:
    """One ``search_posts`` hit in the recent/by_date post shape, text capped.

    The counts are the operation's own: a post without them (just published,
    or too new or old for its network to count) has ``metrics_available``
    false and no counts; Bluesky has no ``views``.
    """
    from app.agents.tools.account_data import TOP_TEXT
    from app.mcp.common import cap_text

    post: dict[str, Any] = {
        # The id look_at_photo takes for a post's image.
        **({"id": item["id"]} if item.get("id") else {}),
        "post_text": cap_text((item.get("text") or "").strip(), TOP_TEXT),
        "media_type": item.get("media_type") or "TEXT",
        "posted_at": item.get("timestamp"),
        "metrics_available": item.get("metrics_available") is not False,
    }
    if item.get("media_urls"):
        post["images"] = len(item["media_urls"])
    if post["metrics_available"]:
        counts = {k: item.get(k) for k in _COUNT_KEYS if isinstance(item.get(k), int)}
        post.update(counts)
        post["engagement"] = sum(counts.get(k, 0) for k in _COUNT_KEYS if k != "views")
    return post


async def _search_posts(state: Any, sc_id: str, query: str, limit: int) -> dict[str, Any]:
    """Search mode: the MCP ``search_posts`` body, as an AI app runs it.

    Read-only Studio principal (``account_data.studio_caller``) and
    ``refresh=False``: the saved copy as it is, the ownership check the
    operation's own.
    """
    from app.agents.tools import account_data
    from app.services.voice_corpus import archive_voice

    platform = state.get("social_connection_platform")
    empty = {
        "success": True, "mode": "search", "query": query, "platform": platform,
        "posts": [], "count": 0, "metrics_available": False,
        "message": "No posts found matching the query.",
    }
    if platform and not archive_voice(None, sc_id, platform):
        return {**_no_history("search", platform), "query": query}
    caller = account_data.studio_caller(state)
    if caller is None:
        return {"success": False, "error": "Unable to determine user."}
    try:
        body = await account_data.run_op(
            "search_posts", caller, query=query, limit=limit,
            connection_id=sc_id, refresh=False,
        )
    except account_data.AccountDataError as exc:
        logger.info("[TOOL:get_my_posts] search refused: %s", exc.code)
        return {"success": False, "error": exc.message, "code": exc.code}
    posts = [_search_post(item) for item in body.get("items") or []]
    posts = [p for p in posts if p["post_text"]][:limit]
    if not posts:
        return empty
    payload: dict[str, Any] = {
        **empty, "posts": posts, "count": len(posts),
        "metrics_available": all(p["metrics_available"] for p in posts),
    }
    payload.pop("message")
    if body.get("limit_reached"):
        payload["limit_reached"] = True
    return payload


def _fetch_x_archive(
    db,
    sc_id: str,
    mode: str,
    limit: int,
    df: datetime | None,
    dt: datetime | None,
    platform: str | None = None,
) -> dict[str, Any]:
    """The recent/by_date modes read from the account-data archive.

    Rows whose `text` is null (media-only posts) are excluded: this tool hands
    the model the post text, and an empty one tells it nothing. Reposts are
    never in the archive to begin with. `total_available` counts every matching
    row without the limit, so "how many posts" is answered from it, not `count`.
    """
    from sqlalchemy import desc, func as _fn

    from app.models.x_import import XImportedPost

    q = db.query(XImportedPost).filter(
        XImportedPost.social_connection_id == UUID(sc_id),
        XImportedPost.text.isnot(None),
    )
    if mode == "by_date":
        q = q.filter(XImportedPost.posted_at.isnot(None))
        if df:
            q = q.filter(XImportedPost.posted_at >= df)
        if dt:
            q = q.filter(XImportedPost.posted_at <= dt)
    total = q.count()
    if mode == "by_date":
        q = q.order_by(XImportedPost.posted_at.desc())
    else:
        q = q.order_by(
            desc(_fn.coalesce(XImportedPost.posted_at, XImportedPost.created_at))
        )

    rows = q.limit(limit).all()
    if not rows:
        return {
            "success": True,
            "mode": mode,
            "platform": platform,
            "posts": [],
            "count": 0,
            "total_available": total,
            "metrics_available": False,
            "message": (
                "No posts found in that date range."
                if mode == "by_date"
                else "No historical posts found for the active account."
            ),
        }
    payload: dict[str, Any] = {
        "success": True,
        "mode": mode,
        "platform": platform,
        "posts": [
            {
                "id": r.platform_post_id,
                "post_text": r.text,
                "media_type": r.media_type,
                **({"images": len(r.media_urls)} if r.media_urls else {}),
                "posted_at": r.posted_at.isoformat() if r.posted_at else None,
                "likes": r.likes,
                "reposts": r.reposts,
                "replies": r.replies,
                "quotes": r.quotes,
                "views": r.views,
                "metrics_available": not r.provisional,
            }
            for r in rows
        ],
        "count": len(rows),
        "total_available": total,
        "metrics_available": all(not r.provisional for r in rows),
    }
    if mode == "by_date":
        payload["date_from"] = df.isoformat() if df else None
        payload["date_to"] = dt.isoformat() if dt else None
    return payload


def _fetch_recent_or_by_date(
    user_id: str,
    sc_id: str,
    mode: str,
    limit: int,
    df: datetime | None,
    dt: datetime | None,
) -> dict[str, Any]:
    """Sync worker for the recent/by_date modes (runs in a thread)."""
    db = SessionLocal()
    try:
        # Every archive network reads the account-data archive
        # (`voice_corpus.archive_voice`); a network with none (LinkedIn) has no
        # post history here. The connection must belong to this user.
        owned = (
            db.query(SocialConnection.platform)
            .filter(
                SocialConnection.id == UUID(sc_id),
                SocialConnection.user_id == UUID(user_id),
            )
            .first()
        )
        from app.services.plan_limits import paused_connection_ids
        from app.services.voice_corpus import archive_voice

        if owned is not None and UUID(sc_id) in paused_connection_ids(db, UUID(user_id)):
            owned = None  # paused past the plan's channels: not the user's to read

        if owned is not None and archive_voice(db, UUID(sc_id), owned.platform):
            return _fetch_x_archive(db, sc_id, mode, limit, df, dt, owned.platform)
        if owned is not None:
            return _no_history(mode, owned.platform)
        return {
            "success": True,
            "mode": mode,
            "platform": owned.platform if owned is not None else None,
            "posts": [],
            "count": 0,
            "total_available": 0,
            "metrics_available": False,
            "message": "No historical posts found for the active account.",
        }
    finally:
        db.close()


def _posts_freshness(user_id: str, sc_id: str) -> dict[str, Any]:
    """When the archive these posts came from was last refreshed, as the chat
    states it (review): ``refreshed_at_local`` (the user's clock)
    and ``tell_user``. Free and cache-only — this tool never refreshes; an hour
    past the refresh, a refresh (1 credit) is named. {} when unknown."""
    from app.agents.tools.account_data import local_time
    from app.models.user import User
    from app.services.calendar_timezone import user_zone
    from app.services.x_data import refresh as refresh_service

    try:
        uid, cid = UUID(user_id), UUID(sc_id)
    except (TypeError, ValueError):
        return {}
    db = SessionLocal()
    try:
        user = db.get(User, uid)
        conn = db.get(SocialConnection, cid)
        if user is None or conn is None or conn.user_id != user.id:
            return {}
        from app.services.plan_limits import paused_connection_ids

        if conn.id in paused_connection_ids(db, user.id):
            return {}
        stamp = refresh_service.refreshed_at(db, conn)
        zone = user_zone(user)[1]
    except Exception:
        # The posts still answer: their age unknown is no broken turn.
        logger.exception("[TOOL:get_my_posts] freshness lookup failed")
        return {}
    finally:
        db.close()
    if stamp is None:
        return {"refreshed_at_local": None, "tell_user": (
            "Say these are the saved posts and the channel's data was never refreshed, so newer posts "
            f"may be missing; a refresh of the channel's data{sold(' (1 credit)')} reads them.")}
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    at = local_time(stamp.isoformat(), zone)
    say = (f"Say these are the saved posts as of the channel's last successful refresh at {at}; "
           "a post published outside Postory after that may be missing.")
    if not refresh_service.is_fresh(stamp):
        say += f" If the user wants newer ones, a refresh of the channel's data{sold(' (1 credit)')} reads them."
    return {"refreshed_at_local": at, "tell_user": say}


async def get_my_posts(
    mode: str,
    tool_context: ToolContext,
    query: str = "",
    limit: int = DEFAULT_LIMIT,
    date_from: str = "",
    date_to: str = "",
) -> dict[str, Any]:
    """The user's own published posts on the chat's account, from Postory's saved copy (never refreshed here):
    only when they ask about their past posts ("my last 10 posts", "my posts about pricing", "last week's").

    Args:
        mode: "recent" (newest first), "search" (posts holding the query's words, best match first) or "by_date".
        query: search: the words, in the language the posts are written in.
        limit: how many (default 10, at most 20).
        date_from: by_date: first day, YYYY-MM-DD.
        date_to: by_date: last day, YYYY-MM-DD, inclusive.

    Returns `posts` (`posted_at` local; likes, replies, reposts, quotes, views where counted, search adds
    `engagement`; `metrics_available` false: no counts, never rank it), `total_available` (recent/by_date: every
    match; "how many" is answered from it) and `freshness`.
    """
    result = await get_my_posts_impl(
        tool_context.state, mode, query=query, limit=limit,
        date_from=date_from, date_to=date_to,
    )
    state = tool_context.state
    if result.get("success") and result.get("history_kept") is not False and state.get("social_connection_id"):
        freshness = await asyncio.to_thread(
            _posts_freshness, str(state.get("_user_id")), str(state["social_connection_id"]))
        if freshness:
            result["freshness"] = freshness
    record_posts_check(
        tool_context.state, mode, result, query=query, limit=limit,
        date_from=date_from, date_to=date_to,
    )
    return model_view(result)


#: A result's fields the model never needs: its own call echoed back (every earlier read stays in the
#: chat's history).
_ECHOES = ("mode", "date_from", "date_to", "query", "platform")


def model_view(result: dict[str, Any]) -> dict[str, Any]:
    """``result`` as the model reads it: no echo of the call (:data:`_ECHOES`), ``metrics_available`` and
    ``media_type`` only where they say something (false; not plain text)."""
    if not result.get("success"):
        return result
    out = {k: v for k, v in result.items() if k not in _ECHOES}
    if out.get("metrics_available") is not False:
        out.pop("metrics_available", None)
    posts = []
    for post in result.get("posts") or []:
        post = dict(post)
        if post.get("metrics_available") is not False:
            post.pop("metrics_available", None)
        if post.get("media_type") in (None, "TEXT"):
            post.pop("media_type", None)
        posts.append(post)
    out["posts"] = posts
    return out
