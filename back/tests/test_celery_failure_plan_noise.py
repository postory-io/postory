"""Plan/access refusals raised inside a Celery task must not file an issue.

`app/main.py` registers a handler for each of `SubscriptionRequired`,
`LimitExceeded` and `FeatureLocked`, so over HTTP they become a 403/429 the
frontend renders as an upgrade dialog and product analytics never hears about them. The
`task_failure` capture in `app/celery_app.py` had no such filter, so the SAME
refusal for the SAME user became an Error Tracking issue purely because a Celery
task was the caller — a lapsed account's auto-run filed `SubscriptionRequired:
Your account is read-only.` into the Active list, next to real
bugs.

The point of these tests is that the filter stays *narrow*: it must never grow
into "swallow exceptions from Celery", and a plan exception wrapped in something
else is a wrapper failure that still reports.
"""

from __future__ import annotations

import app.celery_app as celery_mod
from app.celery_app import _is_expected_plan_outcome
from app.services.access import SubscriptionRequired
from app.services.plan_limits import FeatureLocked, LimitExceeded


def _limit_exceeded() -> LimitExceeded:
    return LimitExceeded(code="posts_limit", metric="posts", current=10, limit=10, plan="starter")


def test_plan_refusals_are_not_failures():
    assert _is_expected_plan_outcome(SubscriptionRequired())
    assert _is_expected_plan_outcome(_limit_exceeded())
    assert _is_expected_plan_outcome(FeatureLocked(metric="video", plan="starter"))


def test_real_failures_still_report():
    assert not _is_expected_plan_outcome(RuntimeError("boom"))
    assert not _is_expected_plan_outcome(ValueError("bad id"))
    # Nothing is inferred from the class name or the HTTP status it maps to —
    # a 403 from the connector layer is a genuine, actionable failure.
    from fastapi import HTTPException

    assert not _is_expected_plan_outcome(HTTPException(status_code=403, detail="banned"))


def test_a_wrapped_plan_refusal_still_reports():
    # The wrapper is what failed. `agent.py` wraps and re-raises, and losing
    # those would be a real regression, so only the exception itself is checked.
    try:
        try:
            raise SubscriptionRequired()
        except SubscriptionRequired as exc:
            raise RuntimeError("auto-run sweep crashed") from exc
    except RuntimeError as outer:
        assert not _is_expected_plan_outcome(outer)


