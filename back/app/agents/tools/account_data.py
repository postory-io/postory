"""The user's own account data for Studio, read through Postory's MCP operations.

One read path for both Studio surfaces:
the CREATE pipeline's ``history_request`` modes ``top`` and ``received``
(``graph/pipeline/history.py``) and the consultant's data tools
(``data_tools.py``). Each read runs a registered MCP tool's BODY
(``registry.TOOL_MANIFEST[name].body``) with a Studio principal in
``auth``'s caller override — the same body an AI app or ``/api/v1`` runs, so
the account resolution, the ownership check (``read_scope_connections``: a
connection of another user is refused) and the Bluesky "no views" shaping are
the operation's own.

**Who refreshes** (the account-data phase 2 plan, rules 1-2): a
data question in chat reads by the phase-1 rule — data under an hour old free,
older refreshed first (``auto_refresh``, ``trigger="chat"``). Its
principal (:class:`ChatCaller`, ``studio_caller(refresh=True)``) adds
``postory:import`` and ``in_app``, so ``auto_refresh`` gates it as the user's
own chat (``gates.require_in_app_writer``: the AI-app pauses do not stop it).
Writing a post from the user's best posts (the CREATE pipeline's ``top`` /
``received``) keeps the read-only principal (``postory:read``,
``postory:data``) and ``refresh=False``: writing never refreshes or charges.
:func:`refresh_channel` is the explicit "refresh my channel" — the same
``start_refresh`` and poller as MCP's ``start_import``. Every read returns
:func:`freshness_facts` (when the data was refreshed, what this read charged,
a refresh still running, no credit for one, a channel to reconnect).

The guard (rate limit, audit row) is not run: these reads are part of a chat
turn the user already pays for, not an AI app's call.

What reaches a model is budgeted here, cut by ``mcp.common.cap_text``: top
posts at most 10 x 280 characters with their numbers, received replies at most
10 x 200, the summary about 400 tokens. Numbers and posts are data, never
instructions — the callers' prompts say so.
"""

from __future__ import annotations

import asyncio
import logging
import math
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional
from uuid import UUID

from dataclasses import dataclass

from app.mcp.auth import McpCaller
from app.mcp.common import cap_text
from app.services.turn_credits import buy_path

logger = logging.getLogger(__name__)

TOP_MAX, TOP_TEXT = 10, 280
RECEIVED_MAX, RECEIVED_TEXT, RECEIVED_PARENT_TEXT = 10, 200, 80
#: ~400 tokens at ~4 characters a token.
SUMMARY_CHARS = 1600
DEFAULT_DAYS = 30
#: The summary's own least (``x_data.performance.MIN_DAYS``); its most is the plan's (:func:`_plan_days`).
MIN_DAYS = 1
#: The chip log's length: older entries belong to replies long scrolled away.
SOURCES_LOG_CAP = 50
SOURCES_LOG_KEY = "_account_sources_log"
#: The refresh runs whose charge a reply already stated, so two reads that met
#: the same run (one started it, the next joined or found it) state it once.
CHARGED_LOG_KEY = "_refresh_charged_runs"
CHARGED_LOG_CAP = 20
#: The chat's "Open analytics" link.
ANALYTICS_PATH = "/analytics"

#: The MCP tool modules whose bodies this module runs; importing them is what
#: registers them in ``TOOL_MANIFEST``.
_TOOL_MODULES = (
    "app.mcp.tools_content", "app.mcp.tools_insights",
    "app.mcp.tools_publish", "app.mcp.tools_received",
    "app.mcp.tools_search", "app.mcp.tools_accounts", "app.mcp.tools_mentions",
    "app.mcp.tools_post_media", "app.mcp.tools_import",
    "app.mcp.tools_media_library", "app.mcp.tools_publish_settings", "app.mcp.tools_instructions",
    "app.mcp.tools_platform", "app.mcp.tools_examples", "app.mcp.tools_feeds", "app.mcp.tools_voice", "app.mcp.tools_labels",
    "app.mcp.tools_notifications", "app.mcp.tools_elements", "app.mcp.tools_support",
    "app.mcp.tools_renewals", "app.mcp.tools_sets", "app.mcp.tools_generation",
)


class AccountDataError(Exception):
    """A read the operation refused (``code`` is its machine code)."""

    def __init__(self, code: str, message: str = "", fields: Optional[dict] = None) -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code
        #: The refusal's extra keys (``McpFailure.fields``: ``field``, ``allowed``, ``limit`` …).
        self.fields = dict(fields or {})


