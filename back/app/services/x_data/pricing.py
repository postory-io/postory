"""What a run holds and what it settles to. The only arithmetic on channel-data money.

Flat since 2026-11-21: one
refresh of one connected account is :data:`REFRESH_PRICE`, one voice-profile
rebuild :data:`VOICE_PRICE`, on every network. The per-item rates, the
balance-adaptive update hold, the 1-credit floor under a walk and the import
quotes are gone with the import product.

* **hold** — the run's price, reserved at create (``runs.create_run``) so it is
  visible to every other meter the instant the row exists;
* **settle** — the whole hold when the run DELIVERED (the caller says so:
  ``run_state.finalize_run(delivered=True)``; for a refresh, the profile and the
  posts landed), else 0. A failed run, a dead token, a cancel, the reaper —
  all 0.

Free runs hold 0 and therefore settle 0 whatever happens: the first refresh at
connect (``trigger="connect"``) and a run on another user's account, by a caller who may reach it
(``foreign_access``; ``trigger="admin"``).
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

from app.plans import CREDIT_COST_CHANNEL_REFRESH, CREDIT_COST_VOICE_REFRESH


#: One refresh of one connected account, in credits.
REFRESH_PRICE = Decimal(str(CREDIT_COST_CHANNEL_REFRESH))
#: One voice-profile rebuild, in credits.
VOICE_PRICE = Decimal(str(CREDIT_COST_VOICE_REFRESH))
#: The kinds that cost money, and what each holds.
PAID_KINDS: dict[str, Decimal] = {"refresh": REFRESH_PRICE, "voice": VOICE_PRICE}
#: Triggers whose runs hold nothing: the connect-time refresh and one on another user's account.
FREE_TRIGGERS = frozenset({"connect", "admin"})

_CENT = Decimal("0.01")


def _round(amount: Decimal) -> Decimal:
    """Numeric(10, 2) is the column, so two places is the whole domain."""
    return amount.quantize(_CENT, rounding=ROUND_HALF_UP)


def hold_for(kind: str, trigger: Optional[str] = None) -> Decimal:
    """What a run of ``kind`` started by ``trigger`` reserves. 0 when it is free."""
    if trigger in FREE_TRIGGERS:
        return Decimal(0)
    return _round(PAID_KINDS.get(kind, Decimal(0)))


def settle_amount(*, budget: Decimal, delivered: bool) -> Decimal:
    """The whole hold when the run delivered, else nothing. Never above the hold."""
    if budget <= 0 or not delivered:
        return Decimal(0)
    return _round(budget)


def prices_payload(*, charged: bool) -> dict:
    """The price list the Data page and the MCP summary quote. ONE builder.

    ``charged`` is False for a caller acting on another user's account: the
    page shows that nothing is charged instead of a price.
    """
    return {
        "refresh": float(REFRESH_PRICE),
        "voice_refresh": float(VOICE_PRICE),
        "charged": charged,
    }


__all__ = [
    "FREE_TRIGGERS",
    "PAID_KINDS",
    "REFRESH_PRICE",
    "VOICE_PRICE",
    "hold_for",
    "prices_payload",
    "settle_amount",
]
