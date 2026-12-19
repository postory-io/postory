"""Per-IP daily cap and global daily alert on MCP dynamic client registration.

``POST /mcp/register`` is RFC 7591 dynamic client registration: it is
unauthenticated by design (a connector has no credentials yet) and it writes a
row per call. nginx caps the request RATE on that location; this caps the
number of CLIENTS one IP (an IPv6 caller: its /64) can create in a day, which
is the thing that actually fills the table.

The deployment-wide daily count only ALERTS: it is logged as an error and sent
as an event once it reaches ``mcp_dcr_global_daily_cap``, and never refuses. A
refusing global cap would let a handful of addresses spend it and lock every
new user out of connecting an AI app for the rest of the day.

Why an ASGI middleware and not ``@limiter.limit``: the endpoint belongs to the
MCP SDK inside a mounted Starlette app, so there is no FastAPI route function
to decorate. It runs before the mount and answers 429 itself.

It counts clients that were actually CREATED — the check is before the
request, the increment after a 2xx. A rejected registration created no row, so
it spends nobody's budget.

**Fails OPEN.** If Redis is unreachable the registration goes through, with the
failure logged. Two layers still stand behind that decision — nginx's rate cap
on the location, and ``oauth_store._cleanup_stale_clients``, which drops any
client that never produced a grant within 24 hours — and failing closed would
mean a Redis blip stops every new user from connecting an AI app at all. Same
posture as the app-wide limiter (``swallow_errors=True``).
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

import anyio.to_thread
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.config import settings

logger = logging.getLogger(__name__)

#: Both spellings of the DCR endpoint. The mount is at ``/mcp`` and the SDK
#: serves ``/register`` inside it.
REGISTER_PATHS = frozenset({"/mcp/register", "/mcp/register/"})

_IP_PREFIX = "mcp:dcr:ip:"
_GLOBAL_PREFIX = "mcp:dcr:all:"
_DAY_TTL = 2 * 24 * 3600


def _day_bucket() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d")


def _ip_key(ip: str) -> str:
    """The per-IP counter's subject: the limiter's own bucket (an IPv6 address by its /64)."""
    from app.middleware.rate_limit import ip_bucket

    return ip_bucket(ip)


def _is_capped(ip: str) -> str | None:
    """``throttled_ip`` when this IP has hit its daily cap, else None. Never
    raises."""
    from app.services.task_redis import get_redis

    day = _day_bucket()
    try:
        redis = get_redis()
        per_ip = redis.get(f"{_IP_PREFIX}{_ip_key(ip)}:{day}")
    except Exception:
        logger.error(
            "MCP DCR throttle counters unreachable; allowing the registration",
            exc_info=True,
            extra={"failure_kind": "mcp_dcr_throttle_unavailable"},
        )
        return None

    if int(per_ip or 0) >= settings.mcp_dcr_ip_daily_cap:
        logger.warning(
            "MCP DCR per-IP daily cap hit (%s registrations)",
            per_ip,
            extra={"failure_kind": "mcp_dcr_ip_cap"},
        )
        return "throttled_ip"
    return None


def _record_registration(ip: str) -> None:
    """Count one CREATED client. Never raises.

    Counted after the response, and only for a success: the cap is on clients
    that exist, and a request the SDK rejected (malformed body, bad metadata)
    created no row. Charging those would let a stream of malformed posts spend
    a legitimate user's budget — and capping request VOLUME is nginx's job on
    this location, not this middleware's.

    The global count alerts once a day, when it reaches the global cap; it
    never refuses a registration.
    """
    from app.services.task_redis import get_redis

    day = _day_bucket()
    ip_key = f"{_IP_PREFIX}{_ip_key(ip)}:{day}"
    try:
        redis = get_redis()
        pipe = redis.pipeline()
        pipe.incr(ip_key)
        pipe.expire(ip_key, _DAY_TTL)
        pipe.incr(f"{_GLOBAL_PREFIX}{day}")
        pipe.expire(f"{_GLOBAL_PREFIX}{day}", _DAY_TTL)
        results = pipe.execute()
    except Exception:
        logger.error(
            "MCP DCR throttle counter write failed",
            exc_info=True,
            extra={"failure_kind": "mcp_dcr_throttle_unavailable"},
        )
        return
    if int(results[2] or 0) == settings.mcp_dcr_global_daily_cap:
        logger.error(
            "MCP DCR global daily count reached %s registrations (alert only)",
            results[2],
            extra={"failure_kind": "mcp_dcr_global_cap"},
        )
        from app.mcp.telemetry import oauth_error

        oauth_error(
            endpoint="register", http_status=None, oauth_error_code="global_cap_alert"
        )


class McpRegisterThrottleMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (
            scope.get("type") != "http"
            or scope.get("method") != "POST"
            or scope.get("path") not in REGISTER_PATHS
        ):
            await self.app(scope, receive, send)
            return

        # Same client-IP resolution the app-wide limiter uses: nginx overwrites
        # X-Real-IP on every proxied location, so it cannot be forged.
        from app.middleware.rate_limit import get_real_ip

        ip = get_real_ip(Request(scope, receive))
        capped = await anyio.to_thread.run_sync(_is_capped, ip)  # a blocking Redis call: off the loop
        if capped:
            # This logger's WARNING never reaches product analytics; the event does. No IP.
            from app.mcp.telemetry import oauth_error

            oauth_error(endpoint="register", http_status=429, oauth_error_code=capped)
            await JSONResponse(
                {
                    "error": "too_many_requests",
                    "error_description": (
                        "Too many client registrations. Try again tomorrow."
                    ),
                },
                status_code=429,
            )(scope, receive, send)
            return

        created = False

        async def _watching_send(message):
            nonlocal created
            if message["type"] == "http.response.start":
                created = int(message["status"]) < 400
            await send(message)

        await self.app(scope, receive, _watching_send)
        if created:
            await anyio.to_thread.run_sync(_record_registration, ip)
