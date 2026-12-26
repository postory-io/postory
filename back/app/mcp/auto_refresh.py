"""A read of data older than an hour refreshes the account first —, stated.

** (the account-data plan, rule 3):** chat
and AI apps read the cache free while the account's last successful refresh
is under an hour old (``x_data.refresh.CACHE_TTL``); older, the read refreshes
the account and its answer says so (product decisions 3.8: billed
like an update import was, stated, no separate yes).

**Which reads** — every read that attaches ``archive_freshness.freshness_block``
calls :func:`refresh_before_read` before it queries, and it refreshes only
when the read serves a stream a refresh walks (``x_data.classify
.refresh_streams``: posts, and received replies where the network has them):
``list_posts``, ``search_posts``, ``list_received_replies``,
``get_replies_to_answer``, ``get_voice_profile`` and ``get_performance_summary``
of posts (``get_post_stats`` reads saved data only, free). A read of the user's OWN replies
(``list_replies``, ``search_replies``, ``search_replies_by_parent``, a replies
performance summary) starts nothing and is free: a refresh does not fetch them,
so charging for one would buy that read nothing.

**The rule**, in :func:`_start`: the account the read resolves; its stamp
(``refresh.refreshed_at``) inside the hour → nothing runs, nothing is charged;
else ``refresh.start_refresh(trigger="mcp")`` — whose own fence hands back the
cache (a parallel read won), joins a live refresh (0 extra) or creates one
holding 1 credit. Postory's own chat runs these same read bodies as the user
(``caller.in_app``, ``agents/tools/account_data``): its refresh is
``trigger="chat"`` and passes ``gates.require_in_app_writer`` — the user state
without the AI-app switches (writes off, "pause AI access", a paused app), which
govern outside apps, not the user's own chat. An AI app's call is unchanged.
No credit → the read serves the archive and says a refresh
costs 1 credit (``no_credits``). Every other refusal (writes paused, a voice
rebuild holding the run slot, the X provider wall, a suspended account) skips
the refresh: the read answers from the archive with its ordinary block.

**Not refreshed:** a paging call (a ``cursor``: page 2 continues page 1's
archive), ``refresh=false`` (the caller's free read: ``declined``), and an app
without the import permission (it may not spend credits; its hint sends the
user to Postory).

**The wait** is ``tools_import._await_terminal``, THE poller, awaited between
one-read polls. Still walking at the deadline → ``refreshing`` with the run
id; the registry then withholds the old rows and answers ``status=pending``
with same-read retry arguments (:func:`pending_result`), and the retry joins
the same refresh at no extra charge. After 75 seconds it serves the marked
archive rather than trapping the model in retries.

**A read never fails because its refresh did**: every refusal and error
answers ``None`` and the read serves the archive; an unexpected error is
logged for product analytics first.
"""

from __future__ import annotations

import functools
import logging
from datetime import datetime, timezone
from typing import Optional
from uuid import UUID

import anyio.to_thread

from app.config import settings
from app.mcp import claude_catalog, import_runs_ops
from app.mcp.archive_freshness import _ACTION_WITH_SCOPE, REFRESHING_ACTION
from app.mcp.errors import McpFailure
from app.mcp.scopes import SCOPE_IMPORT
from app.plans import CREDIT_COST_CHANNEL_REFRESH
from app.edition_text import sold

logger = logging.getLogger(__name__)

#: The ``timeout_s`` every refreshing read declares: the longest wait plus room
#: for the read itself. The class defaults (15 s / 20 s) would cut the wait short.
TOOL_TIMEOUT_S = import_runs_ops.MAX_WAIT_S + 10


def _wait_s() -> int:
    """The configured wait, capped where ``_await_terminal`` caps it."""
    return max(0, min(int(settings.mcp_auto_refresh_wait_seconds or 0),
                      import_runs_ops.MAX_WAIT_S))


def _iso(value: datetime) -> str:
    return (value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value).isoformat()