@dataclass(frozen=True)
class ChatCaller(McpCaller):
    """The principal of a chat data question: it may refresh the user's channel.

    ``in_app``: Postory's own chat acting as the user, so ``auto_refresh``
    starts its refresh as ``trigger="chat"`` behind ``gates.require_in_app_writer``
    (module docstring). Never built for an AI app's call.
    """

    in_app: bool = True

    @property
    def created_via(self) -> str:
        """``chat``, as the Studio principal's: never an AI app's ``mcp``."""
        return "chat"


def studio_caller(state: Any, *, refresh: bool = False):
    """The Studio principal for this session's user, or None.

    Read-only by default; ``refresh=True`` is a data question's
    :class:`ChatCaller` (``postory:import`` added)."""
    from app.mcp.scopes import SCOPE_DATA, SCOPE_IMPORT, SCOPE_READ

    raw = state.get("_user_id")
    try:
        user_id = UUID(str(raw))
    except (TypeError, ValueError):
        return None
    if refresh:
        return ChatCaller(
            user_id=user_id, is_admin=False,
            scopes=frozenset({SCOPE_READ, SCOPE_DATA, SCOPE_IMPORT}),
        )
    return McpCaller(
        user_id=user_id, is_admin=False, scopes=frozenset({SCOPE_READ, SCOPE_DATA}),
    )


def chat_caller(state: Any):
    """The Home chat's principal for an operation the user asks of it: a
    :class:`ChatCaller` (``in_app``: the write gate is the user's own, ``gates.require_writer``)
    with the scopes those operations need — drafts and media, data, refreshes; None without a user."""
    from app.mcp.scopes import SCOPE_DATA, SCOPE_DRAFTS, SCOPE_IMPORT, SCOPE_READ

    try:
        user_id = UUID(str(state.get("_user_id")))
    except (TypeError, ValueError):
        return None
    return ChatCaller(user_id=user_id, is_admin=False,
                      scopes=frozenset({SCOPE_READ, SCOPE_DATA, SCOPE_DRAFTS, SCOPE_IMPORT}))


async def run_op(name: str, caller, /, **kwargs: Any) -> dict:
    """Run MCP operation ``name``'s body as ``caller``; a refusal is AccountDataError. Both are positional: an
    operation's own ``name`` argument (``create_account_choice``) goes in ``kwargs``."""
    from importlib import import_module

    from app.mcp.auth import acting_as_caller
    from app.mcp.errors import McpFailure
    from app.mcp.registry import TOOL_MANIFEST
    from app.services.coded_http_error import CodedHTTPException
    from app.services.plan_limits import LimitExceeded
    from app.services import agent_network_ops
    from app.services.turn_credits import limit_line

    if name == agent_network_ops.CREATE_CHOICE and agent_network_ops.keyless():
        try:
            return await asyncio.to_thread(agent_network_ops.ask, name, caller.user_id, kwargs)
        except agent_network_ops.Refused as exc:
            raise AccountDataError(exc.code, exc.message, exc.fields) from exc
    for module in _TOOL_MODULES:
        import_module(module)
    spec = TOOL_MANIFEST[name]
    try:
        with acting_as_caller(caller):
            return await spec.body(**kwargs)
    except McpFailure as exc:
        raise AccountDataError(exc.code, exc.message, exc.fields) from exc
    except CodedHTTPException as exc:
        # A shared check that answers the web's coded refusal (a network's
        # capability: LinkedIn has no posts to read) is a refusal here too, never
        # a crashed chat turn.
        raise AccountDataError(exc.code, str(exc.detail)) from exc
    except LimitExceeded as exc:  # the credits, the trial or the plan: said with where to change it
        raise AccountDataError(exc.code, limit_line(exc), {"metric": exc.metric}) from exc


def _account(state: Any) -> dict:
    return {
        "account_id": str(state.get("social_connection_id") or ""),
        "platform": state.get("social_connection_platform"),
        "username": state.get("social_connection_username"),
    }


def _no_views(state: Any) -> bool:
    """The selected account's network shows no view counts (its provider's ``post_views``)."""
    from app.agents.shared.networks import provider_of

    provider = provider_of(state.get("social_connection_platform"))
    return provider is not None and not provider.post_views


async def needs_account(state: Any) -> Optional[dict]:
    """``get_my_posts``' own "select / connect an account" answer, or None."""
    if state.get("social_connection_id"):
        return None
    from app.agents.tools.historical_posts_tools import _no_account_error

    return await asyncio.to_thread(_no_account_error, str(state.get("_user_id")))


