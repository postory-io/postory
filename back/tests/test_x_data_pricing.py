"""The hold and the settlement — flat since 2026-11-21.

One refresh of one account holds the refresh price and settles all of it only
when it delivered (the profile and the posts landed); anything else settles 0.
The connect-time refresh and an admin's hold nothing. Prices come from the
registry, never hardcoded here.
"""

from __future__ import annotations

from decimal import Decimal

from app.plans import CREDIT_COST_CHANNEL_REFRESH, CREDIT_COST_VOICE_REFRESH, credit_costs
from app.services.x_data import pricing


def test_a_refresh_and_a_voice_rebuild_hold_their_flat_price():
    assert pricing.hold_for("refresh", "user") == Decimal(str(CREDIT_COST_CHANNEL_REFRESH))
    assert pricing.hold_for("refresh", "analytics") == pricing.REFRESH_PRICE
    assert pricing.hold_for("refresh", "chat") == pricing.REFRESH_PRICE
    assert pricing.hold_for("refresh", "mcp") == pricing.REFRESH_PRICE
    assert pricing.hold_for("voice", "user") == Decimal(str(CREDIT_COST_VOICE_REFRESH))


def test_connect_and_admin_runs_hold_nothing():
    assert pricing.hold_for("refresh", "connect") == 0
    assert pricing.hold_for("refresh", "admin") == 0
    assert pricing.hold_for("voice", "admin") == 0


def test_a_retired_kind_holds_nothing():
    for kind in ("import", "update", "connect", "scan", "voice_refresh", "reset"):
        assert pricing.hold_for(kind, "user") == 0


def test_settlement_is_the_whole_hold_when_delivered_else_nothing():
    hold = pricing.REFRESH_PRICE
    assert pricing.settle_amount(budget=hold, delivered=True) == hold
    assert pricing.settle_amount(budget=hold, delivered=False) == 0
    assert pricing.settle_amount(budget=Decimal(0), delivered=True) == 0


def test_the_per_item_money_is_gone():
    for name in ("RATES", "ITEM_PRICE", "quote_import", "quote_update", "billable_units"):
        assert not hasattr(pricing, name), name


def test_the_price_list_quotes_the_flat_prices():
    prices = pricing.prices_payload(charged=True)
    assert prices["refresh"] == float(pricing.REFRESH_PRICE)
    assert prices["voice_refresh"] == float(pricing.VOICE_PRICE)
    assert prices["charged"] is True and "free" not in prices
    assert pricing.prices_payload(charged=False)["charged"] is False
