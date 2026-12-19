"""Auto-plug's pure rules: the check schedule, how a send's
exception becomes an outcome, the plug's fields and the networks it gates on."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from app.services.networks.registry import supports
from app.services.plugs import codes, config, schedule
from app.services.plugs.fire import classify

T0 = datetime(2026, 11, 21, 12, 0, tzinfo=timezone.utc)


def test_first_check_five_minutes_in():
    assert schedule.first_check_at(T0, T0 + timedelta(hours=24)) == T0 + timedelta(minutes=5)


@pytest.mark.parametrize(
    "elapsed, gap",
    [
        (timedelta(minutes=5), timedelta(minutes=5)),  # clamped up to 5 min
        (timedelta(minutes=40), timedelta(minutes=20)),  # half the elapsed time
        (timedelta(hours=20), timedelta(hours=6)),  # clamped down to 6 h
    ],
)
def test_next_check_is_half_the_elapsed_time_clamped(elapsed, gap):
    deadline = T0 + timedelta(days=7)
    assert schedule.next_check_at(T0, deadline, T0 + elapsed) == T0 + elapsed + gap


def test_next_check_never_past_deadline_and_none_at_it():
    deadline = T0 + timedelta(hours=1)
    assert schedule.next_check_at(T0, deadline, T0 + timedelta(minutes=50)) == deadline
    assert schedule.next_check_at(T0, deadline, deadline) is None


def test_failed_read_at_deadline_retries_within_grace():
    deadline = T0 + timedelta(hours=1)
    assert schedule.retry_after_failed_read(deadline, deadline) == deadline + schedule.RETRY_GAP
    assert schedule.retry_after_failed_read(deadline, deadline + schedule.GRACE) is None


def _http(status, failure_code=None):
    exc = HTTPException(status_code=status, detail="x")
    if failure_code:
        exc.failure_code = failure_code
    return exc


@pytest.mark.parametrize(
    "exc, code, retryable",
    [
        (_http(429), codes.RATE_LIMITED, True),
        (httpx.ConnectError("no route"), codes.PLATFORM_ERROR, True),
        (httpx.ReadTimeout("lost"), codes.UNCONFIRMED, False),
        (_http(401), codes.AUTH, False),
        (_http(400, "x_reauth_required"), codes.AUTH, False),
        (_http(403), codes.AUTH, False),
        (_http(400), codes.REFUSED, False),
        (_http(503), codes.PLATFORM_ERROR, True),
        (_http(502), codes.PLATFORM_ERROR, False),
    ],
)
def test_send_exception_outcomes(exc, code, retryable):
    outcome = classify(exc)
    assert (outcome.code, outcome.retryable) == (code, retryable)


def test_capabilities_x_bluesky_threads_not_linkedin():
    for platform in ("x", "bluesky", "threads"):
        assert supports(platform, config.REPLY) and supports(platform, config.REPOST)
    assert not supports("linkedin", config.REPLY) and not supports("linkedin", config.REPOST)


def _post(**kw):
    base = {"plug_min_likes": None, "plug_window_minutes": None, "plug_reply": None, "plug_repost": False}
    return SimpleNamespace(**{**base, **kw})


def test_plug_active_needs_threshold_and_an_action():
    assert not config.plug_active(_post(plug_reply="hi"))
    assert not config.plug_active(_post(plug_min_likes=5, plug_reply="   "))
    assert config.plug_active(_post(plug_min_likes=5, plug_repost=True))
    assert config.actions_for(_post(plug_min_likes=5, plug_reply="hi", plug_repost=True), "linkedin") == (False, False)


class _Data(SimpleNamespace):
    @property
    def model_fields_set(self):
        return set(vars(self))


def test_apply_fields_clears_all_with_threshold_and_defaults_window(monkeypatch):
    user = SimpleNamespace(plan="growth")
    monkeypatch.setattr("app.services.plan_limits.plan_features.require", lambda *_: None)
    post = _post(plug_min_likes=5, plug_window_minutes=60, plug_reply="hi", plug_repost=True)
    config.apply_plug_fields(post, _Data(plug_min_likes=None), user=user)
    assert (post.plug_window_minutes, post.plug_reply, post.plug_repost) == (None, None, False)
    config.apply_plug_fields(post, _Data(plug_min_likes=3, plug_reply=" go "), user=user)
    assert (post.plug_window_minutes, post.plug_reply) == (config.DEFAULT_WINDOW_MINUTES, "go")