def _start(caller, connection_id: Optional[UUID], streams: tuple) -> Optional[dict]:
    """Start (or join) the refresh this read needs, or ``None`` when it needs none.

    The account is resolved the way the read resolves it (``read_connections``
    over the platforms that serve its streams), so the refresh fills exactly
    the archive the read then serves.
    """
    from app.database import SessionLocal
    from app.mcp.accounts import stream_platforms
    from app.mcp.common import read_connections
    from app.mcp.gates import require_in_app_writer, require_writer
    from app.mcp.import_ops import price
    from app.services.guest_guard_core import AtCapacity
    from app.services.plan_limits import LimitExceeded, credits_remaining
    from app.services.x_data import refresh, runs
    from app.services.x_data.classify import refresh_streams

    db = SessionLocal()
    try:
        connection = read_connections(
            db, caller, connection_id, platforms=stream_platforms(streams)
        )[0]
        if not any(s in refresh_streams(connection.platform) for s in streams):
            return None
        if refresh.is_fresh(refresh.refreshed_at(db, connection)):
            return None  # the free cache
        in_app = bool(getattr(caller, "in_app", False))
        user = (require_in_app_writer if in_app else require_writer)(db, caller)
        try:
            result = refresh.start_refresh(
                db, connection, trigger="chat" if in_app else "mcp", user=user,
            )
        except LimitExceeded as exc:
            if exc.code != "credit_limit":
                raise
            db.rollback()
            balance = credits_remaining(db, user)
            return {"no_credits": True, "price": price(), "credits_available": balance}
        if result.cached:
            return None  # a parallel read refreshed it a moment ago
        run = result.run
        return {
            "run_id": run.id, "connection_id": connection.id,
            "started_at": _iso(run.started_at or run.created_at or datetime.now(timezone.utc)),
            "attached": result.joined,
            # What THIS read holds: its own run's hold, 0 when it joined one.
            # (Not `credits_charged`: a pending run has charged nothing yet.)
            "held": 0.0 if result.joined else float(run.credit_budget or 0),
        }
    except (McpFailure, LimitExceeded, AtCapacity, runs.ActiveRunConflict,
            runs.XUserIdMissing, refresh.RefreshNotSupported) as exc:
        # A gate said no: the archive answers as it is. A fact, not an error.
        logger.debug("MCP read refresh skipped: %s", getattr(exc, "code", exc))
        return None
    finally:
        db.close()


def _outcome(started: dict, body: dict) -> Optional[dict]:
    """What :func:`annotate` needs from the run as the wait left it."""
    from app.services.x_data.refresh import SUCCESS_STATUSES

    if started.get("no_credits"):
        return started
    run_id = str(started["run_id"])
    if "result" not in body:
        return {
            "run_id": run_id, "running": True,
            "connection_id": str(started["connection_id"]),
            "started_at": started["started_at"], "held": started["held"],
        }
    # The run's own charge, joined or not: a pending read's retry joins the run
    # its first call started, and that run's credit is what the user paid.
    charged = float(body.get("credits_charged") or 0)
    if body.get("status") not in SUCCESS_STATUSES:
        code = body.get("error_code")
        return {
            "run_id": run_id, "failed": True, "credits_charged": charged,
            "error_code": code, "reason": (body.get("result") or {}).get("error_label"),
        }
    return {"run_id": run_id, "new": body.get("new") or {}, "credits_charged": charged}


def refreshes_any(streams) -> bool:
    """Whether a refresh on any network walks one of ``streams``.

    The user's own replies are walked by none, so their reads never start one.
    """
    from app.services.x_data.classify import ARCHIVE_PLATFORMS, refresh_streams

    walked = {s for platform in ARCHIVE_PLATFORMS for s in refresh_streams(platform)}
    return bool(walked & set(streams))


