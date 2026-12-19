"""A ``connector_approval`` card's click: the only way a connector's write runs.

The click is a NEW turn (its own task id): ``intent="connector_approval"`` with the card's pending call
(``TURN_OFFER_ID_KEY``) and the decision (``tool_connectors.DECISION_KEY``). :func:`decide` asks the
broker (``broker_client.broker_approve``: the pending id, a new ``call_id`` as the execution claim, THIS
turn), which runs exactly the stored call once or refuses it (stale, expired, already used):

* Deny — the call is refused; the reply is one fixed line ("Not done: …"), no model, not billed;
* Approve — the result goes to the agent as this turn's fact (:data:`RESULT_KEY`, ``prompt.connectors_block``),
  which finishes the answer from it (its next writes ask again: the turn took connector data);
* "Always allow" — an Approve whose tool's policy becomes ``always`` only once the approval WON (the broker
  answered ``ok`` and the pending call holds this click's claim: ``tool_connectors.allow_always``) — a denied,
  expired, stale or already-used card, a second click and a destructive tool change no policy;
* a refusal — its one line, no model, not billed.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any, Optional

from google.adk.agents.context import Context
from google.adk.events import Event

from app.agents.graph.pipeline.usage_state import mark_noop
from app.agents.graph.reply_language import localize_reply
from app.agents.shared import tool_connectors as tc
from app.agents.shared.constants import ACTION_CARDS_LOG_KEY, CONNECTOR_APPROVAL_INTENT, TURN_OFFER_ID_KEY
from app.agents.graph.schedule_cards import log_cards
from app.agents.tools.tool_connectors_toolset import TAINT_KEY, keep_links, keep_saved, saved_cards, turn_task
from app.services.chat_attachments import library_audio
from app.services.tool_connectors import broker_client

logger = logging.getLogger(__name__)

#: ``{"turn", "connector", "tool", "result", "is_error"}``: the approved call's result, for this turn's agent.
RESULT_KEY = "_v2_connector_approved"
DENIED_LINE = "Not done: [[CONNECTOR]] did not run [[TOOL]]."
REFUSED_LINE = "Not done: [[WHY]]"
ALWAYS_DECISION = "approve_always"


def _card(state: Any, pending_id: str) -> dict:
    """The approval card the click answers (its connector and tool), from the reply's logged cards."""
    for entry in reversed(state.get(ACTION_CARDS_LOG_KEY) or []):
        for card in (entry.get("cards") if isinstance(entry, dict) else None) or []:
            if isinstance(card, dict) and card.get("kind") == CONNECTOR_APPROVAL_INTENT \
                    and str(card.get("offer_id")) == pending_id:
                return card.get("connector") if isinstance(card.get("connector"), dict) else {}
    return {}


def approved_result(state: Any) -> Optional[dict]:
    """This turn's approved call's result, else None."""
    value = state.get(RESULT_KEY) if state is not None else None
    turn = turn_task(state)
    return value if isinstance(value, dict) and turn and value.get("turn") == turn else None


async def decide(ctx: Context) -> Optional[Event]:
    """The click's answer: an Event ending the turn (a Deny, a refusal), or None for the agent to go on."""
    state = ctx.state
    pending_id = str(state.get(TURN_OFFER_ID_KEY) or "")
    decision = state.get(tc.DECISION_KEY)
    card = _card(state, pending_id)
    connector, tool = str(card.get("connector") or "The connector"), str(card.get("tool") or "the action")
    call_id = uuid.uuid4()
    if pending_id:  # the chip reads the run from the call log by it, after a disconnect too
        tc.keep_approval(state, pending_id, exec=str(call_id))
    answer = await broker_client.broker_approve(
        user_id=ctx.user_id, session_id=ctx.session.id, turn_id=turn_task(state), pending_id=pending_id,
        call_id=call_id, decision="deny" if decision == "deny" else "approve",
    )
    outcome = answer.get("outcome")
    logger.info("[GRAPH:v2] connector approval %s: %s -> %s %s", pending_id, decision, outcome, answer.get("code"))
    if decision != "deny" and outcome == "ok":
        if decision == ALWAYS_DECISION:
            try:
                always = await asyncio.to_thread(tc.allow_always_now, ctx.user_id, pending_id, call_id)
                logger.info("[GRAPH:v2] connector always-allow %s: %s", pending_id, "set" if always else "not set")
            except Exception:  # noqa: BLE001 — the call ran; the tool keeps asking
                logger.warning("[GRAPH:v2] connector always-allow failed: %s", pending_id, exc_info=True)
        await library_audio.number(state, ctx.user_id, ctx.session.id, answer.get("saved_files"))
        state[RESULT_KEY] = {"turn": turn_task(state), "connector": connector, "tool": tool,
                             "result": answer.get("result") or "", "is_error": bool(answer.get("is_error")),
                             "audio": library_audio.said(answer.get("saved_files"))}
        state[TAINT_KEY] = {"turn": turn_task(state)}
        keep_saved(state, answer.get("saved_files"))  # files it saved straight to Media (broker_files)
        keep_links(state, answer.get("call_id"), answer.get("links"))
        log_cards(state, saved_cards(answer.get("saved_files")))
        return None
    mark_noop(state)
    if outcome == "denied":
        text = await localize_reply(state, DENIED_LINE, {"[[CONNECTOR]]": connector, "[[TOOL]]": tool})
    else:
        why = answer.get("message") or "this approval could not run."
        text = await localize_reply(state, REFUSED_LINE, {"[[WHY]]": why})
    return Event(message=text)


__all__ = ["RESULT_KEY", "approved_result", "decide"]