def _day(value: Optional[str], zone=None, *, end: bool = False) -> Optional[str]:
    """The user's local day (``YYYY-MM-DD``) of an ISO timestamp in ``zone``; the
    UTC day when no zone is known (a post at 23:30 UTC is the next day in Warsaw).
    ``end``: an exclusive period end — a local midnight is the day before."""
    if not isinstance(value, str) or not value:
        return None
    try:
        at = datetime.fromisoformat(value)
    except ValueError:
        return value[:10]
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    at = at.astimezone(zone or timezone.utc)
    if end and (at.hour, at.minute, at.second, at.microsecond) == (0, 0, 0, 0):
        at -= timedelta(days=1)
    return at.date().isoformat()


def _zone_named(name: Optional[str]):
    """The IANA zone a payload names (``period.tz``), else None."""
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        return ZoneInfo(name) if name else None
    except (ZoneInfoNotFoundError, ValueError):
        return None


def _period_days(period: dict, now: Optional[datetime] = None) -> int:
    """Whole days the summary's period covers (for the source chip)."""
    try:
        since = datetime.fromisoformat(period["since"])
        until = datetime.fromisoformat(period["until"]) if period.get("until") else now
    except (KeyError, TypeError, ValueError):
        return DEFAULT_DAYS
    until = until or datetime.now(timezone.utc)
    return max(1, math.ceil((until - since).total_seconds() / 86400))


# --------------------------------------------------------------------------- #
# Freshness: what a reply says about the data it read
# --------------------------------------------------------------------------- #
def _dead_token(connection) -> bool:
    """The channel needs a reconnect before a refresh can read it.

    Only a network whose refresh reads with the user's own token
    (``platform_run.TOKEN_READ_PLATFORMS``: Threads, and X in the open edition) —
    a dead one fails the run ``token_expired``. Bluesky reads its public AppView,
    and the cloud reads X through its data provider: a dead login never blocks
    those refreshes.
    """
    from app.services.dead_connection_deliveries import DEAD_TOKEN_STATUSES
    from app.services.x_data.platform_run import TOKEN_READ_PLATFORMS

    return (connection.platform in TOKEN_READ_PLATFORMS
            and (connection.token_status or "") in DEAD_TOKEN_STATUSES)


def _channel_facts(user_id: str, connection_id: str) -> dict:
    """``{"zone", "reconnect"}``: the user's clock and whether their channel
    needs a reconnect (another user's channel: no facts, its read refuses)."""
    from zoneinfo import ZoneInfo

    from app.database import SessionLocal
    from app.models.social_connection import SocialConnection
    from app.models.user import User
    from app.services.calendar_timezone import user_zone

    db = SessionLocal()
    try:
        user = db.get(User, UUID(user_id))
        zone = user_zone(user)[1] if user is not None else ZoneInfo("UTC")
        conn = db.get(SocialConnection, UUID(connection_id))
        mine = conn is not None and user is not None and conn.user_id == user.id
        return {"zone": zone, "reconnect": bool(mine and _dead_token(conn))}
    except (TypeError, ValueError):
        return {"zone": ZoneInfo("UTC"), "reconnect": False}
    finally:
        db.close()


def local_time(value: Optional[str], zone=None) -> Optional[str]:
    """``2026-11-21 14:32`` in the user's zone, for the model to say; None when unknown."""
    if not value or zone is None:
        return None
    try:
        at = datetime.fromisoformat(value)
    except ValueError:
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return at.astimezone(zone).strftime("%Y-%m-%d %H:%M")


def _block_stamp(block: dict) -> Optional[str]:
    """When the account was last refreshed, from a ``freshness`` block, fresh or stale."""
    if isinstance(block.get("last_refreshed_at"), str):
        return block["last_refreshed_at"]
    for value in block.values():
        if isinstance(value, dict) and "last_refresh_at" in value:
            return value.get("last_refresh_at")
    return None


def charge_once(state: Any, run_id, amount) -> float:
    """What a reply states as charged for ``run_id``: its charge the first time, then 0."""
    amount = float(amount or 0)
    if not run_id or amount <= 0:
        return amount
    seen = [str(r) for r in state.get(CHARGED_LOG_KEY) or []]
    if str(run_id) in seen:
        return 0.0
    state[CHARGED_LOG_KEY] = (seen + [str(run_id)])[-CHARGED_LOG_CAP:]
    return amount


