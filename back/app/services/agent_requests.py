"""Service for tracking and limiting AI agent requests."""

import logging
from typing import Any, Mapping
from uuid import UUID, uuid4

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.agent_request import AgentRequest
from app.plans import SUBSCRIPTION_PART, turn_price
from app.services.plan_limits.turn_charges import BILLED_STATUSES

logger = logging.getLogger(__name__)


def record_agent_request(
    db: Session,
    user_id: UUID,
    session_id: str,
    status: str,
    model: str | None = None,
    error_message: str | None = None,
    enriched: bool = False,
    external_apis: list[str] | None = None,
    network_versions: int = 0,
    task_id: str | None = None,
    parts: Mapping[str, Any] | None = None,
) -> bool | None:
    """Record an agent request. Never raises — failures are logged and rolled back.

    ``task_id``: the chat turn's (``turn_queue``). A turn has one row whoever writes it
    — its worker, a Stop, the orphan rescue, a dead worker's recovery — so a second
    write for the same task is a no-op (``ON CONFLICT (task_id) DO NOTHING``). Returns
    True when this call wrote the row, False when the task's row was already there,
    None when the write failed (nothing committed): only None leaves the turn unbilled.

    ``parts``: what the turn did (``plans.turn_price``; ``network_versions``, how many
    per-network versions Studio wrote, joins them). A billed row keeps its price and its
    parts' credits for good; any other costs 0. ``enriched`` / ``external_apis`` name the
    outside sources the run read.
    """
    versions = max(int(network_versions or 0), 0)
    # What ran on a local subscription is kept beside the priced parts at no price (turn_credits.parts_of):
    # never NULL then, which would price the row by the old rule (turn_charges).
    sub = dict((parts or {}).get(SUBSCRIPTION_PART) or {})
    priced_versions = max(versions - int(sub.get("network_versions") or 0), 0)
    charges = (turn_price({**(parts or {}), "network_versions": priced_versions})
               if status in BILLED_STATUSES else None)
    credits = sum(charges.values()) if charges else 0
    from app.services.llm import local_ai

    if sub or local_ai.enabled():
        _log_turn(task_id, status, charges, sub)
    if charges is not None and sub:
        charges[SUBSCRIPTION_PART] = sub
    elif set(sub) - {"provider", "chat"}:
        # A row no status bills (noop, refused, failed, stopped) keeps what its model calls and acts ran on the
        # subscription, for the credit history alone: every price and count reads billed rows only.
        charges = {SUBSCRIPTION_PART: sub}
    values = {
        "user_id": user_id,
        "session_id": session_id,
        "status": status,
        "model": model,
        "error_message": error_message,
        "enriched": bool(enriched),
        "external_apis": external_apis or None,
        "network_versions": versions,
        "credits": credits,
        "charges": charges,
    }
    try:
        if task_id is None:
            db.add(AgentRequest(**values))
            db.commit()
            return True
        written = db.execute(
            insert(AgentRequest)
            .values(id=uuid4(), task_id=task_id, **values)
            .on_conflict_do_nothing(index_elements=["task_id"])
            .returning(AgentRequest.id)
        ).first()
        db.commit()
        if written is None:
            logger.info("Agent request row for task %s already written", task_id)
        return written is not None
    except Exception as e:
        logger.error(f"Failed to record agent request: {e}", exc_info=True)
        db.rollback()
        return None


def _log_turn(task_id: str | None, status: str, charges: Mapping[str, float] | None, sub: Mapping[str, Any]) -> None:
    """A turn's ``[CREDITS]`` line on a local run: what it was charged from the APIs and what ran on a
    subscription at no price (its model calls, by model, are each logged as they answer: ``local_ai``)."""
    free = ", ".join(f"{k}={v}" for k, v in sub.items() if k not in ("provider", "calls")) or "-"
    calls = sub.get("calls") or {}
    logger.info(
        "[CREDITS] turn task=%s status=%s charged from APIs=%g (%s) subscription=%s at 0 credits: %s; "
        "%d model call(s) (%s)",
        task_id, status, sum((charges or {}).values()),
        ", ".join(f"{k}={v:g}" for k, v in (charges or {}).items()) or "-", sub.get("provider") or "none", free,
        sum(calls.values()), ", ".join(f"{m}={n}" for m, n in calls.items()) or "-",
    )
