"""Rate limiting configuration using slowapi."""

import hashlib
import ipaddress

from starlette.requests import Request

from slowapi import Limiter

from app.config import settings


def _get_real_ip(request: Request) -> str:
    """The client's IP: the ``X-Real-IP`` the proxy in front sets, else the peer's own address.

    The proxy overwrites ``X-Real-IP`` on every request it passes on, so a client cannot choose it;
    ``X-Forwarded-For`` is never read, since its first value is whatever the client wrote.
    """
    return request.headers.get("X-Real-IP") or request.client.host


#: Public alias — routes need the same client-IP resolution the limiter uses
#: (the per-account login throttle keys its known-good-IP set on it).
get_real_ip = _get_real_ip


def ip_bucket(ip: str) -> str:
    """What a per-IP limit counts: an IPv4 address as is, an IPv6 one by its /64. One subscriber or one
    rented server is handed a whole /64, so counting single addresses there would let one caller rotate
    through endless budgets."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            return str(addr.ipv4_mapped)
        return str(ipaddress.IPv6Network((addr, 64), strict=False))
    return str(addr)


def ip_rate_key(request: Request) -> str:
    """The limiter's per-IP subject (``ip_bucket`` of the client's address)."""
    return ip_bucket(_get_real_ip(request))


def user_rate_key(request: Request) -> str:
    """Throttle an authenticated account, falling back to the trusted client IP."""
    user_id = getattr(request.state, "user_id", None)
    return f"user:{user_id}" if user_id else ip_rate_key(request)


def hash_ip(ip: str) -> str:
    """Stable, salted digest of a client IP — safe to persist and to key Redis on.

    Used by the guest guards' per-IP quota and the A/B assignment log, which
    outlive a request and land in Postgres. Rate-limit buckets themselves stay keyed on the raw IP
    (slowapi never persists them).
    """
    salt = settings.ip_hash_salt or settings.jwt_secret_key
    return hashlib.sha256(f"{salt}:{ip}".encode()).hexdigest()[:32]


# Redis-backed so the counters are shared across uvicorn workers and survive a
# deploy. With slowapi's default in-memory storage each worker kept its own dict,
# making every declared limit effectively `limit × worker_count` and resetting it
# on every restart. `swallow_errors` keeps a Redis outage from 500-ing every
# rate-limited route — limits fail open rather than taking the API down.
#
# `in_memory_fallback_enabled` is what stops "fail open" meaning "no limit at
# all". With only `swallow_errors=True`, a Redis restart silently
# removed *every* limit in the app — login, register, forgot-password — with no
# alert, which is a free window for a credential-stuffing run. Now a storage
# failure degrades to per-worker in-memory counters instead.
#
# Deliberately NOT `swallow_errors=False`: that turns a Redis blip into a 500 on
# login and password reset, i.e. a total auth outage for real users, which is a
# worse failure than a degraded limit. (There is also no `on_breakdown` hook on
# the installed slowapi — the parameter simply does not exist.)
#
# `in_memory_fallback_enabled` alone, with NO `in_memory_fallback` list: passing
# limits there installs them as fallback *defaults*, which REPLACE each route's
# own declaration while Redis is down — so `/auth/login`, declared at 10/minute,
# would quietly become whatever the fallback says. A weakening exactly when the
# storage is unhealthy is the opposite of the point. Bare `_enabled` keeps every
# declared limit and only swaps where the counters live.
limiter = Limiter(
    key_func=ip_rate_key,
    storage_uri=settings.redis_url,
    swallow_errors=True,
    in_memory_fallback_enabled=True,
)
