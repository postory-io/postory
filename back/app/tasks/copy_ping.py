"""This copy's weekly ping to Postory Cloud: how many copies run and how many are linked. The open edition's alone.

It sends exactly ``{install_id, version, edition, linked, users_bucket}`` to ``POST /api/copy/ping`` at
POSTORY_CLOUD_URL, at most once a week: an id made of this server's own secret (the same at every start, nothing to
read back from it), the release, the edition, whether an account here is linked to Postory Cloud, and about how many
accounts there are. Nothing else: no address, email, domain, name or content. POSTORY_TELEMETRY=off sends nothing.
"""

import hashlib
import hmac
import logging

import httpx
from celery import shared_task

from app.config import settings

logger = logging.getLogger(__name__)

#: Beat asks every five minutes; a copy pings when its week is up, so a new one is counted minutes after it starts.
WEEK = 7 * 24 * 3600 - 3600
#: A ping the cloud did not take is tried again a day later, not at the next ask.
AFTER_FAILURE = 24 * 3600
SENT_KEY = "copy-ping:sent"
TIMEOUT = httpx.Timeout(10.0, connect=5.0)
_OFF = {"off", "false", "0", "no"}


def enabled() -> bool:
    from app import edition

    return not edition.CLOUD and (settings.postory_telemetry or "").strip().lower() not in _OFF


def install_id() -> str:
    """Stable for this server, and no way back to its secret."""
    return hmac.new(settings.jwt_secret_key.encode(), b"postory copy ping install id", hashlib.sha256).hexdigest()[:32]


def users_bucket(count: int) -> str:
    if count <= 1:
        return str(max(count, 0))
    if count <= 5:
        return "2-5"
    if count <= 20:
        return "6-20"
    return "21+"


def payload(db) -> dict:
    from app.models.sync import CloudLink
    from app.models.user import User

    return {
        "install_id": install_id(),
        "version": settings.app_version,
        "edition": "open",
        "linked": db.query(CloudLink.user_id).first() is not None,
        "users_bucket": users_bucket(db.query(User.id).count()),
    }


def send(body: dict) -> bool:
    url = settings.postory_cloud_url.rstrip("/") + "/api/copy/ping"
    try:
        answer = httpx.post(url, json=body, timeout=TIMEOUT)
    except httpx.HTTPError as exc:
        logger.warning("Postory Cloud did not take this copy's weekly ping: %s", type(exc).__name__)
        return False
    if answer.status_code >= 300:
        logger.warning("Postory Cloud did not take this copy's weekly ping: HTTP %s", answer.status_code)
        return False
    return True


@shared_task(name="app.tasks.copy_ping.ping", ignore_result=True)
def ping() -> bool:
    """Send the week's ping when it is due. Never raises, never retries before its time."""
    if not enabled():
        return False
    from app.database import SessionLocal
    from app.services.task_redis import get_redis

    try:
        redis = get_redis()
        if redis.exists(SENT_KEY):
            return False
        with SessionLocal() as db:
            body = payload(db)
        if not redis.set(SENT_KEY, "1", nx=True, ex=WEEK):
            return False
    except Exception as exc:  # Redis or the database down: the next ask tries again
        logger.warning("This copy's weekly ping was not made: %s", type(exc).__name__)
        return False
    if send(body):
        return True
    try:
        redis.set(SENT_KEY, "1", ex=AFTER_FAILURE)
    except Exception:
        pass
    return False
