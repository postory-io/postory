"""What Postory Cloud offers the people of this copy who are not linked to it: the networks this copy has no
app of its own for that they could connect there, and the trial a new account there starts with.

The cloud says it at ``GET /api/copy/offer`` (no key). The beat's tick (``tasks/cloud_sync``) asks at most hourly and
keeps the answer in Redis; requests only read it. A cloud that cannot be reached, or takes no copies, offers nothing;
nor does it with POSTORY_TELEMETRY=off, which promises the cloud hears nothing from this copy unasked.
"""

import json
import logging
import time
from typing import Any, Optional

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

KEY = "cloud-link:offer"
ASKED = "cloud-link:offer:asked"
#: How often the cloud is asked; a failed ask is tried again sooner.
EVERY_S, RETRY_S = 3600, 600
#: Kept past the next ask, so the answer never lapses between two.
KEEP_S = 3 * EVERY_S
#: A request reads Redis at most this often per process.
_MEMO_S = 30
_TIMEOUT = httpx.Timeout(8.0, connect=4.0)
_memo: list = [0.0, {}]


def _ask() -> dict:
    """The cloud's offer as this copy keeps it: ``{"networks": [...], "trial_days": n | None}``, or ``{}``."""
    from .client import http_client

    url = settings.postory_cloud_url.rstrip("/") + "/api/copy/offer"
    try:
        with http_client(timeout=_TIMEOUT, follow_redirects=False) as client:
            answer = client.get(url)
        body = answer.json() if answer.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        body = None
    if not isinstance(body, dict) or body.get("offered") is not True:
        return {}
    networks = [name for name in body.get("networks") or [] if isinstance(name, str)]
    days = body.get("trial_days")
    days = days if isinstance(days, int) and not isinstance(days, bool) and 0 < days <= 365 else None
    return {"networks": networks, "trial_days": days} if networks else {}


def refresh() -> None:
    """Ask the cloud when an hour has passed since the last answer (ten minutes after a failed ask). Never raises."""
    from app.services.task_redis import get_redis

    if not settings.own_network_apps:
        return
    try:
        redis = get_redis()
        if settings.telemetry_off:
            redis.delete(KEY)  # an answer read before it was turned off is not shown for hours after
            return
        if not redis.set(ASKED, "1", nx=True, ex=EVERY_S):
            return
        found = _ask()
        redis.set(KEY, json.dumps(found), ex=KEEP_S)
        if not found:
            redis.expire(ASKED, RETRY_S)
    except Exception:  # noqa: BLE001
        logger.warning("Postory Cloud's offer to copies could not be read", exc_info=True)


def current() -> dict:
    """The offer last read (``{}``: none, or not read yet)."""
    from app.services.task_redis import get_redis

    now = time.monotonic()
    if now - _memo[0] < _MEMO_S:
        return _memo[1]
    try:
        raw = get_redis().get(KEY)
        found = json.loads(raw) if raw else {}
    except Exception:  # noqa: BLE001
        found = {}
    _memo[:] = [now, found if isinstance(found, dict) else {}]
    return _memo[1]


def forget() -> None:
    """This process reads the offer again on its next question."""
    _memo[:] = [0.0, {}]


def settings_page() -> str:
    """Settings → Postory Cloud of this copy, where it is linked."""
    return f"{settings.frontend_url.rstrip('/')}/settings/cloud"


def for_user(user: Any) -> Optional[dict]:
    """What ``user`` could connect by linking this copy to Postory Cloud: the cloud's networks this copy has no app
    for, in the registry's order, its trial's days and where the link is made. None when there is nothing to offer:
    the cloud edition, a user already linked, a server whose link is POSTORY_CLOUD_KEY's, or no such network."""
    from app.services.cloud_accounts import offered
    from app.services.networks.registry import PROVIDERS, open_to_everyone, platforms

    if not settings.own_network_apps or user is None or (settings.postory_cloud_key or "").strip() or offered(user):
        return None
    found = current()
    there = set(found.get("networks") or ())
    networks = [name for name in platforms()
                if name in there and not PROVIDERS[name].paused and not open_to_everyone(PROVIDERS[name])]
    if not networks:
        return None
    return {"networks": networks, "trial_days": found.get("trial_days"), "settings_url": settings_page()}


def refusal(user: Any, platform: Optional[str]) -> Optional[str]:
    """The words for a network ``user`` cannot connect here but could through Postory Cloud; else None."""
    from app.services.networks.registry import PROVIDERS

    offer = for_user(user)
    if offer is None or platform not in offer["networks"]:
        return None
    days = offer["trial_days"]
    trial = f" A new Postory Cloud account starts with a {days}-day free trial." if days else ""
    name = PROVIDERS[platform].network_name
    return (f"This copy of Postory has no {name} app of its own: {name} connects through Postory Cloud. Link this "
            f"copy in Settings → Postory Cloud ({offer['settings_url']}), then connect {name} in Channels.{trial}")


__all__ = ["current", "for_user", "forget", "refresh", "refusal", "settings_page"]