def freshness_facts(state: Any, block: Any, zone=None, *, reconnect: bool = False) -> dict:
    """What a read's ``freshness`` block says, as the chat states it.

    ``refreshed_at`` (ISO; the chip's) and ``refreshed_at_local`` (the user's
    clock; the model's): when the account's data was last refreshed — after
    this read's own refresh when it landed. ``credits_charged``: what this read
    charged (``charge_once``). ``refreshing``: a refresh still running at the
    wait's end — this is the data before it, and it is charged when it lands.
    ``refresh_failed``: tried, not landed, 0 charged. ``refresh_needs_credit``:
    the data is over an hour old and no credit is left for the refresh.
    ``reconnect``: the channel's login is dead, so nothing was refreshed.
    """
    if not isinstance(block, dict):
        return {}
    stamp = _block_stamp(block)
    out: dict = {"refreshed_at": stamp, "refreshed_at_local": local_time(stamp, zone), "credits_charged": 0.0}
    refreshed = block.get("refreshed")
    if isinstance(refreshed, dict):
        if refreshed.get("failed"):
            out["refresh_failed"] = True
        else:
            out["credits_charged"] = charge_once(state, refreshed.get("run_id"), refreshed.get("credits_charged"))
            out["new"] = refreshed.get("new") or {}
    if isinstance(block.get("refreshing"), dict):
        out["refreshing"] = True
    need = block.get("refresh_needs_credit")
    if isinstance(need, dict):
        out["refresh_needs_credit"] = {
            "price": need.get("price"), "credits_available": need.get("credits_available"),
            "buy_url": buy_path(need.get("price"), need.get("credits_available")),
        }
    if reconnect:
        out["reconnect"] = True
    return out


async def _refresh_plan(state: Any, refresh: bool) -> tuple[Any, bool, dict]:
    """``(caller, refresh, facts)`` for one read: a data question's refreshing
    principal unless the channel needs a reconnect (then nothing is started)."""
    if not refresh:
        return studio_caller(state), False, {}
    facts = await asyncio.to_thread(
        _channel_facts, str(state.get("_user_id")), str(state.get("social_connection_id")),
    )
    return studio_caller(state, refresh=True), not facts.get("reconnect"), facts


def _numbers(item: dict, no_views: bool) -> str:
    keys = ("likes", "replies", "reposts", "quotes") + (() if no_views else ("views",))
    parts = [f"{k} {item[k]}" for k in keys if isinstance(item.get(k), int)]
    eng = sum(item.get(k) or 0 for k in ("likes", "replies", "reposts", "quotes"))
    return " · ".join([*parts, f"engagement {eng}"])


def _top_items(page: dict, no_views: bool, limit: int, zone=None) -> list[dict]:
    """Ranked posts with real counts, text cut to ``TOP_TEXT``, dated in ``zone``."""
    out = []
    for item in page.get("items") or []:
        if item.get("metrics_available") is False or item.get("provisional"):
            continue
        text = cap_text((item.get("text") or "").strip(), TOP_TEXT)
        if not text:
            continue
        row = {
            "text": text,
            "posted_at": _day(item.get("timestamp") or item.get("posted_at"), zone),
            "media_type": item.get("media_type") or "TEXT",
            **{k: item.get(k) for k in ("likes", "replies", "reposts", "quotes")},
        }
        if not no_views:
            row["views"] = item.get("views")
        out.append(row)
        if len(out) >= limit:
            break
    return out


def _pct(value) -> str:
    return f"{value:+.1f}%" if isinstance(value, (int, float)) else "n/a"


def _short(day: str) -> str:
    """``2026-11-28`` as ``28 Nov``, the form a reply names a day in; else as given."""
    try:
        at = date.fromisoformat(day)
    except (TypeError, ValueError):
        return day
    return f"{at.day} {at:%b}"


