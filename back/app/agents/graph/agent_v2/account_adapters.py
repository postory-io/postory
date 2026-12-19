"""The ``accounts`` action: the chat's "Write for", the default new posts are written for.

The accounts named (ids the user named by @handle, else a network's account: the chat's own there, else
the user's one there; several and none in the chat: asked which) are added to, taken off, or made the chat's
default through ``account_set.set_default`` — the same writer "Write for" uses. No post moves: each owns its
accounts (the board is pinned first). The runner records the default from before: "undo" puts it back.
"""

from __future__ import annotations

import logging
from typing import Any, AsyncIterator, Optional, Union

from google.adk.events import Event

from app.agents.graph.agent_v2.actions import AccountsAction
from app.agents.graph.agent_v2.adapters import ActionResult

logger = logging.getLogger(__name__)


def _pick(state: Any, action: AccountsAction, chat: list[str]) -> tuple[list[str], Optional[str]]:
    """The account ids the action names, or the line asking which one."""
    from app.agents.shared.connected_accounts import connected_accounts
    from app.agents.shared.networks import account_handle, canonical_platform, network_name

    accounts = connected_accounts(state)
    ids = [str(a) for a in action.accounts]
    for name in [] if action.accounts else action.networks:
        network = canonical_platform(name)
        on = [a for a in accounts if canonical_platform(a.get("platform")) == network]
        mine = [str(a.get("id")) for a in on if str(a.get("id")) in chat]
        if mine or action.mode == "remove":
            ids += mine
        elif len(on) == 1:
            ids.append(str(on[0].get("id")))
        elif not on:
            return [], (f"You have no {network_name(network)} account connected — connect one on the Channels "
                        "page, then ask me again.")
        else:
            handles = ", ".join(h for a in on if (h := account_handle(a.get("platform"), a.get("username"))))
            return [], f"Which {network_name(network)} account should this chat write for: {handles}?"
    return list(dict.fromkeys(ids)), None


def _apply(user_id: str, work: dict, kwargs: dict):
    from app.database import SessionLocal
    from app.models.user import User
    from app.services.sessions.account_set import set_default

    db = SessionLocal()
    try:
        user = db.query(User).filter(User.id == user_id).first()
        return set_default(db, user, work, **kwargs)
    finally:
        db.close()


async def run_accounts(ctx: Any, action: AccountsAction, made: dict) -> AsyncIterator[Union[Event, ActionResult]]:
    from app.agents.graph.pipeline.schedule_setup_ops import _setup_text
    from app.agents.graph.reply_language import localize_reply
    from app.services.loop_safe_locks import run_off_loop
    from app.services.sessions.account_set import CHAT_KEYS, SetRefused
    from app.services.sessions.accounts import MAX_CHAT_ACCOUNTS, chat_account_ids

    state = ctx.state
    chat = chat_account_ids(state)
    named, ask = _pick(state, action, chat)
    if ask:
        yield ActionResult(ok=False, noop=True, text=await localize_reply(state, ask), code="needs_account")
        return
    if action.mode == "add":
        kwargs: dict[str, Any] = {"add": named}
    elif action.mode == "remove":
        kwargs = {"remove": named}
    else:
        kwargs = {"ids": [c for c in chat if c in named] + [a for a in named if a not in chat]}
    plain = state.to_dict() if hasattr(state, "to_dict") else dict(state)
    work = {**plain, "posts": list(plain.get("posts") or []), "archived_posts": list(plain.get("archived_posts") or [])}
    result: dict[str, Any] = {"op": "set_accounts", "connection_ids": chat}
    try:
        change = await run_off_loop(_apply, str(state.get("_user_id")), work, kwargs)
    except SetRefused as exc:
        result.update(ok=False, code=exc.code, params={"max": MAX_CHAT_ACCOUNTS, "count": exc.fields.get("count"),
                                                       "chat": True})
        text = (_setup_text(state, result) if exc.code in ("last_account", "too_many_accounts") else None) \
            or exc.message
        yield ActionResult(ok=False, noop=True, text=await localize_reply(state, text), code=exc.code)
        return
    for key in (*CHAT_KEYS, "posts", "archived_posts"):
        if work.get(key) != plain.get(key):
            state[key] = work.get(key)
    result.update(ok=True, code="chat_accounts_set" if change.changed else "chat_accounts_unchanged",
                  connection_ids=change.ids,
                  params={"mode": action.mode, "added": change.added, "removed": change.removed,
                          **({"absent": [a for a in named if a not in chat]} if action.mode == "remove" else {}),
                          **({"present": [a for a in named if a in chat]} if action.mode == "add" else {})})
    text = _setup_text(state, result) or ""
    logger.info("[GRAPH:v2] accounts %s %s -> %s", action.mode, chat, change.ids)
    yield ActionResult(ok=True, noop=not change.changed, text=await localize_reply(state, text) if text else "",
                       code=result["code"])


__all__ = ["run_accounts"]
