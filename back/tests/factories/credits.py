"""Rows that give a test user credits or channels: in the open edition, which sells nothing, both do nothing.
The ledger's own rows and reads are ``credit_ledger``'s.

Contract: session first, everything
else keyword-only, defaults for every field, uniqueness from ``uuid4().hex[:8]``,
``db.flush()`` and never ``db.commit()``, returns the ORM object.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy.orm import Session

from app import edition
from app.models.user import User
from tests.factories.clock import created_stamp

__all__ = [
    "make_credit_purchase",
    "grant_channels",
]


def _uid() -> str:
    return uuid.uuid4().hex[:8]


def make_credit_purchase(
    db: Session,
    user: User,
    *,
    credits: Optional[float] = None,
    amount_cents: int = 1000,
    stripe_session_id: Optional[str] = None,
    stripe_payment_intent_id: Optional[str] = None,
    notes: Optional[str] = None,
    **extra: Any,
) -> Any:
    """One bought pack. ``credits`` defaults to what ``amount_cents`` really buys
    (``extra_credits_for_cents``), so the factory can never restate a stale rate.

    The open edition sells nothing and refuses nobody for money: there it does nothing."""
    if not edition.CLOUD:
        return None
    from app.models.credit_transaction import CreditTransaction
    from app.plans import extra_credits_for_cents

    if credits is None:
        credits = extra_credits_for_cents(amount_cents)
    row = CreditTransaction(
        user_id=user.id,
        kind="purchase",
        amount=Decimal(str(credits)),
        amount_cents=amount_cents,
        stripe_session_id=(
            stripe_session_id if stripe_session_id is not None else f"cs_test_{_uid()}"
        ),
        stripe_payment_intent_id=stripe_payment_intent_id,
        notes=notes,
        **{"created_at": created_stamp(), **extra},
    )
    db.add(row)
    db.flush()
    return row


def grant_channels(db: Session, user: User, n: int = 1) -> None:
    """``n`` more paid channels for years: lifts the connection
    cap the way a paid ``channel_plans`` row does, with no renewal due. The open edition has
    no cap: there it does nothing."""
    if not edition.CLOUD:
        return
    from datetime import timedelta, timezone

    from app.models.channel_plan import ChannelPlan

    db.flush()
    row = db.get(ChannelPlan, user.id)
    if row is None:
        row = ChannelPlan(user_id=user.id, paid_channels=0, auto_renew=False,
                          paid_until=datetime.now(timezone.utc) + timedelta(days=3650))
        db.add(row)
    row.paid_channels += n
    db.flush()