async def refresh_before_read(
    caller, connection_id: Optional[UUID], streams, *, cursor: Optional[str] = None,
    refresh: bool = True, post_id: Optional[str] = None,
) -> Optional[dict]:
    """Refresh the account this read serves when its data is over an hour old.

    Returns what :func:`annotate` puts on the read's block, or ``None`` when no
    refresh was needed or none could start; ``{"declined": True}`` when the
    caller passed ``refresh=False`` (and could refresh). ``post_id`` is
    accepted for the callers' shape: a refresh fetches the account as a whole.
    Never raises (module docstring).
    """
    del post_id
    if cursor or not settings.mcp_auto_refresh_enabled or not refreshes_any(streams):
        return None
    if SCOPE_IMPORT not in (getattr(caller, "scopes", None) or ()):
        return None
    if claude_catalog.directory_request():
        return {"declined": True, "directory": True}  # a refresh costs a credit: nothing served there pays
    if not refresh:
        return {"declined": True}
    try:
        started = await anyio.to_thread.run_sync(
            functools.partial(_start, caller, connection_id, tuple(streams))
        )
        if started is None or started.get("no_credits"):
            return started
        # Deferred: `tools_import` is a tool module, and this one is imported by
        # the read tool modules the server registers beside it.
        from app.mcp.tools_import import _await_terminal

        wait_s = _wait_s()
        if started.get("attached") and wait_s:
            # A retry of a pending read: up to five more seconds than the first.
            wait_s = min(import_runs_ops.MAX_WAIT_S, wait_s + 5)
        body = await anyio.to_thread.run_sync(
            import_runs_ops.run_get, caller, started["run_id"], False
        )
        body = await _await_terminal(caller, started["run_id"], wait_s, body)
    except Exception:  # noqa: BLE001 — a read must not fail on its refresh
        logger.error(
            "MCP read refresh failed; serving the archive as it is",
            exc_info=True,
            extra={"failure_kind": "mcp_auto_refresh"},
        )
        return None
    return _outcome(started, body)


def _credit_words(amount) -> str:
    n = float(amount or 0)
    if n == 1:
        return "1 credit"
    return f"{n:g} credits"


def annotate(block: Optional[dict], outcome: Optional[dict]) -> None:
    """Put what the read's refresh did onto its ``freshness`` block, in place.

    Landed: ``refreshed`` (the run, new items per stream, ``credits_charged``)
    and a hint that states the charge. Failed: ``refreshed.failed`` with
    the run's ``error_code`` and ``reason``, that nothing was charged, and
    whether trying again helps. Still walking: ``refreshing`` with the run id and the
    credit it holds. No credit: ``refresh_needs_credit`` and the hint says a
    refresh costs 1 credit. Declined (``refresh=false``): the hint says the read
    was asked not to refresh, that newer items are missing, and the price of
    the same read with refresh=true.
    """
    if not block or not outcome:
        return
    hint = block.get("hint") if isinstance(block.get("hint"), str) else ""
    if outcome.get("declined"):
        said = claude_catalog.STALE_READ if outcome.get("directory") else REFRESH_OFF_ACTION
        block["hint"] = hint.replace(_ACTION_WITH_SCOPE, said)
        return
    if outcome.get("no_credits"):
        from app.mcp.links import buy_url, purchase_links_allowed

        block["refresh_needs_credit"] = {
            "price": outcome["price"], "credits_available": outcome.get("credits_available"),
            **({"buy_url": buy_url()} if buy_url() else {}),
        }
        block["hint"] = hint.replace(
            _ACTION_WITH_SCOPE, NO_CREDIT_ACTION if purchase_links_allowed() else CHATGPT_NO_CREDIT_ACTION,
        )
        return
    if outcome.get("running"):
        block["refreshing"] = {
            "run_id": outcome["run_id"], "connection_id": outcome["connection_id"],
            "started_at": outcome["started_at"], "credits_held": outcome["held"],
        }
        block["hint"] = hint.replace(_ACTION_WITH_SCOPE, REFRESHING_ACTION)
        block["hint_id"] = "refresh_running"
        return
    refreshed = {"run_id": outcome["run_id"], "credits_charged": outcome["credits_charged"]}
    if outcome.get("failed"):
        refreshed["failed"] = True
        for key in ("error_code", "reason"):
            if outcome.get(key):
                refreshed[key] = outcome[key]
        block["refreshed"] = refreshed
        block["hint"] = hint.replace(_ACTION_WITH_SCOPE, _failed_action(outcome))
        return
    refreshed["new"] = outcome["new"]
    block["refreshed"] = refreshed
    said = CHARGED_ACTION.format(credits=_credit_words(outcome["credits_charged"]))
    block["hint"] = f"{said} {hint}".strip()


