"""The v1 router's ``account_platform`` takes every registry network, a preview one too.

``AccountPlatform`` was ``Literal[platforms()]``, fixed at import outside a turn, where ``platforms()`` holds no
preview network: a router answer naming YouTube, TikTok, Pinterest or Google Business failed the schema (the cause
fixed for PostPlan). Who may use one stays ``parse_account_platform``'s call-time check.
"""

from __future__ import annotations

from typing import get_args

import pytest

from app.agents.graph.route_decision import AccountPlatform, RouteDecision, parse_account_platform
from app.services.networks.registry import PROVIDERS

pytestmark = pytest.mark.unit

PREVIEW = sorted(name for name, provider in PROVIDERS.items() if provider.release != "public")


def test_the_schema_names_every_registry_network_a_preview_one_too():
    assert PREVIEW, "the registry has preview networks"
    assert set(get_args(AccountPlatform)) == set(PROVIDERS)
    for name in PREVIEW:
        assert RouteDecision.model_validate({"intent": "CONSULT", "account_platform": name}).account_platform == name


def test_who_may_use_a_preview_network_is_still_checked_at_call_time():
    # Outside an admin's or app reviewer's turn a preview network is no provider: the call-time check drops it.
    assert parse_account_platform({"account_platform": PREVIEW[0]}) == ""
    assert parse_account_platform({"account_platform": "twitter"}) == "x"
