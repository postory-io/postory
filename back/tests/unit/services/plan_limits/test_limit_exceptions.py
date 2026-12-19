"""The wire format of the two plan-limit exceptions.

Split out of test_enforcement_and_caps.py, which sits at the 500-line house limit.

`app/main.py` serialises ``to_dict()`` straight into the response ``detail``, and the
frontend destructures it to decide which upgrade dialog to render and what numbers to
put in it. These dicts are therefore a public API contract with no schema in front of
them: nothing else in the stack would fail if a key were renamed, retyped or wired to
the wrong attribute — the user would just get a blank or nonsensical paywall.

Each case asserts the WHOLE dict against distinct literal values. A key-set check alone
is not enough: swapping ``code`` and ``metric`` inside ``LimitExceeded.to_dict`` keeps
the key set identical, and that mutation survived the earlier key-set-only form of these
tests. For the same reason ``current`` and ``limit`` are given different numbers.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.models.user import User
from app.plans import FEATURE_ACCOUNT_ANALYZER
from app.services.plan_limits import CreditShortfall, FeatureLocked, LimitExceeded
from app.services.plan_limits import credit_gates, extra_credits


def test_limit_exceeded_to_dict_is_the_exact_429_body():
    """The full 429 body. `reset_at` has to arrive as a parseable I1 *string*
    (the FE renders "resets in N days" from it); a raw datetime would blow up the
    JSON encoder at the one moment the user is being asked to pay."""
    err = LimitExceeded(
        code="credit_limit",
        metric="credits",
        current=11,
        limit=8,
        plan="free",
        reset_at=datetime(2026, 8, 1, 0, 0, tzinfo=timezone.utc),
        upgrade_message="Upgrade for more.",
    )
    assert err.to_dict() == {
        "code": "credit_limit",
        "metric": "credits",
        "current": 11,
        "limit": 8,
        "plan": "free",
        "reset_at": "2026-08-01T00:00:00+00:00",
        "upgrade_message": "Upgrade for more.",
    }
    assert datetime.fromisoformat(err.to_dict()["reset_at"]) == err.reset_at
    assert err.http_status == 429


def test_limit_exceeded_defaults_are_serialisable_and_generic():
    """Caps with no reset (social accounts, connection suspension) pass reset_at=None,
    and unlimited-but-locked paths pass limit=None. Both must serialise as JSON null
    rather than raising on `.isoformat()`, and the fallback copy is what the user
    actually reads whenever a call site forgets a bespoke message."""
    err = LimitExceeded(code="c", metric="m", current=1, limit=None, plan="free")
    assert err.to_dict() == {
        "code": "c",
        "metric": "m",
        "current": 1,
        "limit": None,
        "plan": "free",
        "reset_at": None,
        "upgrade_message": "You've reached your plan limit.",
    }
    assert str(err) == "You've reached your plan limit."
    assert err.http_status == 429


def test_credit_shortfall_adds_balance_and_cost_and_keeps_the_rest():
    """An affordability refusal states what the user has and what this needs.

    `current`/`limit` meant four different things across the `credit_limit`
    writers, so the chat bubble and the limit dialog drew "5 / 10 credits used"
    for a user who had 5 and needed 10. The two new keys carry the real numbers;
    `current`/`limit` stay exactly as the writer sent them. Credits are
    fractional (an X-data item costs 0.05), so both keep 2 decimals — an int
    would say "you have 0, this needs 0"."""
    err = CreditShortfall(
        balance=Decimal("0.034"),
        cost=0.05,
        current=0,
        limit=0,
        plan="free",
        upgrade_message="Buy a pack.",
    )
    assert err.to_dict() == {
        "code": "credit_limit",
        "metric": "credits",
        "current": 0,
        "limit": 0,
        "plan": "free",
        "reset_at": None,
        "upgrade_message": "Buy a pack.",
        "balance": 0.03,
        "cost": 0.05,
    }
    # Still a LimitExceeded: the 429 handler and every `except` catch it.
    assert isinstance(err, LimitExceeded)
    assert err.http_status == 429


def test_a_plain_limit_never_sends_balance_or_cost():
    """The pool gate (used of pool) is a real meter: no affordability keys, so
    the renderers keep drawing it as one."""
    body = LimitExceeded(code="credit_limit", metric="credits", current=3, limit=8, plan="free").to_dict()
    assert "balance" not in body
    assert "cost" not in body


def test_feature_locked_to_dict_is_the_exact_403_body():
    """A locked feature is a 403 with no numbers — deliberately a different shape from
    LimitExceeded so the FE shows "upgrade to unlock" instead of "you ran out". `code`
    is hardcoded by the class (never passed in), and `plan` names the tier they are on
    today, which is what the dialog offers to upgrade FROM."""
    err = FeatureLocked(metric=FEATURE_ACCOUNT_ANALYZER, plan="free")
    assert err.to_dict() == {
        "code": "feature_locked",
        "metric": FEATURE_ACCOUNT_ANALYZER,
        "plan": "free",
        "upgrade_message": "This feature requires a higher plan.",
    }
    assert err.http_status == 403


def test_feature_locked_keeps_a_caller_supplied_message():
    """check_profile_audit_monthly_limit passes its own copy ("available on Creator and
    above"). The default must not overwrite it — the generic string tells the user
    nothing about which plan to buy."""
    err = FeatureLocked(
        metric=FEATURE_ACCOUNT_ANALYZER,
        plan="free",
        upgrade_message="The account analyzer is available on Creator and above.",
    )
    assert err.to_dict()["upgrade_message"] == (
        "The account analyzer is available on Creator and above."
    )
    assert str(err) == "The account analyzer is available on Creator and above."


