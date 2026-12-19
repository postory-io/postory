"""The affordability refusal: a ``credit_limit`` 429 that states the two numbers
a person needs — the credits they have and the credits this action needs.

Why a subclass. Across the ``credit_limit`` writers ``current``/``limit`` carry
four meanings: used/pool (``credit_gates.py``, a real meter), balance/cost
(X-data imports), shortfall/balance (publishing) and
cost/balance (an account slot). Both renderers drew every one of them as
"{current} / {limit} used", so the meter was wrong everywhere but the pool gate.
Every writer except the pool gate raises this instead of ``LimitExceeded``; the
body gains ``balance`` and ``cost``, and ``current``/``limit`` stay exactly as
each writer sent them (telemetry and the MCP mappers keep reading them).

It is a ``LimitExceeded``: the 429 handler in ``app/main.py``, every
``except LimitExceeded`` and every ``exc.code == "credit_limit"`` check hold
unchanged. It lives here to keep ``_core.py`` small.

Credits are fractional (some items cost a fraction of a credit), so
both numbers are rounded to 2 decimals, never truncated to int.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Optional, Union

from .errors import LimitExceeded

Credits = Union[int, float, Decimal]


def _credits(value: Credits) -> float:
    return round(float(value), 2)


class CreditShortfall(LimitExceeded):
    """``credit_limit`` because the balance does not cover this action."""

    def __init__(
        self,
        *,
        balance: Credits,
        cost: Credits,
        current: int,
        limit: Optional[int],
        plan: str,
        upgrade_message: Optional[str] = None,
        reset_at: Optional[datetime] = None,
        reason: Optional[str] = None,
    ) -> None:
        super().__init__(
            code="credit_limit",
            metric="credits",
            current=current,
            limit=limit,
            plan=plan,
            reset_at=reset_at,
            upgrade_message=upgrade_message,
            reason=reason,
        )
        self.balance = _credits(balance)
        self.cost = _credits(cost)

    def to_dict(self) -> dict:
        return {**super().to_dict(), "balance": self.balance, "cost": self.cost}


#: ``TrialLimit.metric`` -> what the trial includes of it, for its sentence.
_TRIAL_INCLUDES = {
    "x_posts": "{limit} posts on X",
    "images": "{limit} AI images",
    "image_price": "AI images up to {limit} credits each: a cheaper model or a smaller size works",
    "videos": "{limit} AI video",
    "video_price": "an AI video up to {limit} credits",
}


class TrialLimit(LimitExceeded):
    """``trial_limit``: past what the free trial includes,
    whatever the balance holds. Nothing to buy: the plan to start. ``metric`` says of what."""

    def __init__(self, metric: str, *, used: float, limit: float, fits: str = "") -> None:
        # Asked for more than is left: the count alone reads as if the whole of it were.
        made = f" and you have used {used:g}" if metric == "images" and used else ""
        #: What the trial does give, with nothing to buy in it: also the whole answer for a client that may show no
        #: purchase (ChatGPT). ``fits`` is what of it can still be asked for (a price refusal's cheaper choices).
        self.includes = (
            f"Your trial includes {_TRIAL_INCLUDES[metric].format(limit=f'{limit:g}')}{made}"
            f"{f': {fits}' if fits else ''}."
        )
        super().__init__(
            code="trial_limit", metric=metric, current=used, limit=limit, plan="trial",
            upgrade_message=f"{self.includes} Start your plan now to get more.",
        )


#: ``PlanLimit.metric`` -> what the smallest plan that allows it (``{plan}``) has.
_PLAN_HAS = {
    "video_resolution": "AI videos above 720p are",
    "video_editing": "AI video editing and upscaling are",
    "repeat_posts": "Repeat posts are",
    "auto_plugs": "Auto-plugs are",
    "client_approval": "Client approval links are",
    "feeds": "More RSS feeds are",
    "webhooks": "More webhooks are",
    "elements": "More saved elements (characters, products, scenes) are",
    "analytics_days": "A longer analytics history is",
    "channels": "More channels are",
}


class PlanLimit(LimitExceeded):
    """``plan_limit``: more than the account's plan has of a feature, whatever the balance holds.
    Nothing to buy: the plan to move to, ``upgrade_to`` (a slug).
    ``limit`` is what the plan has (0: none of it) and ``metric`` says of what."""

    def __init__(self, metric: str, *, used: float, limit: float, plan: str, upgrade_to: Optional[str]) -> None:
        from app.plans import get_plan

        self.upgrade_to = upgrade_to
        what = _PLAN_HAS[metric]
        super().__init__(
            code="plan_limit", metric=metric, current=used, limit=limit, plan=plan,
            upgrade_message=(
                f"{what} part of the {get_plan(upgrade_to).name} plan. Change your plan to use this."
                if upgrade_to else "This is the most there is on any plan."
            ),
        )

    def to_dict(self) -> dict:
        return {**super().to_dict(), "upgrade_to": self.upgrade_to}


class BudgetExceeded(LimitExceeded):
    """``budget_exceeded``: the act passes the ``max_credits`` its generation was asked with,
    whatever the balance holds. ``cost`` and ``balance`` are the act's
    price and what that limit leaves; no pack to buy changes it."""

    def __init__(self, *, balance: Credits, cost: Credits, plan: str) -> None:
        self.balance, self.cost = _credits(balance), _credits(cost)
        super().__init__(
            code="budget_exceeded", metric="credits", current=self.cost, limit=self.balance, plan=plan,
            upgrade_message=(
                f"This needs {self.cost:g} credits and this request's credit limit leaves {self.balance:g}."
            ),
        )
