"""One delivery attempt, its outcome and the retry schedule.

An attempt is three short steps, never a transaction held across the network:

1. **Claim** — the row ``FOR UPDATE SKIP LOCKED``, only while it is ``pending``
   and due; the attempt is counted and ``next_attempt_at`` pushed out by
   :data:`CLAIM_LEASE` before the commit, so the sweep or a second enqueue of
   the same row finds nothing to take while this attempt is in flight.
2. **Send** — ``url_safety.post.post_json_sync``: https only, DNS re-resolved
   and pinned for this attempt (no private address, no rebinding), no
   redirects, a 5 s total deadline, at most 4 KB of the answer read.
3. **Record** — 2xx succeeds; a 410 disables the endpoint (``gone``); anything
   else is retried at the next :data:`RETRY_SCHEDULE` offset from the
   delivery's creation, so the last retry is 24 h after the event, then the
   delivery is ``failed``. An endpoint with no success for
   :data:`FAILING_DISABLE_AFTER` and a full ladder of failures is disabled
   (``failing``); the panel shows it, the owner gets one in-app notification
   (:func:`notify_turned_off`) and re-enables it.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import settings
from app.models.webhook import WebhookDelivery, WebhookEndpoint, WebhookEvent
from app.services.webhooks import signing
from app.utils.url_safety import UnsafeUrlError
from app.utils.url_safety.post import post_json_sync

logger = logging.getLogger(__name__)

#: Seconds after the delivery was created at which each retry is due (the first
#: attempt is immediate): +1 m, 5 m, 30 m, 2 h, 6 h, 12 h, 24 h.
RETRY_SCHEDULE: tuple[int, ...] = (60, 300, 1800, 7200, 21600, 43200, 86400)
MAX_ATTEMPTS = len(RETRY_SCHEDULE) + 1
#: How long a claimed attempt holds the row against a second sender.
CLAIM_LEASE = timedelta(seconds=60)
DEADLINE_S = 5.0
MAX_RESPONSE_BYTES = 4096
FAILING_DISABLE_AFTER = timedelta(days=3)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: Optional[datetime]) -> Optional[datetime]:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def next_attempt_at(created_at: datetime, attempts_made: int, now: datetime) -> Optional[datetime]:
    """When the retry after ``attempts_made`` failed attempts is due, or None
    when the ladder is spent. Never in the past."""
    if attempts_made > len(RETRY_SCHEDULE):
        return None
    due = _aware(created_at) + timedelta(seconds=RETRY_SCHEDULE[attempts_made - 1])
    return max(due, now)


@dataclass(frozen=True)
class Outcome:
    """What one attempt did — ``status`` ``skipped`` when nothing was sent."""

    status: str
    status_code: Optional[int] = None
    error: Optional[str] = None


def _error_code(exc: BaseException) -> str:
    if isinstance(exc, UnsafeUrlError):
        return "private_address" if exc.private else "unsafe_url"
    if isinstance(exc, httpx.TimeoutException):
        return "timeout"
    if isinstance(exc, httpx.ConnectError):
        return "connect"
    if isinstance(exc, httpx.HTTPError):
        return "http_error"
    return "error"


def _authorized(db: Session, endpoint: WebhookEndpoint, event: WebhookEvent) -> bool:
    """The plan still has this webhook, and a key-made one's creating key may still
    receive this event (checked again at each attempt: a key stopped or a plan changed
    after the emit sends nothing more)."""
    from app.services.webhooks.events import EVENT_SCOPES, live_grants, past_plan

    if endpoint.id in past_plan(db, endpoint.user_id):
        return False
    need = EVENT_SCOPES.get(event.type)
    if endpoint.mcp_grant_id is None or need is None:
        return True
    return endpoint.mcp_grant_id in live_grants(db, [endpoint.mcp_grant_id], need)


def _claim(db: Session, delivery_id) -> Optional[tuple[str, str, dict, str]]:
    now = _now()
    delivery = db.execute(
        select(WebhookDelivery).where(
            WebhookDelivery.id == delivery_id,
            WebhookDelivery.status == "pending",
            WebhookDelivery.next_attempt_at <= now,
        ).with_for_update(skip_locked=True)
    ).scalar_one_or_none()
    if delivery is None:
        db.rollback()
        return None
    endpoint = db.get(WebhookEndpoint, delivery.endpoint_id)
    event = db.get(WebhookEvent, delivery.event_id)
    if endpoint is None or event is None or not endpoint.is_enabled or not _authorized(db, endpoint, event):
        delivery.status = "abandoned"
        delivery.next_attempt_at = None
        db.commit()
        return None
    claimed = (endpoint.url, endpoint.secret, dict(event.payload), str(event.id))
    delivery.attempt += 1
    delivery.last_attempt_at = now
    delivery.next_attempt_at = now + CLAIM_LEASE
    db.commit()
    return claimed


def _record(db: Session, delivery_id, *, status_code: Optional[int], error: Optional[str], ms: int) -> Outcome:
    now = _now()
    delivery = db.execute(
        select(WebhookDelivery).where(WebhookDelivery.id == delivery_id).with_for_update()
    ).scalar_one_or_none()
    if delivery is None:  # its event was deleted while in flight (a YouTube Disconnect)
        db.rollback()
        return Outcome("dropped", status_code)
    endpoint = db.execute(
        select(WebhookEndpoint).where(WebhookEndpoint.id == delivery.endpoint_id).with_for_update()
    ).scalar_one()
    delivery.last_status_code = status_code
    delivery.response_ms = ms
    ok = status_code is not None and 200 <= status_code < 300
    if ok:
        delivery.status = "succeeded"
        delivery.last_error = None
        delivery.delivered_at = now
        delivery.next_attempt_at = None
        endpoint.consecutive_failures = 0
        endpoint.last_success_at = now
        db.commit()
        return Outcome("succeeded", status_code)
    delivery.last_error = (error or f"http_{status_code}")[:32]
    endpoint.consecutive_failures = (endpoint.consecutive_failures or 0) + 1
    endpoint.last_failure_at = now
    turned_off = False
    if status_code == 410:
        _disable(db, endpoint, "gone")
        delivery.status, delivery.next_attempt_at = "failed", None
    else:
        due = next_attempt_at(delivery.created_at, delivery.attempt, now)
        delivery.status, delivery.next_attempt_at = ("pending", due) if due else ("failed", None)
        quiet_since = _aware(endpoint.last_success_at or endpoint.created_at) or now
        # Only an enabled endpoint turns off: a second attempt in flight when the
        # first one disabled it records its failure and nothing more.
        if (endpoint.is_enabled and endpoint.consecutive_failures >= MAX_ATTEMPTS
                and quiet_since < now - FAILING_DISABLE_AFTER):
            _disable(db, endpoint, "failing")
            turned_off = True
        if not endpoint.is_enabled and delivery.status == "pending":
            # Off — turned off now, or by a parallel attempt while this one was
            # in flight: its ``abandon_pending`` already marked this row, and
            # re-pending it here would leave it "Retrying" on an off webhook.
            delivery.status, delivery.next_attempt_at = "abandoned", None
    db.commit()
    outcome = Outcome(delivery.status, status_code, delivery.last_error)
    if turned_off:
        notify_turned_off(db, endpoint, now)
    return outcome


def _disable(db: Session, endpoint: WebhookEndpoint, reason: str) -> None:
    endpoint.is_enabled = False
    endpoint.disabled_reason = reason
    abandon_pending(db, [endpoint.id])


#: The bell row a ``failing`` turn-off writes (``contracts/notification_types.json``,
#: the three dicts of ``tasks/telegram_message.py``, the bell's
#: ``notificationCopy.ts`` key of the same name).
NOTIFICATION_TYPE = "webhook_turned_off"
WEBHOOKS_PATH = "/settings/webhooks"


def notify_turned_off(db: Session, endpoint: WebhookEndpoint, at: datetime) -> None:
    """Tell the owner their webhook turned itself off — once per turn-off (the
    dedup key carries the moment). Never raises: the delivery is recorded."""
    try:
        from app.services import notifications

        name = (endpoint.name or "")[:80]
        notifications.upsert(
            db,
            endpoint.user_id,
            type=NOTIFICATION_TYPE,
            dedup_key=f"failing:{endpoint.id}:{int(at.timestamp())}",
            title=f"Webhook turned off: {name}",
            body=(
                f"Postory could not deliver to this webhook for {FAILING_DISABLE_AFTER.days} days, so it turned it off. "
                "Fix your endpoint, then turn the webhook back on."
            ),
            data={
                "webhook_id": str(endpoint.id),
                "reason": "failing",
                "cta": WEBHOOKS_PATH,
                "i18n": notifications.i18n(NOTIFICATION_TYPE, name=name, days=FAILING_DISABLE_AFTER.days),
            },
        )
    except Exception:  # noqa: BLE001 — a notification never fails a delivery
        db.rollback()
        logger.error("Webhook turn-off notification failed (endpoint=%s)", endpoint.id, exc_info=True)


def abandon_pending(db: Session, endpoint_ids) -> None:
    """Pending deliveries of disabled endpoints will not be sent."""
    db.execute(
        update(WebhookDelivery)
        .where(WebhookDelivery.endpoint_id.in_(list(endpoint_ids)), WebhookDelivery.status == "pending")
        .values(status="abandoned", next_attempt_at=None)
        .execution_options(synchronize_session=False)
    )


def attempt(db: Session, delivery_id) -> Outcome:
    """Send one delivery once if it is pending and due; record what happened."""
    claimed = _claim(db, delivery_id)
    if claimed is None:
        return Outcome("skipped")
    url, secret, payload, msg_id = claimed
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    started = time.monotonic()
    status_code: Optional[int] = None
    error: Optional[str] = None
    try:
        result = post_json_sync(
            url, body, headers=signing.headers(secret, msg_id, int(time.time()), body),
            deadline_s=DEADLINE_S, max_response_bytes=MAX_RESPONSE_BYTES,
            allow_private=settings.webhooks_allow_private_targets,
        )
        status_code = result.status_code
    except Exception as exc:  # noqa: BLE001 — every failure is a recorded attempt
        error = _error_code(exc)
        if error in ("error", "http_error"):
            logger.error("Webhook attempt %s failed unexpectedly", delivery_id, exc_info=True)
    return _record(db, delivery_id, status_code=status_code, error=error, ms=int((time.monotonic() - started) * 1000))
