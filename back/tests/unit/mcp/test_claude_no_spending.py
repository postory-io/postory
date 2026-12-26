"""Nothing asked at Claude's listing address spends credits (``claude_catalog.MONEY_TOOLS``; the directory asks the
user's approval of each payment at the moment, refusal of 12-25): an X post that would cost
credits is refused there and nowhere else, one that is free is queued with a price that can never rise, and a read
refreshes nothing."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.mcp import auto_refresh, claude_catalog
from app.mcp.errors import Denied
from app.mcp.scopes import SCOPE_IMPORT
from app.services import publish_credits, x_post_quota
from app.services.publish.preflight import preflight
from tests.factories import make_credit_purchase, make_post, make_user, make_x_connection

pytestmark = pytest.mark.db


def _listing(monkeypatch, on: bool) -> None:
    monkeypatch.setattr(claude_catalog, "directory_request", lambda: on)


@pytest.fixture()
def funded(db):
    user = make_user(db, plan="growth")
    make_credit_purchase(db, user, credits=100)
    conn = make_x_connection(db, user, platform_username="owner", platform_user_id="7")
    return user, conn


def test_a_free_x_post_from_the_listing_is_approved_at_no_higher_price(db, funded, monkeypatch):
    user, conn = funded
    _listing(monkeypatch, True)
    post = make_post(db, user, content="No link here", social_connection_id=conn.id)
    db.commit()

    quote = preflight(db, user, post, conn)

    assert quote.ok, quote.issues
    assert quote.confirmed_settings.get("max_credits_per_delivery", 0) == 0


async def test_a_read_from_the_listing_refreshes_nothing(monkeypatch):
    _listing(monkeypatch, True)
    monkeypatch.setattr(auto_refresh, "_start", lambda *a, **kw: pytest.fail("a refresh costs a credit"))
    monkeypatch.setattr(auto_refresh, "refreshes_any", lambda streams: True)
    monkeypatch.setattr(auto_refresh.settings, "mcp_auto_refresh_enabled", True)

    outcome = await auto_refresh.refresh_before_read(
        SimpleNamespace(scopes=[SCOPE_IMPORT]), None, ("posts",), refresh=True)

    assert outcome == {"declined": True, "directory": True}


