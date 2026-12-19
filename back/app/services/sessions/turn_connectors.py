"""A chat's connectors as the create and the send write them.

Every connection the user connected and left on in Settings → Connectors is there in every chat:
no request names the chat's connectors. An ``@slug`` the typed message names (``tool_connectors.
named_ids``: a structured token, never page or feed text) loads that connection's tools for this turn and
keeps them loaded (``tool_connectors.ACTIVE_KEY``, ``loaded_with``), as the agent's ``use_connector`` does.

A ``connector_approval`` click writes its decision for the turn (``DECISION_KEY``, written every turn
so it never outlives its own). Its "Always allow" changes no policy here: the turn sets it once the
approval won (``agent_v2/connector_approval``), never on a card that was spent, expired or denied.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from app.agents.shared import tool_connectors as tc
from app.agents.shared.constants import CONNECTOR_APPROVAL_INTENT
from app.models.user import User
from app.schemas.session import CreateSessionRequest, SendMessageRequest

logger = logging.getLogger(__name__)


def _named(db, current_user: User, loaded: list[str], message: str) -> list[str] | None:
    """The chat's loaded connections with those ``message`` names by ``@slug``; None when it names none."""
    if "@" not in (message or ""):
        return None
    from app.services.at_namespace import resolve_at

    rows = tc.load(db, current_user.id, tools=True)
    _, named = resolve_at(db, current_user.id, message, connections=rows)  # an element's @ is the element's
    return tc.loaded_with(rows, loaded, named) if named else None


def create_state(db, current_user: User, data: CreateSessionRequest, *, typed: bool = True) -> dict[str, Any]:
    """A new chat's loaded connectors: those its first message names by ``@slug`` (``typed``: the message is
    the user's own words)."""
    ids = _named(db, current_user, [], data.message) if typed else None
    return {tc.ACTIVE_KEY: ids} if ids else {}


def turn_delta(db, current_user: User, session, data: SendMessageRequest, *, typed: bool = True) -> dict[str, Any]:
    """What this send writes of the chat's connectors (module docstring). ``typed``: the message is the
    user's own words (a feed item's text or a button's label names nothing by ``@slug``)."""
    state = session.state or {}
    delta: dict[str, Any] = {tc.DECISION_KEY: data.connector_decision
                             if data.intent == CONNECTOR_APPROVAL_INTENT else None}
    if typed and data.intent is None:
        stored = tc.stored_ids(state)
        ids = _named(db, current_user, stored, data.message)
        if ids is not None and ids != stored:
            delta[tc.ACTIVE_KEY] = ids
    return delta


# --- the session's GET ----------------------------------------------------------------


def connectors_available(state: Any, messages: list) -> bool:
    """Whether this chat's agent can use connectors: the chats agent v2 answers (``agent_runner.
    agent_v2_turn``) — every turn of a Home chat, a card's chat once its first turn ran."""
    from app.agents.shared.state_helpers import CARD_SOURCES
    from app.config import settings
    from app.schemas.session import MessageType

    if not settings.agent_v2_enabled or not state:
        return False
    source = state.get("studio_source")
    return source == "agent" or (source in CARD_SOURCES and any(m.type == MessageType.user for m in messages))


def read_approvals(db, user_id: Any, state: Any) -> dict[str, str]:
    """Each approval card's pending call as it stands now: ``{pending_id: status}`` (the GET's read)."""
    from app.agents.graph.agent_v2.click_gate import statuses as held_statuses
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
    from app.models.tool_connector import ToolConnectorPendingCall

    ids = []
    # The chat's own changes held for a click share the card (agent_v2/click_gate): their status is the chat's.
    held = held_statuses(state or {})
    for entry in (state or {}).get(ACTION_CARDS_LOG_KEY) or []:
        for card in (entry.get("cards") if isinstance(entry, dict) else None) or []:
            if isinstance(card, dict) and card.get("kind") == CONNECTOR_APPROVAL_INTENT and card.get("offer_id") \
                    and str(card["offer_id"]) not in held:
                try:
                    ids.append(uuid.UUID(str(card["offer_id"])))
                except ValueError:
                    continue
    if not ids:
        return held
    rows = db.query(ToolConnectorPendingCall.id, ToolConnectorPendingCall.status,
                    ToolConnectorPendingCall.expires_at).filter(
        ToolConnectorPendingCall.id.in_(ids), ToolConnectorPendingCall.user_id == uuid.UUID(str(user_id)),
    ).all()
    now = datetime.now(timezone.utc)
    # One left pending past its hour is expired: its Approve would be refused (the broker's own check).
    out = {str(r[0]): "expired" if r[1] == "pending" and r[2] is not None and r[2] <= now else r[1] for r in rows}
    # One whose pending call is gone (a disconnect took it with its connection): its end from the call log.
    from app.services.sessions.tool_sources import card_end

    for gone in {str(i) for i in ids} - set(out):
        out[gone] = card_end(db, user_id, state, gone)
    return {**held, **out}


def read_approvals_now(user_id: Any, state: Any) -> dict[str, str]:
    """:func:`read_approvals` in its own session; nothing when it fails (the cards keep their status)."""
    from app.database import SessionLocal

    if not user_id:
        return {}
    db = SessionLocal()
    try:
        return read_approvals(db, user_id, state)
    except Exception:  # noqa: BLE001 — the chat reads without it
        logger.warning("[ROUTE] connector approval cards not read", exc_info=True)
        return {}
    finally:
        db.close()


def apply_approvals(messages: list, statuses: dict[str, str]) -> list:
    """Each approval card with its call's status now; copies only."""
    if not statuses:
        return messages

    def fresh(card):
        if card.kind != CONNECTOR_APPROVAL_INTENT or card.offer_id not in statuses or card.connector is None:
            return card
        return card.model_copy(update={"connector": card.connector.model_copy(
            update={"status": statuses[card.offer_id]})})

    out = []
    for message in messages:
        if message.cards and any(c.kind == CONNECTOR_APPROVAL_INTENT for c in message.cards):
            message = message.model_copy(update={"cards": [fresh(c) for c in message.cards]})
        out.append(message)
    return out


__all__ = ["apply_approvals", "connectors_available", "create_state", "read_approvals",
           "read_approvals_now", "turn_delta"]
