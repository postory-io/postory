"""A post's repeat and its Auto-plug through the MCP operations' own code.

* **repeat** — ``set_repeat``'s body (``mcp/post_automation_ops.set_repeat``: the engine
  ``services/posts/repeat``, the post locked, its refusals decided by the schedule path's own guards)
  as the user's own chat (``account_data.chat_caller``); ``until`` is the end of the
  named local day.
* **auto_plug** — ``set_auto_plug``'s body (``plugs.config`` / ``plugs.runs``): only the fields sent change,
  ``min_likes`` 0 removes it.

Each acts on the one post it names: a board post's saved draft (``saved_draft_id``: a board post
is saved once, then the chat acts on that draft), else a calendar post by its ``cal:`` id. A board post never
saved has no delivery to repeat or plug yet, so it is said, not saved behind the user's back. A refusal is
said in the chat's own words from its codes and named fields, never the operation's MCP wording (tool
names), and names only a next step the server takes (the refusals' own ``hint_id``s). No Undo card:
the inverse is the same action (stop the repeat, remove the Auto-plug), and copies a series made or a plug
that already fired stay (``test_mcp_rest_parity.CHAT_ONLY``).
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import date, datetime, time, timedelta
from typing import Any, AsyncIterator, Callable, Optional, Union

from google.adk.events import Event

from app.agents.graph.agent_v2.actions import AutoPlugAction, RepeatAction
from app.agents.graph.agent_v2.adapters import ActionResult
from app.agents.graph.agent_v2.edit_adapters import NOT_FOUND_LINE
from app.agents.graph.agent_v2.media_data_adapters import _said, _where
from app.agents.graph.agent_v2.refs import resolve

logger = logging.getLogger(__name__)

#: RepeatAction.every -> set_repeat's interval, and how it is said.
INTERVALS = {"day": ("1d", "every day"), "3_days": ("3d", "every 3 days"), "week": ("1w", "every week"),
             "2_weeks": ("2w", "every 2 weeks"), "month": ("1m", "every month"), "stop": ("off", "")}
FAILED_LINE = "That couldn't be set this time. Nothing changed."


class _Refused(Exception):
    def __init__(self, code: str, message: str, fields: Optional[dict] = None) -> None:
        super().__init__(message)
        self.code, self.message, self.fields = code, message, fields or {}


def _call(fn: Callable, *args: Any) -> dict:
    """The operation's body on a worker thread; its refusal (ours or the engine's coded one) as :class:`_Refused`."""
    from app.mcp.errors import McpFailure
    from app.services.coded_http_error import CodedHTTPException
    from app.services.plan_limits import LimitExceeded
    from app.services.turn_credits import limit_line

    try:
        return fn(*args)
    except McpFailure as exc:
        raise _Refused(exc.code, exc.message, exc.fields) from exc
    except CodedHTTPException as exc:
        raise _Refused(exc.code or "refused", str(exc.detail), dict(getattr(exc, "fields", None) or {})) from exc
    except LimitExceeded as exc:  # the plan has no repeats or Auto-plugs
        raise _Refused(exc.code, limit_line(exc)) from exc


async def _post(ctx: Any, ref: str, made: dict) -> tuple[Optional[str], str, str]:
    """``(post id, how it is named, refusal code)`` of the one post ``ref`` names (module docstring)."""
    state = ctx.state
    targets = await resolve(state, [ref], made, on_board=False)
    if targets.code or len(targets.board) + len(targets.calendar) != 1:
        return None, "", targets.code or "not_found"
    if targets.calendar:
        return targets.calendar[0], "that post", ""
    board_id = targets.board[0]
    post = next((p for p in state.get("posts") or [] if isinstance(p, dict) and str(p.get("id")) == board_id), {})
    saved = str(post.get("saved_draft_id") or "")
    return (saved or None), _where(state, board_id), "" if saved else "not_saved"


def _local(value: Optional[str]) -> str:
    """An ISO time at the user's offset, said as "Fri 6 Dec at 09:00"."""
    try:
        at = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return ""
    return f"{at:%a} {at.day} {at:%b} at {at:%H:%M}"


