"""The SCHEDULE reply's cards (split from ``schedule_finalize``, which re-exports them).

What happened goes on the reply as cards (``ChatMessage.cards``: one receipt line each,
the Plan tab for a calendar view, a failure's way out, the publish offer), logged with
the time they were made in ``ACTION_CARDS_LOG_KEY`` and bound to this reply by timestamp,
as ``_kb_sources_log`` is (``services/sessions/detail.py``). Code alone builds them: the
reply's words, whoever writes them (``schedule_reply``), never add or drop one.
"""

from __future__ import annotations

import time
from typing import Any

from app.agents.shared.constants import ACTION_CARDS_LOG_KEY, PUBLISH_OFFER_KEY
from app.mcp.reconnect import RECONNECT_CODES

#: How many replies' cards the log keeps (older replies lose their receipts).
ACTION_CARDS_LOG_MAX = 50

#: Ok codes a receipt line shows.
_RECEIPTS = ("draft_saved", "scheduled", "queued", "moved", "cancelled", "archived", "restored", "retried", "opened")
#: A receipt's post standing after its op (the card shows the post as it is now).
_STATUS = {"draft_saved": "draft", "scheduled": "scheduled", "queued": "scheduled", "moved": "scheduled",
           "retried": "scheduled", "cancelled": "draft", "archived": "archived", "restored": "draft",
           "opened": "draft"}
#: Refusals whose card offers "schedule at next_allowed_at".
_PACE = ("posting_too_often", "daily_post_limit", "duplicate_content")
#: Codes, a result's own or a preflight issue's, only reconnecting the account fixes
#: (``mcp.reconnect.RECONNECT_CODES`` plus the token codes a refusal carries).
_RECONNECT = RECONNECT_CODES | {"token_expired", "needs_reconnect"}


def _needs_reconnect(r: dict) -> bool:
    """A refusal whose cause is an account to reconnect: its code, or a preflight issue code."""
    return r.get("code") in _RECONNECT or bool({str(i) for i in r.get("issues") or []} & _RECONNECT)


def build_cards(state: Any, results: list[dict]) -> list[dict]:
    """The reply's cards (``schemas.session.ActionCard`` dicts) from its results."""
    cards: list[dict] = []
    for r in results:
        code = r.get("code")
        base = {
            "post_id": r.get("post_id"),
            "session_post_id": r.get("session_post_id"),
            "scheduled_post_ids": [str(i) for i in r.get("scheduled_post_ids") or [] if i],
            "connection_ids": [str(i) for i in r.get("connection_ids") or [] if i],
        }
        if r.get("ok") and code in _RECEIPTS:
            # A retried delivery is queued again: its receipt is a schedule's.
            params = r.get("params") or {}
            status = "scheduled" if code == "cancelled" and params.get("still_live") else _STATUS[code]
            if code == "moved" and not base["scheduled_post_ids"]:
                status = "draft"  # a draft's date moved: nothing queued
            if code == "restored" and params.get("rearmed"):
                status = "scheduled"  # back with the publishes its archive cancelled
            elif code == "restored" and params.get("unsaved"):
                status = None  # a chat card back on the board, never a draft
            if code == "opened" and r.get("at"):
                status = "scheduled"  # a queued post opened onto the board keeps its time
            card = {"kind": "receipt", "action": "scheduled" if code == "retried" else code, "at": r.get("at"),
                    "preview": params.get("preview") or None, "status": status, **base}
            # Accounts queued at different times: each one's own time from the start
            # (the line names them apart; ``board_view`` keeps them as each one's baseline).
            times = (r.get("params") or {}).get("times")
            card.update({"current_times": times} if times else {})
            # One card per post: its move on X, then on Bluesky is one receipt naming both (Cancel cancels both).
            same = next((c for c in cards if not times and c.get("kind") == "receipt" and "current_times" not in c
                         and all(c.get(k) == card.get(k) for k in ("action", "at", "post_id", "session_post_id"))), None)
            if same is None:
                cards.append(card)
            for key in ("scheduled_post_ids", "connection_ids") if same is not None else ():
                same[key] += [i for i in card[key] if i not in same[key]]
            if same is not None and code == "cancelled":
                # The post as the turn left it: the last cancel's standing (``_merge_cancels``), never the
                # first's "still queued on the others" once every account is cancelled.
                same["status"] = card["status"]
        elif r.get("ok") and code in ("calendar_shown", "slots_shown"):
            params = r.get("params") or {}
            cards.append({"kind": "plan", "focus": "calendar" if code == "calendar_shown" else "slots",
                          "range_from": params.get("from"), "range_to": params.get("to"),
                          "connection_ids": base["connection_ids"]})
        elif r.get("ok") and code == "publishing":
            params = r.get("params") or {}
            cards.append({"kind": "publish_status", "action": "publish_now", "offer_id": params.get("offer_id"),
                          "task_ids": [str(i) for i in params.get("task_ids") or [] if i], **base})
        elif not r.get("ok") and (code in _PACE and r.get("post_id") or r.get("op") == "publish_now"
                                  or _needs_reconnect(r)):
            # ``reconnect``: the account must be reconnected first — the card carries the way there.
            cards.append({"kind": "failure", "action": r.get("op"), "code": code,
                          "next_allowed_at": r.get("next_allowed_at"), "issues": r.get("issues") or [],
                          **({"reconnect": True} if _needs_reconnect(r) else {}), **base})
    from app.services import studio_publish

    offer_card = studio_publish.card(state.get(PUBLISH_OFFER_KEY))
    if offer_card is not None:
        cards.append(offer_card)
    return cards


def log_cards(state: Any, cards: list[dict]) -> None:
    """Append this reply's cards to the bounded log, stamped before the reply."""
    if not cards:
        return
    log = list(state.get(ACTION_CARDS_LOG_KEY) or [])
    log.append({"ts": time.time(), "cards": cards})
    state[ACTION_CARDS_LOG_KEY] = log[-ACTION_CARDS_LOG_MAX:]


__all__ = ["ACTION_CARDS_LOG_MAX", "build_cards", "log_cards"]
