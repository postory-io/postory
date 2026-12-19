"""What an AI picture or video costs its person, in credits (1 credit is 1 cent).

On this server's own keys nothing: the provider bills the keys. When that AI goes through the owner's Postory Cloud
account (``ai_access``), the price the server gives: the price sheet on its AI pass names every card's prices in
credits (``ai_price_sheet``), and its answer to a picture or a clip names what it charged for it, as the answer's
``usage.cost`` in dollars. A hosted edition lays its own module over this one.
"""

from __future__ import annotations

from collections.abc import Callable
from decimal import ROUND_CEILING, Decimal

from app.services import ai_access, ai_price_sheet

CREDITS_PER_USD = Decimal("100")


def _whole(credits: Decimal) -> int:
    return int(Decimal(credits).to_integral_value(ROUND_CEILING))


def _provider(card) -> str:
    return getattr(card, "provider", None) or "openrouter"


def _priced(card):
    """The card as the server its AI goes through prices it; None on this server's own key."""
    sheet = ai_access.prices(_provider(card))
    return None if sheet is None else ai_price_sheet.priced(card, sheet)


def price(card, estimate: Callable) -> int:
    """The shown price, and the charge's cap: ``estimate`` (a card's own price of the call) read off the card as
    the server prices it, rounded up; 0 when this server's own key pays."""
    priced = _priced(card)
    return 0 if priced is None else _whole(estimate(priced))


def rate(card) -> Decimal:
    """The dollars a second (or megapixel-second) of an upscaler or changer costs, where its provider names no cost
    (fal): its own on this server's key; through Postory Cloud the server's, so its job's cost is what it charges."""
    priced = _priced(card)
    return card.rate if priced is None else priced.rate / CREDITS_PER_USD


def charged(cost: Decimal, provider: str = "openrouter") -> int:
    """What a made picture or clip whose answer named ``cost`` dollars comes to before its shown price caps it:
    0 on this server's own key; through Postory Cloud what the server charged for it."""
    return _whole(Decimal(cost) * CREDITS_PER_USD) if ai_access.through_cloud(provider) else 0


__all__ = ["CREDITS_PER_USD", "charged", "price", "rate"]
