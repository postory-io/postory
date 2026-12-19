"""MCP dynamic client registration throttle: per-IP cap (IPv6 by /64) refuses,
the deployment-wide count only alerts."""

import logging

import pytest
from fakeredis import FakeServer, FakeStrictRedis

from app.config import settings
from app.middleware import mcp_register_throttle as throttle


@pytest.fixture
def redis(monkeypatch):
    client = FakeStrictRedis(server=FakeServer(), decode_responses=True)
    monkeypatch.setattr("app.services.task_redis.get_redis", lambda: client)
    return client


def test_ipv6_counts_by_64_prefix():
    a = throttle._ip_key("2001:db8:1:2::1")
    b = throttle._ip_key("2001:db8:1:2:ffff:ffff:ffff:ffff")
    assert a == b == "2001:db8:1:2::/64"
    assert throttle._ip_key("2001:db8:1:3::1") != a
    assert throttle._ip_key("203.0.113.7") == "203.0.113.7"
    assert throttle._ip_key("::ffff:203.0.113.7") == "203.0.113.7"
    assert throttle._ip_key("not-an-ip") == "not-an-ip"


def test_per_ip_cap_spans_the_whole_ipv6_64(redis, monkeypatch):
    monkeypatch.setattr(settings, "mcp_dcr_ip_daily_cap", 3)
    for i in range(3):
        assert throttle._is_capped(f"2001:db8::{i + 1}") is None
        throttle._record_registration(f"2001:db8::{i + 1}")
    assert throttle._is_capped("2001:db8::abcd") == "throttled_ip"
    assert throttle._is_capped("2001:db9::1") is None


def test_global_cap_alerts_once_and_never_refuses(redis, monkeypatch, caplog):
    monkeypatch.setattr(settings, "mcp_dcr_ip_daily_cap", 1000)
    monkeypatch.setattr(settings, "mcp_dcr_global_daily_cap", 3)
    events = []
    monkeypatch.setattr(
        "app.mcp.telemetry.oauth_error", lambda **kw: events.append(kw)
    )
    with caplog.at_level(logging.ERROR, logger=throttle.__name__):
        for i in range(6):
            ip = f"198.51.100.{i + 1}"
            assert throttle._is_capped(ip) is None
            throttle._record_registration(ip)
    alerts = [r for r in caplog.records if getattr(r, "failure_kind", "") == "mcp_dcr_global_cap"]
    assert len(alerts) == 1
    assert events == [
        {"endpoint": "register", "http_status": None, "oauth_error_code": "global_cap_alert"}
    ]


def test_every_per_ip_limit_counts_an_ipv6_caller_by_its_64():
    """The limiter's own key, not only the registration cap: one /64 is one caller on every per-IP limit."""
    from starlette.requests import Request

    from app.middleware.rate_limit import ip_rate_key, limiter, user_rate_key

    def request(ip):
        return Request({"type": "http", "headers": [(b"x-real-ip", ip.encode())], "client": ("10.0.0.1", 1), "state": {}})

    assert limiter._key_func is ip_rate_key
    assert ip_rate_key(request("2001:db8:1:2::1")) == ip_rate_key(request("2001:db8:1:2:ffff:1:2:3"))
    assert ip_rate_key(request("2001:db8:1:3::1")) != ip_rate_key(request("2001:db8:1:2::1"))
    assert ip_rate_key(request("203.0.113.7")) == "203.0.113.7"
    assert user_rate_key(request("2001:db8:1:2::9")) == ip_rate_key(request("2001:db8:1:2::1"))
