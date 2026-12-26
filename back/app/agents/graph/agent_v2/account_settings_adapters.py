"""One account's settings the chat changes, each with its receipt card and Undo.

* **posting_times** — the account's weekly posting times, their switch and its finisher:
  ``update_publish_settings``' body (``mcp/publish_settings_ops.update``: the request models, then the one
  engine ``publish/account_prefs.apply`` the account page and the composer save through), read first with
  ``get_publish_settings``' body. The action names times to add or take off (or clear, or the defaults);
  code builds the whole list from the saved one, never the model.
* **manage set_instructions** of an account's ``bio``, ``writing_profile`` or ``posting_language`` — the
  account page's own write (``settings_changes.account_page_change`` -> ``account_voice.save_settings``, as
  ``update_instructions``).

Either is a ``settings_change`` card (``settings_changes``: its Undo puts back exactly what was there, while the
account still holds what the change wrote), worded and logged by ``manage_finalize`` as ``set_voice``'s is.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any, AsyncIterator, Optional, Union

from google.adk.events import Event

from app.agents.graph.agent_v2.actions import ManageAction, PostingTimesAction
from app.agents.graph.agent_v2.adapters import ActionResult, _Step, run_step

logger = logging.getLogger(__name__)

#: SlotAsk.days -> weekdays (0 Monday).
DAYS = {"mon": (0,), "tue": (1,), "wed": (2,), "thu": (3,), "fri": (4,), "sat": (5,), "sun": (6,),
        "weekdays": (0, 1, 2, 3, 4), "weekend": (5, 6), "every_day": tuple(range(7))}
UNCHANGED_LINE = "The posting times for {account} are like that already."
#: A change approved for an account disconnected since its card was shown.
GONE_LINE = "That account is no longer connected, so nothing was changed."


async def _card_reply(ctx: Any, setting: Optional[dict] = None, failure: str = "", ask: str = "",
                      ) -> AsyncIterator[Union[Event, ActionResult]]:
    """The change's card (or its refusal or question) through ``manage_finalize``, as a settings op's."""
    from app.agents.graph.manage_finalize import manage_finalize_node
    from app.agents.shared.constants import SETTINGS_CHANGES_KEY

    state = ctx.state
    state["_turn_intent"] = "MANAGE"
    cards = [{"kind": "settings_change", "offer_id": uuid.uuid4().hex, "setting": setting}] if setting else []
    state[SETTINGS_CHANGES_KEY] = {"cards": cards, "failures": [failure] if failure else [],
                                   "asks": [ask] if ask else []}
    final = _Step()
    async for event in run_step(manage_finalize_node, ctx, {"done": len(cards), "failed": int(bool(failure)),
                                                            "kind": "settings"}, final):
        yield event
    yield ActionResult(ok=bool(cards), noop=True, text=final.message,
                       code="" if cards else ("needs_account" if ask else "refused"))


def _is_id(value: str) -> bool:
    try:
        return bool(uuid.UUID(str(value or "").strip()))
    except ValueError:
        return False


def _account(state: Any, account: str) -> tuple[Optional[str], str]:
    """The account whose id the action names, else the chat's account, or the question to ask, listing the
    user's accounts (``account_reads.pick_account``: no handle or network word is read). An id not in
    their list was there when the change was offered (``validate``): it is gone (:data:`GONE_LINE`), not asked."""
    from app.agents.graph.agent_v2.account_reads import pick_account
    from app.agents.shared.connected_accounts import connected_accounts, connected_known

    connection, _refused = pick_account(state, account)
    if connection:
        return connection, ""
    accounts = connected_accounts(state)
    if _is_id(account) and connected_known(state):
        return None, GONE_LINE
    if not accounts:
        return None, "You have no account connected for that."
    listed = ", ".join(f"{a.get('platform')} @{a.get('username')}" if a.get("username") else str(a.get("platform"))
                       for a in accounts)
    return None, f"Which account? You have {listed}."


def _clock(text: str) -> str:
    hours, minutes = text.strip().split(":")
    return f"{int(hours):02d}:{int(minutes):02d}"


def publish_changes(action: PostingTimesAction, before: dict) -> dict:
    """``update_publish_settings``' changes from the action and the saved settings ``before`` (module
    docstring): the whole slot list only when times are added, taken off, cleared or set back."""
    changes: dict[str, Any] = {"slots_enabled": action.on, "finisher_text": action.finisher_text,
                               "finisher_enabled": action.finisher_on,
                               "finisher_min_parts": action.finisher_min_parts}
    if action.finisher_delay_minutes is not None:
        changes["finisher_delay_seconds"] = max(0, action.finisher_delay_minutes) * 60
    if action.defaults:
        changes["slots"] = []
    elif action.add or action.remove or action.clear:
        saved = {(int(s["weekday"]), str(s["time"])) for s in (before.get("slots") or {}).get("weekly") or []}
        slots = set() if action.clear else saved
        slots -= {(d, _clock(s.time)) for s in action.remove for d in DAYS[s.days]}
        slots |= {(d, _clock(s.time)) for s in action.add for d in DAYS[s.days]}
        changes["slots"] = [{"weekday": d, "time": t} for d, t in sorted(slots)]
    return changes


def refusal_line(exc: Any, account: str) -> str:
    """``update_publish_settings``' refusal in the chat's words, by its code and named field."""
    fields = getattr(exc, "fields", None) or {}
    if exc.code == "capability_unsupported":
        return f"{account} has no finisher: its network sends no reply chain."
    if fields.get("field") == "finisher_text" and fields.get("limit"):
        return f"The finisher is {fields.get('count')} characters, and {account} takes {fields['limit']}."
    if fields.get("field") == "finisher_text":
        return "A finisher needs its text before it can be turned on."
    return exc.message


def _label(connection_id: str) -> str:
    """"X @handle", as the settings cards name an account (``settings_changes.account_label``)."""
    from app.database import SessionLocal
    from app.models.social_connection import SocialConnection
    from app.services.settings_changes import account_label

    db = SessionLocal()
    try:
        conn = db.get(SocialConnection, uuid.UUID(connection_id))
        return account_label(conn) if conn is not None else ""
    finally:
        db.close()


def _posting_times(caller: Any, connection_id: str, action: PostingTimesAction) -> tuple[Optional[dict], str]:
    """``(card setting, refusal)`` of the change on one worker thread (module docstring)."""
    from app.mcp.errors import McpFailure
    from app.mcp.publish_settings_ops import read, update
    from app.services.settings_changes import posting_times_setting

    conn = uuid.UUID(connection_id)
    try:
        before = read(caller, conn)
    except McpFailure as exc:
        return None, exc.message
    label = _label(connection_id) or str(before.get("label") or "the account")
    try:
        after = update(caller, conn, publish_changes(action, before))
    except McpFailure as exc:
        return None, refusal_line(exc, label)
    if not after.get("changed"):
        return None, UNCHANGED_LINE.format(account=label)
    return posting_times_setting(connection_id, label, before, after), ""


async def run_posting_times(ctx: Any, action: PostingTimesAction, made: dict,
                            ) -> AsyncIterator[Union[Event, ActionResult]]:
    from app.agents.tools.account_data import chat_caller

    state = ctx.state
    connection, ask = _account(state, action.account)
    if not connection:
        async for item in _card_reply(ctx, ask=ask or "Which account?"):
            yield item
        return
    setting, refusal = await asyncio.to_thread(_posting_times, chat_caller(state), connection, action)
    logger.info("[GRAPH:v2] posting_times %s: %s", connection, "changed" if setting else refusal[:80])
    async for item in _card_reply(ctx, setting, failure=refusal):
        yield item


async def run_page_field(ctx: Any, action: ManageAction) -> AsyncIterator[Union[Event, ActionResult]]:
    """``set_instructions`` of an account's bio, writing profile or posting language (module docstring)."""
    from app.database import SessionLocal
    from app.models.user import User
    from app.services import settings_changes as changes

    state = ctx.state
    connection, ask = _account(state, action.account)
    if not connection:
        async for item in _card_reply(ctx, ask=ask or "Which account?"):
            yield item
        return

    def change() -> dict:
        db = SessionLocal()
        try:
            user = db.get(User, uuid.UUID(str(state.get("_user_id"))))
            if user is None:
                raise changes.SettingRefused("no_user", "I couldn't read your settings.")
            return changes.account_page_change(db, user, connection, action.section, action.text)
        finally:
            db.close()

    try:
        setting = await asyncio.to_thread(change)
    except changes.SettingRefused as exc:
        async for item in _card_reply(ctx, failure=exc.message):
            yield item
        return
    if setting.get("reading"):  # a language given back: the page's read of it from the posts, now
        from app.services.account_voice import read_card_language

        task = asyncio.ensure_future(read_card_language(connection))
        _READS.add(task)
        task.add_done_callback(_READS.discard)
    async for item in _card_reply(ctx, setting):
        yield item


#: Language reads started by a change, held until they end.
_READS: set = set()


__all__ = ["DAYS", "publish_changes", "refusal_line", "run_page_field", "run_posting_times"]