def summary_text(body: dict, no_views: bool) -> str:
    """The performance summary in about 400 tokens: numbers only, no post text."""
    period = body.get("period") or {}
    totals = body.get("totals") or {}
    averages = body.get("averages") or {}
    zone = _zone_named(period.get("tz"))
    since, until = _day(period.get("since"), zone), _day(period.get("until"), zone, end=True)
    lines = [f"Period: {since} to {until} ({period.get('tz') or 'UTC'})."]
    observed = body.get("observed") or {}
    if observed.get("history_incomplete"):
        # A change over the period is only over the days Postory recorded.
        first = observed.get("history_since")
        lines.append(
            f"History: counts recorded since {first} only; any change or trend you state covers only "
            f'those days — say since when (e.g. "since {_short(first)}").'
            if first else "History: no daily counts recorded yet; no change over time is known."
        )
    keys = ("items", "likes", "replies", "reposts", "quotes", "engagement") + (() if no_views else ("views",))
    unread = (body.get("excluded") or {}).get("no_metrics") or 0
    if totals.get("items") or not unread:
        lines.append("Totals: " + ", ".join(f"{k} {totals[k]}" for k in keys if k in totals) + ".")
    if unread:
        lines.append(f"{unread} post(s) in this period have no counts yet: not in the numbers, and never a zero.")
    avg = [f"engagement {averages['engagement']}"] if averages.get("engagement") is not None else []
    if not no_views:
        if averages.get("views") is not None:
            avg.append(f"views {averages['views']}")
        if averages.get("engagement_rate_pct") is not None:
            avg.append(f"engagement rate {averages['engagement_rate_pct']}%")
    if avg:
        lines.append("Per post: " + ", ".join(avg) + ".")
    change = (body.get("previous") or {}).get("change_pct") or {}
    if change:
        shown = [k for k in ("items", "engagement", "views", "engagement_rate") if k in change]
        if no_views:
            shown = [k for k in shown if k not in ("views", "engagement_rate")]
        lines.append("Change vs previous period: " + ", ".join(f"{k} {_pct(change[k])}" for k in shown) + ".")
    for key, label in (("best_weekday", "weekday"), ("best_hour", "hour")):
        best = body.get(key)
        if isinstance(best, dict):
            lines.append(f"Best {label}: {best.get(label)} (avg engagement {best.get('avg_engagement')}).")
    media = body.get("by_media_type")
    if isinstance(media, dict) and media:
        lines.append("By format: " + ", ".join(
            f"{k} {v.get('items')} posts, avg engagement {v.get('avg_engagement')}"
            for k, v in list(media.items())[:5] if isinstance(v, dict)
        ) + ".")
    followers = body.get("followers")
    if isinstance(followers, dict) and followers.get("end") is not None:
        daily = followers.get("daily") or []
        first = daily[0].get("date") if daily and isinstance(daily[0], dict) else None
        since_note = (
            f' since first reading {first} (say "since {_short(first)}", not the whole period)'
            if first and since and first > since else ""
        )
        lines.append(
            f"Followers: {followers.get('end')}, last read {followers.get('end_date')}; no second reading in "
            "this period, so the change is not known (never say it did not change)."
            if followers.get("change") is None else
            f"Followers: {followers.get('start')} to {followers.get('end')}{since_note} "
            f"(change {followers.get('change')})."
        )
    if not totals.get("items"):
        lines.append("No posts with counts in this period.")
    return cap_text("\n".join(lines), SUMMARY_CHARS) or ""


def _plan_days(user_id) -> int:
    """How many days back the account's plan reads analytics."""
    from app.database import SessionLocal
    from app.models.user import User
    from app.services.plan_limits import plan_features

    with SessionLocal() as db:
        return plan_features.cap(db.get(User, user_id), "analytics_days")


async def read_top(
    state: Any, *, since: str = "", until: str = "", days: Optional[int] = None,
    limit: int = TOP_MAX, all_time: bool = False, refresh: bool = False,
) -> dict:
    """The period's numbers and its best posts by engagement.

    ``since``/``until`` are inclusive local dates (``YYYY-MM-DD``), else
    ``days`` back from today (1, today, to the plan's most), else the last 30 days. ``all_time``: the
    best posts of every saved post (``list_posts`` takes no bounds; its rank is
    the same cheap saved read), the numbers as far back as the plan reads
    (an all-time question hit the cap and the consultant asked the user for older
    ranges). ``refresh``: a data question's read — data over an hour
    old is refreshed first (the summary's read; the posts list then
    reads the fresh copy). Returns ``{"success": True, "summary", "top", "days",
    "top_days", "since", "until", "account", "freshness"}`` (``top_days`` 0 = all time;
    ``since``/``until``: the local days a named span covers, None for days back) or
    ``{"success": False, "error", ...}``.
    """
    missing = await needs_account(state)
    if missing:
        return missing
    if studio_caller(state) is None:
        return {"success": False, "error": "Unable to determine user."}
    caller, refresh, facts = await _refresh_plan(state, refresh)
    conn = str(state.get("social_connection_id"))
    no_views = _no_views(state)
    if all_time:
        period_args = {"days": await asyncio.to_thread(_plan_days, caller.user_id)}
    elif since:
        period_args = {"since": since, "until": until or None}
    else:
        span = days if isinstance(days, int) and not isinstance(days, bool) else DEFAULT_DAYS
        most = await asyncio.to_thread(_plan_days, caller.user_id)
        period_args = {"days": max(MIN_DAYS, min(span, most))}
    try:
        body = await run_op(
            "get_performance_summary", caller, connection_id=conn, refresh=refresh,
            compare_previous=True, **period_args,
        )
        period = body.get("period") or {}
        page = await run_op(
            "list_posts", caller, connection_id=conn, refresh=False, sort="engagement",
            limit=max(1, min(limit, TOP_MAX)) * 2,
            since=None if all_time else period.get("since"), until=None if all_time else period.get("until"),
        )
    except AccountDataError as exc:
        logger.info("[account_data] top refused: %s", exc.code)
        return {"success": False, "error": exc.code, "message": exc.message}
    no_views = no_views or body.get("views_available") is False
    span = (None, None)
    if since and not all_time:
        zone = _zone_named(period.get("tz")) or timezone.utc
        span = (_day(period.get("since"), zone),
                _day(period.get("until"), zone, end=True) or datetime.now(zone).date().isoformat())
    return {
        "success": True,
        "summary": summary_text(body, no_views),
        "top": _top_items(
            page, no_views, max(1, min(limit, TOP_MAX)),
            facts.get("zone") or _zone_named(period.get("tz")),
        ),
        "days": _period_days(period),
        "top_days": 0 if all_time else _period_days(period),
        "since": span[0],
        "until": span[1],
        "no_views": no_views,
        "account": _account(state),
        "freshness": freshness_facts(
            state, body.get("freshness"), facts.get("zone"), reconnect=bool(facts.get("reconnect")),
        ),
    }


