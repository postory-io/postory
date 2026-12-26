"""A user's webhook endpoints: create, list, change, delete, rotate the secret,
send a test, read the delivery log — and disabling the endpoints a revoked key
made (``disable_grant_webhooks``, beside ``cancel_grant_deliveries`` in
``mcp/grant_lifecycle.revoke_row``).

Two transports call this module: the web's ``/api/webhooks`` (login session,
every event allowed) and the public ``/api/v1/webhooks`` (an API key: the
events — those a change keeps as well as those it sets — must be within the key's scopes — ``post.*`` needs ``postory:read``,
``reply.received`` and ``import.completed`` need ``postory:data``). A refusal
is a :class:`WebhookError` with a stable ``code`` each transport maps to its
own error shape. The plaintext secret is answered only by create and rotate.

Mutations commit the session they are given (``get_db`` never commits).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Iterable, Optional
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.config import settings
from app.models.social_connection import SocialConnection
from app.models.webhook import WebhookDelivery, WebhookEndpoint, WebhookEvent
from app.services.webhooks import deliver, events, signing
from app.utils.url_safety import UnsafeUrlError, assert_safe_url
from app.utils.url_safety.post import check_target

#: Endpoints per user (enabled or not).
MAX_ENDPOINTS = 10
DELIVERY_LOG_LIMIT = 100


class WebhookError(ValueError):
    """A refusal: ``code`` is the stable contract (``invalid_argument``,
    ``private_address``, ``scope_required``, ``not_found``, ``conflict``).
    An ``invalid_argument`` from the URL or event checks also carries
    ``reason`` (``too_long``, ``bad_url``, ``host_unresolved``, ``no_events``,
    ``unknown_event``): a client words the refusal by it, never by the English
    ``message``. Both transports carry ``fields`` as they are."""

    def __init__(self, code: str, message: str, **fields: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.fields = fields


def _iso(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _row(ep: WebhookEndpoint, past_plan: bool) -> dict:
    return {
        "id": str(ep.id),
        "name": ep.name,
        "url": ep.url,
        "events": list(ep.events or []),
        "connection_ids": list(ep.connection_ids) if ep.connection_ids is not None else None,
        "is_enabled": bool(ep.is_enabled) and not past_plan,
        "disabled_reason": "plan" if past_plan else ep.disabled_reason,
        "created_via": ep.created_via,
        "secret_hint": f"{signing.SECRET_PREFIX}…{(ep.secret or '')[-4:]}",
        "consecutive_failures": ep.consecutive_failures or 0,
        "created_at": _iso(ep.created_at),
        "last_success_at": _iso(ep.last_success_at),
        "last_failure_at": _iso(ep.last_failure_at),
    }


def row(db: Session, ep: WebhookEndpoint) -> dict:
    """The webhook as every surface answers it: one past the plan is off (``plan``)."""
    return _row(ep, ep.id in events.past_plan(db, ep.user_id))


# --------------------------------------------------------------------------- #
# Validation
# --------------------------------------------------------------------------- #
def _url(url: str) -> str:
    url = (url or "").strip()
    if len(url) > 2000:
        raise WebhookError(
            "invalid_argument", "The URL is too long (2,000 characters at most).", reason="too_long",
        )
    allow = settings.webhooks_allow_private_targets
    try:
        check_target(url, allow_private=allow)
    except UnsafeUrlError:
        raise WebhookError(
            "invalid_argument", "The webhook URL must be an https:// address with no user name or password.",
            reason="bad_url",
        ) from None
    if not allow:
        try:
            assert_safe_url(url)
        except UnsafeUrlError as exc:
            if exc.private:
                raise WebhookError(
                    "private_address", "The webhook URL points to a private or local address; use a public one.",
                ) from None
            raise WebhookError(
                "invalid_argument", "The webhook URL's host does not resolve.", reason="host_unresolved",
            ) from None
    return url


def _events(values: Iterable[str], scopes: Optional[frozenset[str]]) -> list[str]:
    chosen = list(dict.fromkeys(values or []))
    unknown = [e for e in chosen if e not in events.EVENT_SCOPES]
    if not chosen or unknown:
        raise WebhookError(
            "invalid_argument", "Choose one or more events: " + ", ".join(events.EVENT_TYPES) + ".",
            allowed=list(events.EVENT_TYPES), reason="unknown_event" if unknown else "no_events",
        )
    if scopes is not None:
        for name in chosen:
            need = events.EVENT_SCOPES[name]
            if need not in scopes:
                raise WebhookError(
                    "scope_required",
                    f"The {name} event needs one more permission.",
                    required_scope=need, event=name,
                )
    return chosen


def _authorize(db: Session, ep: WebhookEndpoint, scopes: Optional[frozenset[str]]) -> None:
    """An API key changes, re-points or deletes a webhook only when it holds the
    scope of every event the webhook already subscribes to — else a base key
    could redirect a web-made ``reply.received`` webhook to its own URL."""
    if scopes is None:
        return
    for name in ep.events or []:
        need = events.EVENT_SCOPES.get(name)
        if need is not None and need not in scopes:
            db.rollback()
            raise WebhookError(
                "scope_required",
                f"This webhook receives {name}, which needs one more permission.",
                required_scope=need, event=name,
            )


def _connections(db: Session, user_id, values: Optional[Iterable[str]]) -> Optional[list[str]]:
    if values is None:
        return None
    wanted = list(dict.fromkeys(str(v) for v in values))
    if not wanted:
        return None
    try:
        ids = [UUID(v) for v in wanted]
    except ValueError:
        raise WebhookError("invalid_argument", "connection_ids must be account ids.") from None
    found = set(db.execute(select(SocialConnection.id).where(
        SocialConnection.user_id == user_id, SocialConnection.id.in_(ids),
    )).scalars())
    if found:
        # A channel paused past the plan's channels is not one of the user's accounts here.
        from app.services.plan_limits import paused_connection_ids

        found -= paused_connection_ids(db, user_id)
    if len(found) != len(ids):
        raise WebhookError("not_found", "One of connection_ids is not one of your accounts.")
    return [str(i) for i in ids]


def _name(name: Optional[str], url: str) -> str:
    name = (name or "").strip()[:80]
    return name or (url.split("//", 1)[-1].split("/", 1)[0])[:80]


# --------------------------------------------------------------------------- #
# CRUD
# --------------------------------------------------------------------------- #
def load(db: Session, user_id, endpoint_id, *, lock: bool = False) -> WebhookEndpoint:
    try:
        key = endpoint_id if isinstance(endpoint_id, UUID) else UUID(str(endpoint_id))
    except ValueError:
        raise WebhookError("not_found", "No such webhook.") from None
    query = select(WebhookEndpoint).where(WebhookEndpoint.id == key, WebhookEndpoint.user_id == user_id)
    ep = db.execute(query.with_for_update() if lock else query).scalar_one_or_none()
    if ep is None:
        raise WebhookError("not_found", "No such webhook.")
    return ep


def list_endpoints(db: Session, user_id) -> list[dict]:
    rows = db.execute(
        select(WebhookEndpoint).where(WebhookEndpoint.user_id == user_id).order_by(WebhookEndpoint.created_at.desc())
    ).scalars()
    over = events.past_plan(db, user_id)
    return [_row(ep, ep.id in over) for ep in rows]


def create_endpoint(
    db: Session, user_id, *, url: str, events_: Iterable[str], name: Optional[str] = None,
    connection_ids: Optional[Iterable[str]] = None, created_via: str = "web",
    grant_id=None, scopes: Optional[frozenset[str]] = None,
) -> tuple[dict, str]:
    """A new endpoint and its plaintext secret (answered once)."""
    url = _url(url)
    chosen = _events(events_, scopes)
    conns = _connections(db, user_id, connection_ids)
    # The user row lock serialises two creates racing past the cap.
    from app.models.user import User
    from app.services.plan_limits import PlanLimit, plan_features

    user = db.execute(select(User).where(User.id == user_id).with_for_update()).scalar_one()
    count = db.execute(select(func.count()).where(WebhookEndpoint.user_id == user_id)).scalar() or 0
    if count >= MAX_ENDPOINTS:
        db.rollback()
        raise WebhookError(
            "conflict", f"You have {MAX_ENDPOINTS} webhooks, the most there can be; delete one first.",
            limit=MAX_ENDPOINTS,
        )
    try:
        plan_features.require_up_to(user, "webhooks", count + 1, used=count)
    except PlanLimit:
        db.rollback()  # release the lock
        raise
    secret = signing.new_secret()
    ep = WebhookEndpoint(
        id=uuid.uuid4(), user_id=user_id, name=_name(name, url), url=url, secret=secret, events=chosen,
        connection_ids=conns, is_enabled=True, created_via=(created_via or "web")[:8], mcp_grant_id=grant_id,
    )
    db.add(ep)
    db.commit()
    db.refresh(ep)
    return row(db, ep), secret


def _require_room(db: Session, ep: WebhookEndpoint) -> None:
    """The plan has room to turn ``ep`` on beside those already on, or ``PlanLimit``."""
    from app.models.user import User
    from app.services.plan_limits import PlanLimit, plan_features

    others = db.execute(select(func.count()).where(
        WebhookEndpoint.user_id == ep.user_id, WebhookEndpoint.is_enabled.is_(True), WebhookEndpoint.id != ep.id,
    )).scalar() or 0
    try:
        plan_features.require_up_to(db.get(User, ep.user_id), "webhooks", others + 1, used=others)
    except PlanLimit:
        db.rollback()  # release the lock
        raise


def update_endpoint(
    db: Session, user_id, endpoint_id, *, url: Optional[str] = None, events_: Optional[Iterable[str]] = None,
    name: Optional[str] = None, connection_ids: Optional[Iterable[str]] = None, set_connections: bool = False,
    is_enabled: Optional[bool] = None, scopes: Optional[frozenset[str]] = None, grant_id=None,
) -> dict:
    """Change what is given. ``set_connections`` with ``connection_ids=None``
    (or empty) means every account again. Re-enabling clears the reason and the
    failure streak; a webhook its revoked key disabled is re-enabled only from
    the web, which takes it over (it no longer follows that key). A key or
    grant (``grant_id``) that points the webhook at a new URL takes it over:
    revoking that key then turns it off, as it does the webhooks it created."""
    checked_url = None
    if url is not None:
        # The webhook is theirs before any name is looked up for it (a lookup of a host that never answers,
        # asked for a webhook that is no one's, held a database connection per request), and DNS before the row lock.
        load(db, user_id, endpoint_id)
        checked_url = _url(url)
    ep = load(db, user_id, endpoint_id, lock=True)
    _authorize(db, ep, scopes)
    if checked_url is not None:
        ep.url = checked_url
        if grant_id is not None:
            ep.mcp_grant_id = grant_id
    if events_ is not None:
        ep.events = _events(events_, scopes)
    if name is not None:
        ep.name = _name(name, ep.url)
    if set_connections:
        ep.connection_ids = _connections(db, user_id, connection_ids)
    if is_enabled is True and (not ep.is_enabled or ep.id in events.past_plan(db, user_id)):
        _require_room(db, ep)
        if ep.disabled_reason == "revoked":
            if scopes is not None:
                db.rollback()
                raise WebhookError(
                    "conflict", "This webhook was turned off when the API key or AI app that set it up lost access; turn it on in Postory.",
                )
            ep.mcp_grant_id = None
        ep.is_enabled, ep.disabled_reason, ep.consecutive_failures = True, None, 0
    elif is_enabled is False and ep.is_enabled:
        ep.is_enabled, ep.disabled_reason = False, "user"
        deliver.abandon_pending(db, [ep.id])
    db.commit()
    db.refresh(ep)
    return row(db, ep)


def delete_endpoint(db: Session, user_id, endpoint_id, *, scopes: Optional[frozenset[str]] = None) -> dict:
    ep = load(db, user_id, endpoint_id, lock=True)
    _authorize(db, ep, scopes)
    answer = {"id": str(ep.id), "deleted": True}
    db.delete(ep)
    db.commit()
    return answer


def rotate_secret(
    db: Session, user_id, endpoint_id, *, scopes: Optional[frozenset[str]] = None,
) -> tuple[dict, str]:
    """A new secret, effective from the next attempt; the old one stops."""
    ep = load(db, user_id, endpoint_id, lock=True)
    _authorize(db, ep, scopes)
    secret = signing.new_secret()
    ep.secret = secret
    db.commit()
    db.refresh(ep)
    return row(db, ep), secret


def disable_grant_webhooks(db: Session, grant_id) -> int:
    """Disable every enabled endpoint the grant (an API key) created; the
    caller commits with the revoke. Returns how many."""
    ids = list(db.execute(
        update(WebhookEndpoint)
        .where(WebhookEndpoint.mcp_grant_id == grant_id, WebhookEndpoint.is_enabled.is_(True))
        .values(is_enabled=False, disabled_reason="revoked")
        .returning(WebhookEndpoint.id)
        .execution_options(synchronize_session=False)
    ).scalars())
    if ids:
        deliver.abandon_pending(db, ids)
    return len(ids)


# --------------------------------------------------------------------------- #
# Test send and the delivery log
# --------------------------------------------------------------------------- #
def _delivery_row(delivery: WebhookDelivery, event_type: str) -> dict:
    return {
        "id": str(delivery.id),
        "event_id": str(delivery.event_id),
        "event_type": event_type,
        "status": delivery.status,
        "attempt": delivery.attempt,
        "last_status_code": delivery.last_status_code,
        "last_error": delivery.last_error,
        "response_ms": delivery.response_ms,
        "next_attempt_at": _iso(delivery.next_attempt_at) if delivery.status == "pending" else None,
        "created_at": _iso(delivery.created_at),
        "delivered_at": _iso(delivery.delivered_at),
    }


def send_test(db: Session, user_id, endpoint_id) -> dict:
    """Send a ``webhook.test`` to this endpoint now (enabled or not is the
    caller's business: a disabled one is refused) and answer the delivery."""
    ep = load(db, user_id, endpoint_id)
    if not row(db, ep)["is_enabled"]:
        raise WebhookError("conflict", "This webhook is turned off; turn it on to send a test.")
    (delivery_id,) = events.emit(
        db, user_id=user_id, type=events.WEBHOOK_TEST, endpoint=ep, enqueue=False,
        data={"endpoint_id": str(ep.id), "message": "Test event from Postory."},
        dedupe_key=f"{events.WEBHOOK_TEST}:{ep.id}:{uuid.uuid4()}",
    )
    db.commit()
    deliver.attempt(db, delivery_id)
    delivery = db.get(WebhookDelivery, delivery_id)
    db.refresh(delivery)
    return _delivery_row(delivery, events.WEBHOOK_TEST)


def list_deliveries(db: Session, user_id, endpoint_id, *, limit: int = 50) -> dict:
    ep = load(db, user_id, endpoint_id)
    limit = max(1, min(int(limit or 50), DELIVERY_LOG_LIMIT))
    rows = db.execute(
        select(WebhookDelivery, WebhookEvent.type)
        .join(WebhookEvent, WebhookEvent.id == WebhookDelivery.event_id)
        .where(WebhookDelivery.endpoint_id == ep.id)
        .order_by(WebhookDelivery.created_at.desc(), WebhookDelivery.id.desc())
        .limit(limit)
    ).all()
    return {"webhook_id": str(ep.id), "deliveries": [_delivery_row(d, t) for d, t in rows]}
