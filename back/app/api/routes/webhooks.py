"""AI apps → Webhooks (``/api/webhooks``): the web's list, create, change,
delete, rotate, test and delivery log, on the login session.

Thin handlers over ``services/webhooks/endpoints.py``. Never reachable with an
API key or an MCP token (``get_current_active_user`` refuses both); the same
operations for a key are ``/api/v1/webhooks``. Create and rotate answer the
plaintext secret once; nothing else returns it.
"""

from __future__ import annotations

from typing import Annotated, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.middleware.rate_limit import limiter
from app.models.user import User
from app.schemas.storable_text import StorableTextModel
from app.services.webhooks import endpoints as service
from app.services.webhooks.events import EVENT_TYPES
from app.services.plan_limits import plan_features

router = APIRouter(prefix="/webhooks", tags=["webhooks"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]

_STATUS = {"not_found": 404, "conflict": 409, "private_address": 422, "invalid_argument": 422, "scope_required": 403}


def _refuse(exc: service.WebhookError) -> HTTPException:
    return HTTPException(
        status_code=_STATUS.get(exc.code, 400),
        detail={"code": exc.code, "message": exc.message, **exc.fields},
    )


class WebhookResponse(BaseModel):
    id: str
    name: str
    url: str
    events: list[str]
    #: ``None`` = every account.
    connection_ids: Optional[list[str]] = None
    is_enabled: bool
    #: ``user`` | ``revoked`` | ``gone`` | ``failing`` | ``plan`` while turned off.
    disabled_reason: Optional[str] = None
    created_via: str
    #: ``whsec_…`` and the secret's last four characters — never the secret.
    secret_hint: str
    consecutive_failures: int
    created_at: Optional[str] = None
    last_success_at: Optional[str] = None
    last_failure_at: Optional[str] = None


class WebhooksResponse(BaseModel):
    webhooks: list[WebhookResponse]
    #: The event vocabulary, so the form renders the server's names.
    available_events: list[str]
    max_webhooks: int


class WebhookSecretResponse(BaseModel):
    """A created or rotated webhook: the only answer carrying the secret."""

    webhook: WebhookResponse
    secret: str


class WebhookDeliveryResponse(BaseModel):
    id: str
    event_id: str
    event_type: str
    #: ``pending`` | ``succeeded`` | ``failed`` | ``abandoned``.
    status: str
    attempt: int
    last_status_code: Optional[int] = None
    last_error: Optional[str] = None
    response_ms: Optional[int] = None
    next_attempt_at: Optional[str] = None
    created_at: Optional[str] = None
    delivered_at: Optional[str] = None


class WebhookDeliveriesResponse(BaseModel):
    webhook_id: str
    deliveries: list[WebhookDeliveryResponse]


class CreateWebhookRequest(StorableTextModel):
    url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    events: list[str] = Field(min_length=1, max_length=10)
    name: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)]] = None
    connection_ids: Optional[list[str]] = Field(default=None, max_length=50)


class UpdateWebhookRequest(StorableTextModel):
    url: Optional[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]] = None
    events: Optional[list[str]] = Field(default=None, min_length=1, max_length=10)
    name: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)]] = None
    #: Sent (even as ``null``) = replace the account filter; ``null`` or ``[]`` = every account.
    connection_ids: Optional[list[str]] = Field(default=None, max_length=50)
    is_enabled: Optional[bool] = None


@router.get("", response_model=WebhooksResponse)
def list_webhooks(current_user: CurrentUser, db: DbSession) -> WebhooksResponse:
    """The user's webhooks, newest first."""
    return WebhooksResponse(
        webhooks=[WebhookResponse(**row) for row in service.list_endpoints(db, current_user.id)],
        available_events=list(EVENT_TYPES),
        max_webhooks=plan_features.cap(current_user, "webhooks"),
    )


@router.post("", response_model=WebhookSecretResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit("30/hour")
def create_webhook(
    request: Request, body: CreateWebhookRequest, current_user: CurrentUser, db: DbSession,
) -> WebhookSecretResponse:
    """Create a webhook. The signing secret is in this answer only."""
    try:
        row, secret = service.create_endpoint(
            db, current_user.id, url=body.url, events_=body.events, name=body.name,
            connection_ids=body.connection_ids, created_via="web",
        )
    except service.WebhookError as exc:
        raise _refuse(exc) from None
    return WebhookSecretResponse(webhook=WebhookResponse(**row), secret=secret)


@router.patch("/{webhook_id}", response_model=WebhookResponse)
@limiter.limit("120/hour")
def update_webhook(
    request: Request, webhook_id: UUID, body: UpdateWebhookRequest, current_user: CurrentUser, db: DbSession,
) -> WebhookResponse:
    """Change the URL, events, name, accounts, or turn it on or off."""
    try:
        row = service.update_endpoint(
            db, current_user.id, webhook_id, url=body.url, events_=body.events, name=body.name,
            connection_ids=body.connection_ids, set_connections="connection_ids" in body.model_fields_set,
            is_enabled=body.is_enabled,
        )
    except service.WebhookError as exc:
        raise _refuse(exc) from None
    return WebhookResponse(**row)


@router.delete("/{webhook_id}")
def delete_webhook(webhook_id: UUID, current_user: CurrentUser, db: DbSession) -> dict:
    """Delete a webhook and its delivery log."""
    try:
        return service.delete_endpoint(db, current_user.id, webhook_id)
    except service.WebhookError as exc:
        raise _refuse(exc) from None


@router.post("/{webhook_id}/rotate-secret", response_model=WebhookSecretResponse)
@limiter.limit("30/hour")
def rotate_webhook_secret(
    request: Request, webhook_id: UUID, current_user: CurrentUser, db: DbSession,
) -> WebhookSecretResponse:
    """A new signing secret, used from the next delivery on."""
    try:
        row, secret = service.rotate_secret(db, current_user.id, webhook_id)
    except service.WebhookError as exc:
        raise _refuse(exc) from None
    return WebhookSecretResponse(webhook=WebhookResponse(**row), secret=secret)


@router.post("/{webhook_id}/test", response_model=WebhookDeliveryResponse)
@limiter.limit("30/hour")
def test_webhook(
    request: Request, webhook_id: UUID, current_user: CurrentUser, db: DbSession,
) -> WebhookDeliveryResponse:
    """Send a signed ``webhook.test`` now and answer how the endpoint replied."""
    try:
        return WebhookDeliveryResponse(**service.send_test(db, current_user.id, webhook_id))
    except service.WebhookError as exc:
        raise _refuse(exc) from None


@router.get("/{webhook_id}/deliveries", response_model=WebhookDeliveriesResponse)
def list_webhook_deliveries(
    webhook_id: UUID, current_user: CurrentUser, db: DbSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> WebhookDeliveriesResponse:
    """The newest deliveries: status, response code and the next retry."""
    try:
        return WebhookDeliveriesResponse(**service.list_deliveries(db, current_user.id, webhook_id, limit=limit))
    except service.WebhookError as exc:
        raise _refuse(exc) from None