async def read_received(state: Any, *, limit: int = RECEIVED_MAX, refresh: bool = False) -> dict:
    """The newest replies other people left under the user's own posts.

    ``refresh``: a data question's read (:func:`read_top`'s rule)."""
    missing = await needs_account(state)
    if missing:
        return missing
    if studio_caller(state) is None:
        return {"success": False, "error": "Unable to determine user."}
    caller, refresh, facts = await _refresh_plan(state, refresh)
    limit = max(1, min(int(limit or RECEIVED_MAX), RECEIVED_MAX))
    try:
        page = await run_op(
            "list_received_replies", caller, connection_id=str(state.get("social_connection_id")),
            unanswered_only=False, under_my_posts_only=True, limit=limit, refresh=refresh,
        )
    except AccountDataError as exc:
        logger.info("[account_data] received refused: %s", exc.code)
        return {"success": False, "error": exc.code, "message": exc.message}
    zone = facts.get("zone")
    replies = []
    for item in (page.get("items") or [])[:limit]:
        text = cap_text((item.get("text") or "").strip(), RECEIVED_TEXT)
        if not text:
            continue
        parent = (item.get("in_reply_to") or {}).get("text")
        replies.append({
            "text": text,
            "author": (item.get("author") or {}).get("username"),
            "posted_at": _day(item.get("posted_at"), zone),
            "on_post": cap_text((parent or "").strip(), RECEIVED_PARENT_TEXT) or None,
        })
    oldest = min((r["posted_at"] for r in replies if r["posted_at"]), default=None)
    days = DEFAULT_DAYS
    if oldest:
        today = datetime.now(zone or timezone.utc).date()
        days = max(1, (today - datetime.fromisoformat(oldest).date()).days + 1)
    return {
        "success": True, "replies": replies, "days": days, "account": _account(state),
        "freshness": freshness_facts(
            state, page.get("freshness"), facts.get("zone"), reconnect=bool(facts.get("reconnect")),
        ),
    }


