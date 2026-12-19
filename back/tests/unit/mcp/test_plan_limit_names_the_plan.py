"""A ``plan_limit`` refusal names the plan that has more in ``upgrade_to``, as the API
docs and the agent kit promise; a client that may show no purchase is told none."""

import pytest

from app.mcp import links
from app.mcp.errors import error_body
from app.services.plan_limits import PlanLimit

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("sells", [True, False])
def test_upgrade_to_reaches_the_client(monkeypatch, sells):
    monkeypatch.setattr(links, "purchase_links_allowed", lambda: sells)
    body = error_body(PlanLimit("elements", used=3, limit=3, plan="starter", upgrade_to="growth"))
    assert body["code"] == "plan_limit"
    assert body.get("upgrade_to") == ("growth" if sells else None)