#: A read called with ``refresh=false`` (``annotate``) on stale data: no refresh
#: was tried. It says newer items are missing and how to get them, or a daily
#: check on refresh=false answers an old, empty archive as "nothing new".
#: The price is
#: the refresh's own (``plans.CREDIT_COST_CHANNEL_REFRESH``, as ``import_ops.price``).
REFRESH_OFF_ACTION = (
    "This read was asked not to refresh, so this is the archive as of its last "
    "refresh: anything newer (new replies, posts, metrics) is not in it; tell the "
    "user when the data was last refreshed and that newer items are missing. The "
    "same read with refresh=true brings it up to date for "
    f"{_credit_words(CREDIT_COST_CHANNEL_REFRESH)}: offer it, do not run it unasked."
)
#: Landed: the charge is stated (product decisions 3.8). ``{credits}``: "1 credit".
CHARGED_ACTION = (
    "The account's data was older than an hour, so it was refreshed before "
    "this read; that refresh cost {credits} (refreshed.credits_charged)."
)
#: The run ended without data: 0 credits. ``{why}`` is the run's own label and
#: ``{next}`` what helps, by its code, so an app does not retry a refresh that
#: cannot succeed without knowing why.
FAILED_ACTION = (
    "A refresh was tried during this read and failed{why}. "
    + sold("Nothing was charged and this", "This") + " is the archive as it was. {next} Tell the user this and when the "
    "data was last refreshed."
)
_FAILED_NEXT = {
    "user_unavailable": (
        "Another refresh fails the same way until the account is public on X: it "
        "is protected, suspended or restricted there, so do not repeat it."
    ),
    "token_expired": (
        "Another refresh fails the same way until the user reconnects the "
        "account ({url})."
    ),
}
_FAILED_LATER = "Do not repeat it at once: one more try in a few minutes is enough."


def _failed_action(outcome: dict) -> str:
    """``FAILED_ACTION`` with the failed run's reason and what helps."""
    from app.mcp.links import accounts_url

    reason = outcome.get("reason")
    step = _FAILED_NEXT.get(outcome.get("error_code"), _FAILED_LATER)
    return FAILED_ACTION.format(
        why=f": {reason}" if reason else "", next=step.format(url=accounts_url()),
    )


#: No credit for the refresh this read needed.
NO_CREDIT_ACTION = (
    "A refresh costs 1 credit and this account has none left "
    "(refresh_needs_credit.buy_url), so this is the archive as it was. Tell "
    "the user when the data was last refreshed."
)
CHATGPT_NO_CREDIT_ACTION = (
    "A refresh costs 1 credit and this account has none left, "
    "so this is the archive as it was. Tell "
    "the user when the data was last refreshed."
)

PENDING_MAX_AGE_S = 75
_PENDING_NOTE = (
    "A refresh of this account is still running. This call returned no saved "
    "data; retry repeats the same read and is not charged again."
)


def pending_result(tool_name: str, arguments: dict, body):
    """Withhold stale rows during a bounded refresh.

    Every refreshing read attaches the same ``freshness`` block. The registry
    applies this after the tool returns, before the exact answer is logged and
    sent. At 75 seconds the archive is returned with its stale marker so a
    stuck worker cannot keep a model in a retry loop.
    """
    if not isinstance(body, dict) or arguments.get("refresh") is False:
        return body
    freshness = body.get("freshness")
    running = freshness.get("refreshing") if isinstance(freshness, dict) else None
    if not isinstance(running, dict) or not running.get("run_id"):
        return body
    started = running.get("started_at")
    if isinstance(started, str):
        try:
            at = datetime.fromisoformat(started)
            if at.tzinfo is None:
                at = at.replace(tzinfo=timezone.utc)
            if (datetime.now(timezone.utc) - at).total_seconds() >= PENDING_MAX_AGE_S:
                return body
        except ValueError:
            pass
    retry = {**arguments, "refresh": True}
    if running.get("connection_id"):
        retry["connection_id"] = running["connection_id"]
    return {
        "status": "pending",
        "note": _PENDING_NOTE,
        "freshness": {**freshness, "hint": _PENDING_NOTE},
        "retry": {"tool": tool_name, "arguments": retry},
    }


__all__ = [
    "TOOL_TIMEOUT_S", "annotate", "pending_result", "refresh_before_read",
]