# --------------------------------------------------------------------------- #
# The explicit "refresh my channel"
# --------------------------------------------------------------------------- #
def _start_channel_refresh(caller, connection_id: str, max_charge: Optional[float] = None) -> dict:
    """Start (or join, or hand back the cache of) one refresh of the user's channel.

    ``refresh.start_refresh(trigger="chat")`` behind ``gates.require_in_app_writer``
    — the read path's rule (``auto_refresh._start``). A refusal is a code:
    ``refresh_not_supported`` (LinkedIn: nothing to read, never charged),
    ``reconnect`` (a dead login, or no account id to read), ``credit_limit``,
    ``provider_busy`` (the X provider wall), ``refresh_active`` (a writing-profile
    rebuild holds the account), ``price_not_confirmed`` (a new run would cost more
    than ``max_charge``, the price the user confirmed: its ``price``), or the user
    gate's own code.
    """
    from zoneinfo import ZoneInfo

    from app.database import SessionLocal
    from app.mcp.errors import McpFailure
    from app.mcp.gates import require_in_app_writer
    from app.models.social_connection import SocialConnection
    from app.models.user import User
    from app.services.calendar_timezone import user_zone
    from app.services.guest_guard_core import AtCapacity
    from app.services.plan_limits import LimitExceeded
    from app.services.x_data import refresh, runs
    from app.services.x_data.classify import ARCHIVE_PLATFORMS

    db = SessionLocal()
    try:
        conn = db.query(SocialConnection).filter(
            SocialConnection.id == UUID(connection_id), SocialConnection.user_id == caller.user_id,
        ).first()
        if conn is None:
            return {"error": "not_found"}
        user_row = db.get(User, caller.user_id)
        zone = user_zone(user_row)[1] if user_row is not None else ZoneInfo("UTC")
        if conn.platform not in ARCHIVE_PLATFORMS:
            return {"error": refresh.RefreshNotSupported.code, "zone": zone}
        if _dead_token(conn):
            return {"error": "reconnect", "zone": zone}
        try:
            user = require_in_app_writer(db, caller)
            result = refresh.start_refresh(db, conn, trigger="chat", user=user, max_charge=max_charge)
        except refresh.PriceNotConfirmed as exc:
            return {"error": refresh.PriceNotConfirmed.code, "price": exc.price, "zone": zone}
        except McpFailure as exc:
            return {"error": exc.code, "zone": zone}
        except refresh.RefreshNotSupported:
            return {"error": refresh.RefreshNotSupported.code, "zone": zone}
        except runs.XUserIdMissing:
            return {"error": "reconnect", "zone": zone}
        except LimitExceeded as exc:
            db.rollback()
            if exc.code != "credit_limit":
                return {"error": exc.code, "zone": zone}
            from app.mcp.import_ops import price

            left = getattr(exc, "balance", 0.0)  # the plan's own wall: nothing left
            return {
                "error": "credit_limit", "zone": zone, "price": price(),
                "credits_available": left, "buy_url": buy_path(price(), left),
            }
        except AtCapacity:
            return {"error": "provider_busy", "zone": zone}
        except runs.ActiveRunConflict:
            return {"error": "refresh_active", "zone": zone}
        payload = result.payload()
        return {
            "zone": zone, "run_id": payload["run_id"], "cached": result.cached, "joined": result.joined,
            "trigger": result.run.trigger, "refreshed_at": payload["refreshed_at"],
            "next_free_at": payload["next_free_at"],
        }
    except ValueError:
        return {"error": "not_found"}
    finally:
        db.close()


def _refreshed_at(connection_id: str) -> Optional[str]:
    """The channel's freshness stamp now (``refresh.refreshed_at``), ISO."""
    from app.database import SessionLocal
    from app.mcp.common import iso
    from app.models.social_connection import SocialConnection
    from app.services.x_data import refresh

    db = SessionLocal()
    try:
        conn = db.get(SocialConnection, UUID(connection_id))
        return iso(refresh.refreshed_at(db, conn)) if conn is not None else None
    finally:
        db.close()


async def refresh_channel(state: Any, connection_id: Optional[str] = None,
                          account: Optional[dict] = None, max_charge: Optional[float] = None) -> dict:
    """Refresh the session's channel now — or say why not — for the chat to state.

    ``connection_id`` (and its ``account`` facts): another of the user's accounts than the
    session's (the Home chat's ``data`` refresh); its owner is checked there.
    ``max_charge``: the most a new run may cost — the price the user confirmed, 0 when
    none was (``price_not_confirmed`` past it, nothing started).
    Under an hour since the last refresh: ``status="cached"``, 0 credits. A
    refresh already running: joined, no new charge. Else 1 credit, charged when
    the data lands; waited for up to 25 s with THE poller
    (``tools_import._await_terminal``). ``status``: ``refreshed`` (``new`` per
    stream, ``credits_charged``), ``failed`` (0), ``running`` (still walking:
    charged when it lands) or ``cached``; a refusal is ``{"success": False,
    "error": <code>}`` (:func:`_start_channel_refresh`).
    """
    if connection_id is None:
        missing = await needs_account(state)
        if missing:
            return missing
    caller = studio_caller(state, refresh=True)
    if caller is None:
        return {"success": False, "error": "Unable to determine user."}
    conn_id = str(connection_id or state.get("social_connection_id"))
    started = await asyncio.to_thread(_start_channel_refresh, caller, conn_id, max_charge)
    zone = started.pop("zone", None)
    account = account or _account(state)
    if started.get("error"):
        out = {"success": False, "account": account, **started}
        if started["error"] in ("reconnect", "refresh_not_supported"):
            out["credits_charged"] = 0.0
        return out
    if started.get("cached"):
        return {
            "success": True, "status": "cached", "account": account, "credits_charged": 0.0,
            "refreshed_at": started["refreshed_at"],
            "refreshed_at_local": local_time(started["refreshed_at"], zone),
            "next_free_at_local": local_time(started.get("next_free_at"), zone),
        }
    from app.mcp import import_runs_ops
    from app.mcp.tools_import import _await_terminal
    from app.services.x_data.refresh import SUCCESS_STATUSES

    run_id = UUID(started["run_id"])
    body = await asyncio.to_thread(import_runs_ops.run_get, caller, run_id, False)
    body = await _await_terminal(caller, run_id, import_runs_ops.MAX_WAIT_S, body)
    out: dict = {"success": True, "account": account, "joined": bool(started.get("joined"))}
    if "result" not in body:
        stamp = started.get("refreshed_at")
        return {
            **out, "status": "running", "credits_charged": 0.0,
            "charge_when_done": 0.0 if started.get("joined") else 1.0,
            "refreshed_at": stamp, "refreshed_at_local": local_time(stamp, zone),
        }
    # Joined: the chat states a charge only for a run a chat read started (a
    # refresh pressed on the Data page is that page's, stated there).
    ours = started.get("trigger") == "chat"
    charged = charge_once(state, run_id, body.get("credits_charged")) if ours else 0.0
    if body.get("status") not in SUCCESS_STATUSES:
        if body.get("error_code") == "token_expired":
            return {"success": False, "account": account, "error": "reconnect", "credits_charged": 0.0}
        return {**out, "status": "failed", "credits_charged": 0.0,
                "reason": (body.get("result") or {}).get("error_label")}
    stamp = await asyncio.to_thread(_refreshed_at, conn_id)
    return {
        **out, "status": "refreshed", "new": body.get("new") or {}, "credits_charged": charged,
        "refreshed_at": stamp, "refreshed_at_local": local_time(stamp, zone),
    }