def _until(state: Any, day: str) -> Optional[datetime]:
    """The end of the named local day (the last moment a copy may fall), or None."""
    from app.agents.graph.pipeline.schedule_ops import chat_zone

    if not day.strip():
        return None
    try:
        start = date.fromisoformat(day.strip())
    except ValueError:
        return None
    return datetime.combine(start + timedelta(days=1), time(0), tzinfo=chat_zone(state)) - timedelta(seconds=1)


def repeat_refusal_line(exc: _Refused, where: str) -> str:
    """``set_repeat``'s refusal said in the chat (module docstring): by its code and ``hint_id``, the step it
    names one the server takes."""
    fields = exc.fields
    hint = fields.get("hint_id") or fields.get("message_id")
    account = fields.get("account") or "its account"
    if hint == "schedule_then_repeat":
        return f"{where.capitalize()} isn't scheduled yet: a repeat starts from its scheduled time. Schedule it " \
               "first, then ask me to repeat it."
    if hint == "account_gate_then_repeat":
        issues = " ".join(str(i.get("message") or "").strip() for i in fields.get("issues") or [] if i.get("message"))
        link = f" Reconnect it here: {fields['reconnect_url']}" if fields.get("reconnect_url") else ""
        return f"{where.capitalize()} can't be scheduled on {account} as it is, and a repeat starts from a " \
               f"scheduled post. {issues}{link}".rstrip()
    if hint == "duplicate_then_repeat":
        return f"{where.capitalize()} went out with Publish now, and a repeat starts from a scheduled post. I can " \
               "make a copy of it and schedule that; the copy can then repeat."
    if hint == "poll_task_then_repeat":
        return f"{where.capitalize()} is being published right now, and a repeat starts from a scheduled post. " \
               "Ask me again once it's out."
    if hint == "account_choice_then_repeat":
        return f"{where.capitalize()} has no account to go to yet: tell me which account to schedule it on, then " \
               "I can repeat it."
    if exc.code == "draft_archived":
        return f"{where.capitalize()} is archived: restore it first, then schedule it."
    if exc.code == "partial_delivery":
        return f"{where.capitalize()} already has thread parts live on {account}: retry that send first."
    if fields.get("source_post_id"):
        return f"{where.capitalize()} is one copy of a repeating series: the repeat is set on its original post."
    if exc.code == "repeat_until_before_first":
        first = _local(fields.get("first_occurrence_at"))
        return f"That end date comes before the first copy{f' ({first})' if first else ''}: pick a later day."
    if fields.get("field") == "until":
        return "The repeat's last day must be in the future."
    if exc.code == "not_found":
        return NOT_FOUND_LINE
    return exc.message or FAILED_LINE


async def run_repeat(ctx: Any, action: RepeatAction, made: dict) -> AsyncIterator[Union[Event, ActionResult]]:
    from app.agents.tools.account_data import chat_caller
    from app.mcp.post_automation_ops import set_repeat

    state = ctx.state
    post_id, where, code = await _post(ctx, action.target, made)
    if code == "not_saved":
        text = f"{where.capitalize()} isn't scheduled yet: a repeat starts from its scheduled time. Schedule it " \
               "first, then ask me to repeat it."
        yield ActionResult(ok=False, noop=True, text=await _said(state, text), code=code)
        return
    if not post_id:
        yield ActionResult(ok=False, noop=True, text=NOT_FOUND_LINE, code=code or "not_found")
        return
    interval, said = INTERVALS[action.every]
    until = None if interval == "off" else _until(state, action.until)
    try:
        body = await asyncio.to_thread(_call, set_repeat, chat_caller(state), uuid.UUID(post_id), interval, until)
    except _Refused as exc:
        logger.info("[GRAPH:v2] repeat %s refused: %s %s", post_id, exc.code, exc.fields.get("hint_id") or "")
        yield ActionResult(ok=False, noop=True, text=await _said(state, repeat_refusal_line(exc, where or "that post")),
                           code=exc.code)
        return
    repeat = body.get("repeat") or {}
    logger.info("[GRAPH:v2] repeat %s: %s", post_id, interval)
    if interval == "off":
        text = f"{where.capitalize()} doesn't repeat any more; the copies already made stay."
    else:
        last = _local(repeat.get("until_local"))
        nxt = _local(repeat.get("next_occurrence_at_local"))
        text = (f"{where.capitalize()} repeats {said} now{f' until {last}' if last else ''}: each copy is a new "
                f"post on the same accounts{f', the next one {nxt}' if nxt else ''}.")
        if repeat.get("paused_by_post_id"):
            text += " It's paused now: its latest copy is a draft that isn't scheduled. Schedule or delete that draft " \
                    "and the next copies follow."
        if repeat.get("warnings"):
            text += " X refuses a post identical to a recent one, so a copy on X may be refused."
    yield ActionResult(ok=True, noop=True, text=await _said(state, text))


