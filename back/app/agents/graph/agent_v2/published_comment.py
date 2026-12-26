"""The chat's ``published`` comment and stop: the user's own comment under a post that already went out, and ending
what of a post still waits (``services/publish/stop_waiting``: that comment, a thread's next parts, an upload).

``comment_on_published_post``'s body (``mcp/published_post_ops.comment``: the web dialog's
``live_comment.add_comment``) on every account the post is live on, or the named ones. No network is
called here (the publisher sends the comment at its time), so the agent-worker runs it itself. The reply is code's:
when it goes out where, and which account takes none and why.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

from app.agents.graph.agent_v2 import post_link_adapters as pla
from app.agents.graph.agent_v2.actions import PublishedAction
from app.agents.graph.agent_v2.adapters import ActionResult

logger = logging.getLogger(__name__)


def _reasons(rows: list) -> str:
    """"LinkedIn Jane: LinkedIn takes no first comment." of each account with a reason."""
    why = [f"{pla._who(d)}: {d.get('reason')}" for d in rows if isinstance(d, dict) and d.get("reason")]
    text = "; ".join(why)
    return text if not text or text.endswith((".", "!", "?")) else f"{text}."


def _comment(caller, post_id: str, accounts: list[str], text: str, delay_minutes: int) -> dict:
    from app.mcp import published_post_ops

    return published_post_ops.comment(caller, uuid.UUID(post_id), text, delay_minutes * 60, [],
                                      [uuid.UUID(a) for a in accounts])


def comment_line(state: Any, body: dict, where: str) -> str:
    """A queued comment: when it goes out and where, then who takes none."""
    added = body.get("added") or []
    times: dict[str, list[str]] = {}
    for d in added:
        times.setdefault(pla._when(state, d.get("goes_out_at")), []).append(pla._who(d))
    goes = "; ".join(f"{', '.join(who)} at {at}" for at, who in times.items())
    lines = [f"Your comment goes out under {where}: {goes}. Until then you can stop it here or in the post's menu."]
    if skipped := _reasons(body.get("skipped") or []):
        lines.append(f"Not added on {skipped}")
    return "\n".join(lines)


def comment_refusal_line(exc: pla._Refused, where: str) -> tuple[str, dict]:
    if exc.code == "comment_not_possible":
        why = _reasons(exc.fields.get("deliveries") or [])
        return (f"I can't add a comment under {where} now — {why}" if why
                else f"{where.capitalize()} never went out, so there's no live post to comment on."), {}
    if exc.code == "not_found":
        return f"{where.capitalize()} didn't go out on that account.", {}
    if exc.code in ("internal_error", "timeout"):
        return pla.FAILED_LINE, {}
    link = {pla._LINK: str(exc.fields["reconnect_url"])} if exc.fields.get("reconnect_url") else {}
    text = exc.message or pla.FAILED_LINE
    return (f"{text} {pla._LINK}" if link else text), link


#: What a stop ended, by ``stop_waiting``'s kind: the line's start, its accounts, its end.
_STOPPED = {
    "comment": "the comment under {where} won't go out on {who}",
    "part": "the rest of {where} won't go out on {who}; the parts already live stay",
    "upload": "{where} won't go out on {who}: nothing was posted there",
}


def stopped_line(body: dict, where: str) -> str:
    """What was stopped where, then where it was already on its way (``schedule_finalize`` says it too)."""
    stopped, sending = (body.get(k) or [] for k in ("stopped", "sending"))
    if not stopped and not sending:
        return f"Nothing of {where} is waiting to go out, so there was nothing to stop."
    lines = []
    for kind, text in _STOPPED.items():
        if who := ", ".join(pla._who(d) for d in stopped if d.get("what") == kind):
            lines.append(f"Stopped: {text.format(where=where, who=who)}.")
    if sending:
        lines.append(f"On {', '.join(pla._who(d) for d in sending)} it was already being sent, so it may still go out.")
    return " ".join(lines)


async def run_comment(ctx: Any, action: PublishedAction, post_id: str, where: str) -> ActionResult:
    from app.agents.tools.account_data import chat_caller
    from app.mcp import published_post_ops

    state, stop = ctx.state, action.op == "stop"
    try:
        body = await asyncio.to_thread(
            pla._call, *((published_post_ops.stop, chat_caller(state), uuid.UUID(post_id),
                          [uuid.UUID(a) for a in action.accounts]) if stop else
                     (_comment, chat_caller(state), post_id, action.accounts, action.text, action.delay_minutes)))
    except pla._Refused as exc:
        logger.info("[GRAPH:v2] published %s %s refused: %s", action.op, post_id, exc.code)
        text, verbatim = comment_refusal_line(exc, where)
        return ActionResult(ok=False, noop=True, text=await pla._said(state, text, verbatim), code=exc.code)
    logger.info("[GRAPH:v2] published %s %s: done", action.op, post_id)
    text = stopped_line(body, where) if stop else comment_line(state, body, where)
    return ActionResult(ok=True, noop=True, text=await pla._said(state, text))


__all__ = ["comment_line", "comment_refusal_line", "run_comment", "stopped_line"]