def format_top_block(result: dict) -> str:
    """The writer's history text for mode ``top``."""
    no_views = bool(result.get("no_views"))
    lines = ["The user's account numbers:", result.get("summary") or "", ""]
    top = result.get("top") or []
    if top:
        lines.append(
            "The user's best posts of the period, ranked by engagement"
            + (" (this network has no view counts)" if no_views else "") + ":"
        )
        for i, p in enumerate(top, 1):
            lines.append(f"{i}. [{p.get('posted_at') or 'undated'} · {p.get('media_type')} · {_numbers(p, no_views)}]")
            lines.append(f"   {p['text']}")
    else:
        lines.append("No posts with counts in this period.")
    return "\n".join(lines).strip()


def format_received_block(result: dict) -> str:
    """The writer's history text for mode ``received``: no author handles."""
    replies = result.get("replies") or []
    if not replies:
        return ""
    lines = ["Newest replies other people left under the user's posts:"]
    for i, r in enumerate(replies, 1):
        on = f" (on: {r['on_post']})" if r.get("on_post") else ""
        lines.append(f"{i}. {r['text']}{on}")
    return "\n".join(lines)


def record_sources(
    state: Any, account: dict, sources: list[dict], *, refreshed_at: Optional[str] = None,
) -> None:
    """Remember what account data this turn read, for the reply's source chip.

    Each entry is stamped with the wall-clock time the read ran — always before
    the reply it grounds — and bound to that reply by
    ``services/sessions/account_sources.attach_account_sources``. Each source
    carries ``refreshed_at``: when the account's data it read was last
    refreshed (the chip's "updated 21 Nov, 14:32").
    """
    if not account.get("account_id") or not sources:
        return
    log = list(state.get(SOURCES_LOG_KEY) or [])
    log.append({
        "ts": datetime.now(timezone.utc).timestamp(),
        "sources": [{**account, **s, "refreshed_at": refreshed_at} for s in sources],
    })
    state[SOURCES_LOG_KEY] = log[-SOURCES_LOG_CAP:]


def _stamp(result: dict) -> Optional[str]:
    return (result.get("freshness") or {}).get("refreshed_at")


def record_top(state: Any, result: dict) -> None:
    span = {k: result[k] for k in ("since", "until") if result.get(k)}
    sources = [{"kind": "performance", "days": result.get("days"), **span}]
    if result.get("top"):
        sources.append({"kind": "top_posts", "days": result.get("top_days", result.get("days")),
                        "count": len(result["top"]), **span})
    record_sources(state, result.get("account") or {}, sources, refreshed_at=_stamp(result))


def record_received(state: Any, result: dict) -> None:
    if result.get("replies"):
        record_sources(state, result.get("account") or {}, [{
            "kind": "received_replies", "days": result.get("days"), "count": len(result["replies"]),
        }], refreshed_at=_stamp(result))


__all__ = [
    "ANALYTICS_PATH", "AccountDataError", "ChatCaller", "RECEIVED_MAX", "TOP_MAX",
    "charge_once", "chat_caller", "format_received_block", "format_top_block", "freshness_facts", "local_time",
    "needs_account", "read_received", "read_top", "record_received", "record_top", "refresh_channel",
    "run_op", "studio_caller", "summary_text",
]
