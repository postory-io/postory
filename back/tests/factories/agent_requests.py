"""Factories for the two AI-metering ledgers: ``agent_requests`` + ``assistant_requests``.

These tables *are* the credit meter. ``app/services/plan_limits/_core.py`` derives
every AI number the product bills on — generations, the external-API surcharge, the
KB surcharge, post-assistant actions and the weighted credit total — by counting rows
here; there is no counter column to fall back on. Both ``status`` columns are plain
``String(20)`` with no enum and no CHECK, so a typo produces a row that inserts fine
and is then silently invisible to every query in the meter.

Status vocabulary the app actually filters on:

* ``AgentRequest.status`` — ``success`` and the legacy ``assistant`` each bill as one
  generation (``billed_generation_total``); ``noop``/``failed`` are free.
* ``AssistantRequest.status`` — only ``success`` is billable.

``enriched`` is the API surcharge flag on a *successful* chat row.

Contract: session first, everything
else keyword-only, defaults for every field, uniqueness from ``uuid4().hex[:8]``,
``db.flush()`` and never ``db.commit()``, returns the ORM object.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional, Sequence

from sqlalchemy.orm import Session

from app.models.agent_request import AgentRequest
from app.models.assistant_request import AssistantRequest
from app.models.user import User
from app.plans import turn_price
from tests.factories.clock import created_stamp

__all__ = ["make_agent_request", "make_agent_requests", "make_assistant_request"]


def _uid() -> str:
    return uuid.uuid4().hex[:8]


def make_agent_request(
    db: Session,
    user: User,
    *,
    status: str = "success",
    enriched: bool = False,
    external_apis: Optional[Sequence[str]] = None,
    session_id: Optional[str] = None,
    model: Optional[str] = "gemini-2.5-flash",
    created_at: Optional[datetime] = None,
    parts: Optional[dict] = None,
    **extra: Any,
) -> AgentRequest:
    """One ``agent_requests`` row (a chat/agent run) owned by ``user``.

    ``created_at`` defaults to real "now"; pass an explicit instant whenever the test
    cares about the billing window — the column has only a *server* default, so an
    unset value is stamped by Postgres and lands outside any frozen/parametrised
    window the test set up.

    ``external_apis`` is JSONB and stored verbatim (``None`` and ``[]`` are both real
    production shapes: an enriched run whose markers were never written).
    A billed row keeps its price, as ``record_agent_request`` writes it (``parts``: what the turn
    did); an ``enriched`` one with no ``parts`` is a row from before per-row prices (``turn_charges``).
    """
    if status == "success" and "charges" not in extra and (parts is not None or not enriched):
        charges = turn_price({**(parts or {}), "network_versions": extra.get("network_versions") or 0})
        extra = {**extra, "charges": charges, "credits": sum(charges.values())}
    row = AgentRequest(
        id=uuid.uuid4(),
        user_id=user.id,
        session_id=session_id or f"sess-{_uid()}",
        status=status,
        model=model,
        enriched=enriched,
        external_apis=list(external_apis) if external_apis is not None else None,
        created_at=created_at or created_stamp(),
        **extra,
    )
    db.add(row)
    db.flush()
    return row


def make_agent_requests(db: Session, user: User, *, count: int, **kw: Any) -> list[AgentRequest]:
    """``count`` identical ``agent_requests`` rows — the "seed N generations" shorthand."""
    return [make_agent_request(db, user, **kw) for _ in range(count)]


def make_assistant_request(
    db: Session,
    user: User,
    *,
    status: str = "success",
    model: Optional[str] = "gemini-2.5-flash-lite",
    created_at: Optional[datetime] = None,
    **extra: Any,
) -> AssistantRequest:
    """One ``assistant_requests`` row (an in-modal post-assistant action) for ``user``.

    Separate table from ``AgentRequest`` on purpose: post-assistant actions have their
    own price (each row's ``credits``, today's ``CREDIT_COST_POST_ASSISTANT`` unless
    given), so mixing them into the generation count would over- or under-bill both.
    """
    row = AssistantRequest(
        id=uuid.uuid4(),
        user_id=user.id,
        status=status,
        model=model,
        created_at=created_at or created_stamp(),
        **extra,
    )
    db.add(row)
    db.flush()
    return row