def plug_refusal_line(exc: _Refused, where: str) -> str:
    """``set_auto_plug``'s refusal said in the chat (module docstring)."""
    fields = exc.fields
    reason = fields.get("reason")
    if reason == "reply_post":
        return "A reply takes no Auto-plug."
    if reason == "already_sent":
        return f"{where.capitalize()} went out without an Auto-plug and has nothing left to send, so a plug would " \
               "never run."
    if reason == "no_account":
        return f"None of {where}'s accounts would run an Auto-plug."
    if fields.get("hint_id") == "restore_archived":
        return f"{where.capitalize()} is archived: restore it first."
    if exc.code == "auto_plug_reply_too_long" and fields.get("limit"):
        return f"The reply is {fields.get('count')} characters, and @{fields.get('handle')}'s network takes " \
               f"{fields['limit']}."
    if fields.get("field") == "min_likes":
        return f"{where.capitalize()} has no Auto-plug yet: say how many likes should set it off."
    if exc.code == "not_found":
        return NOT_FOUND_LINE
    return exc.message or FAILED_LINE


def plug_line(where: str, plug: Optional[dict]) -> str:
    """What the post's Auto-plug is now, plainly."""
    if not plug or plug.get("min_likes") is None:
        return f"{where.capitalize()} has no Auto-plug now."
    hours = int(plug.get("window_minutes") or 1440) // 60
    does = " and ".join(d for d in (f"replies “{plug['reply']}”" if plug.get("reply") else "",
                                     "reposts it" if plug.get("repost") else "") if d)
    line = (f"Auto-plug on {where}: once it gets {plug['min_likes']} likes within {hours} hours of going out, "
            f"Postory {does or 'does nothing'}")
    line += "" if line.endswith((".”", "!”", "?”")) else "."
    idle = [a.get("label") for a in plug.get("accounts") or [] if not a.get("runs")]
    if idle and len(idle) < len(plug.get("accounts") or []):
        line += f" It won't run on {', '.join(str(a) for a in idle)}."
    return line


async def run_auto_plug(ctx: Any, action: AutoPlugAction, made: dict) -> AsyncIterator[Union[Event, ActionResult]]:
    from app.agents.tools.account_data import chat_caller
    from app.mcp.post_automation_ops import set_auto_plug

    state = ctx.state
    post_id, where, code = await _post(ctx, action.target, made)
    if code == "not_saved":
        text = f"{where.capitalize()} isn't saved yet: save it to your drafts or schedule it, then ask me again."
        yield ActionResult(ok=False, noop=True, text=await _said(state, text), code=code)
        return
    if not post_id:
        yield ActionResult(ok=False, noop=True, text=NOT_FOUND_LINE, code=code or "not_found")
        return
    changes = {"min_likes": action.min_likes,
               "window_minutes": action.within_hours * 60 if action.within_hours else None,
               "reply": action.reply, "repost": action.repost}
    try:
        body = await asyncio.to_thread(_call, set_auto_plug, chat_caller(state), uuid.UUID(post_id), changes)
    except _Refused as exc:
        logger.info("[GRAPH:v2] auto_plug %s refused: %s %s", post_id, exc.code, exc.fields.get("reason") or "")
        yield ActionResult(ok=False, noop=True, text=await _said(state, plug_refusal_line(exc, where or "that post")),
                           code=exc.code)
        return
    logger.info("[GRAPH:v2] auto_plug %s: %s", post_id, body.get("message"))
    yield ActionResult(ok=True, noop=True, text=await _said(state, plug_line(where or "that post",
                                                                               body.get("auto_plug"))))


__all__ = ["INTERVALS", "plug_line", "plug_refusal_line", "repeat_refusal_line", "run_auto_plug", "run_repeat"]
