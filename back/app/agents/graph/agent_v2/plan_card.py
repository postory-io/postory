"""The Plan card of a v2 turn that only read the calendar.

"What's planned this week?" and "when are my free slots?" are answered by the read tools
``get_calendar`` / ``get_free_slots``, so no node of the turn builds the ``plan`` card that opens the
work panel's Plan tab. :func:`plan_card_after_reads` (an ``after_model_callback``) logs it on the
turn's reply, read from this turn's tool results alone, never from words: one card
covering every successful read, by ``schedule_cards.build_cards``. None when nothing was shown (a
failed read, posting slots off, no slot free) and in an AI app's run; none in a turn whose batch was
accepted either (its receipts open their own place): that turn has no text reply of the agent's
(``apply_tool.skip_reply_after_actions``; text beside the call comes with a tool call).
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Optional

from app.agents.graph.schedule_cards import build_cards, log_cards
from app.agents.tools.data_tools import chat_clock, get_calendar, get_free_slots


def _calendar_days(response: dict) -> list[date]:
    return [date.fromisoformat(response[key]) for key in ("from", "to")]


def _slot_days(response: dict, zone) -> list[date]:
    return [datetime.fromisoformat(slot).astimezone(zone).date() for slot in response.get("slots_local") or []]


def _reads(session: Any, invocation_id: Optional[str]) -> list[tuple[str, dict]]:
    """This turn's successful calendar and slots reads: (tool name, result)."""
    names = (get_calendar.__name__, get_free_slots.__name__)
    return [(result.name, result.response)
            for event in getattr(session, "events", None) or [] if event.invocation_id == invocation_id
            for result in event.get_function_responses()
            if result.name in names and (result.response or {}).get("success") is True]


def plan_result(state: Any, reads: list[tuple[str, dict]], zone) -> Optional[dict]:
    """What ``reads`` showed as the result ``build_cards`` makes the card from; None for nothing shown."""
    from app.services.sessions.accounts import chat_account_ids

    days: list[date] = []
    accounts: list[str] = []
    calendar = False
    for name, response in reads:
        if name == get_calendar.__name__:
            calendar, shown, ids = True, _calendar_days(response), chat_account_ids(state)
        else:  # the slots are the chat's main account's
            shown, ids = _slot_days(response, zone), chat_account_ids(state)[:1]
        days += shown
        accounts += [i for i in ids if shown and i not in accounts]
    if not days:
        return None
    # [start, end) of local days, as ``schedule_ops.view_range``.
    start, end = (datetime.combine(day, time(0), tzinfo=zone).astimezone(timezone.utc)
                  for day in (min(days), max(days) + timedelta(days=1)))
    return {"ok": True, "code": "calendar_shown" if calendar else "slots_shown", "connection_ids": accounts,
            "params": {"from": start.isoformat(), "to": end.isoformat()}}


async def plan_card_after_reads(callback_context: Any, llm_response: Any) -> None:
    """The turn's final text reply after its reads: their card, stamped just before the reply's event."""
    from app.agents.graph.pipeline.carousel import mcp_run

    parts = getattr(getattr(llm_response, "content", None), "parts", None) or []
    if getattr(llm_response, "partial", None) or any(p.function_call for p in parts) \
            or not any(p.text and p.text.strip() and not p.thought for p in parts):
        return None
    state = callback_context.state
    reads = _reads(callback_context.session, callback_context.invocation_id)
    if not reads or mcp_run(state):
        return None
    result = await asyncio.to_thread(lambda: plan_result(state, reads, chat_clock(state)))
    if result is not None:
        # No state: a publish offer kept from an earlier turn is not this reply's card.
        log_cards(state, build_cards({}, [result]))
    return None


__all__ = ["plan_card_after_reads", "plan_result"]
