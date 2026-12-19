"""``/api/v1/webhooks`` — a key's webhooks: the MCP webhook tools'
operations (``mcp/tools_webhooks.py``, the API and the MCP server
expose the same operations) over ``services/webhooks/endpoints.py``, run
through the guard like every v1 route.

Reads are class READ; changes are WRITE (rate WRITE), so the kill switch and
the user's WRITE bucket hold. An event is subscribed to only within the key's
scopes: ``post.*`` needs ``postory:read``, ``reply.received`` and
``import.completed`` need ``postory:data`` (``scope_required`` otherwise). A
webhook a key creates follows the key: revoking it turns the webhook off.

:data:`events_router` is not served: it is the public OpenAPI document's
``webhooks`` section (``v1.public_openapi``) — one entry per event with its
signed body, built from ``services/webhooks/payloads.py``.
"""

from __future__ import annotations

from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, create_model

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1._common import Answer, op, public_router
from app.api.v1_invoke import idempotent, invoke
from app.edition_text import sold
from app.mcp import tools_webhooks  # noqa: F401 — registers the operations
from app.mcp.scopes import SCOPE_DATA, label
from app.services.webhooks import signing
from app.services.webhooks.events import EVENT_DATA_MODELS

router = public_router("Webhooks")

WebhookId = Annotated[str, Path(max_length=36)]


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #
class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


EventName = Literal["post.published", "post.failed", "post.scheduled", "reply.received", "import.completed"]


_URL = "Where Postory POSTs each event: an `https://` URL on a public address, no user name or password."
_EVENTS = (
    "The events to send, 1 to 10. `reply.received` and `import.completed` need a key with the `postory:data` "
    f"scope ({label(SCOPE_DATA)}); otherwise `scope_required`."
)
_NAME = "Your label for it, up to 80 characters."
AccountIds = Annotated[Optional[list[Annotated[str, Field(max_length=36)]]], Field(max_length=50)]


class CreateWebhookBody(_Body):
    url: Annotated[str, Field(min_length=1, max_length=2000)] = Field(description=_URL)
    events: Annotated[list[EventName], Field(min_length=1, max_length=10)] = Field(description=_EVENTS)
    name: Annotated[Optional[str], Field(max_length=80)] = Field(None, description=_NAME)
    connection_ids: AccountIds = Field(
        None, description="Only these accounts' post and reply events (up to 50). Omitted: every account.",
    )


class UpdateWebhookBody(_Body):
    """Only what is sent changes."""

    url: Annotated[Optional[str], Field(min_length=1, max_length=2000)] = Field(None, description=_URL)
    events: Annotated[Optional[list[EventName]], Field(min_length=1, max_length=10)] = Field(
        None, description="REPLACES the events. " + _EVENTS,
    )
    name: Annotated[Optional[str], Field(max_length=80)] = Field(None, description=_NAME)
    connection_ids: AccountIds = Field(
        None, description="REPLACES the accounts whose events are sent (up to 50); `[]` = every account again.",
    )
    is_enabled: Optional[bool] = Field(None, description="`false` turns the webhook off, `true` back on.")


class WebhookAnswer(Answer):
    id: str
    name: str
    url: str
    events: list[str]
    connection_ids: Optional[list[str]] = None
    is_enabled: bool
    disabled_reason: Optional[str] = Field(
        None,
        description=(
            f"Why it is off: `user`, `revoked` (its API key), `gone` (it answered 410){sold(',', ' or')} `failing` (no success for "
            f"3 days){sold(' or `plan` (past what the plan has: it works again on a bigger plan, or when another is turned off)')}."
        ),
    )
    secret_hint: str


class WebhooksAnswer(Answer):
    webhooks: list[dict]
    available_events: list[str]
    max_webhooks: int


class WebhookSecretAnswer(Answer):
    webhook: dict
    #: The signing secret, shown once.
    secret: str


class WebhookDeliveryItem(BaseModel):
    id: str
    event_id: str
    event_type: str
    #: ``pending`` (``next_attempt_at`` says when) | ``succeeded`` | ``failed`` | ``abandoned``.
    status: str
    attempt: int
    last_status_code: Optional[int] = None
    #: Why the last attempt did not reach a status code: ``timeout``, ``connect``, ``private_address``…
    last_error: Optional[str] = None
    response_ms: Optional[int] = None
    next_attempt_at: Optional[str] = None
    created_at: Optional[str] = None
    delivered_at: Optional[str] = None


class WebhookDeliveryAnswer(Answer, WebhookDeliveryItem):
    pass


class WebhookDeliveriesAnswer(Answer):
    webhook_id: str
    deliveries: list[WebhookDeliveryItem]


class WebhookRemovedAnswer(Answer):
    id: str
    deleted: bool = True


@router.get("/webhooks", response_model=WebhooksAnswer, openapi_extra=op("list_webhooks"))
async def get_webhooks(caller: ApiCaller) -> Response:
    """Your webhooks, newest first, and the events one can subscribe to."""
    return await invoke("list_webhooks", caller)


@router.post(
    "/webhooks", response_model=WebhookSecretAnswer, status_code=201,
    openapi_extra=op("create_webhook", errors=(404, 409), idempotent=True),
)
async def post_webhook(request: Request, caller: ApiCaller, body: CreateWebhookBody) -> Response:
    """Create a webhook (10 at most). The answer carries the `whsec_` signing
    secret once. `reply.received` and `import.completed` need a key with Read
    your channel data; a private or local URL is `403 private_address`.
    `Idempotency-Key` replays the first answer for 24 hours, so a retry
    makes no second webhook."""

    async def answer() -> Response:
        return await invoke("create_webhook", caller, status_code=201, **body.model_dump(exclude_none=True))

    return await idempotent(request, caller, answer)


@router.get("/webhooks/{webhook_id}", response_model=WebhookAnswer, openapi_extra=op("get_webhook", errors=(404,)))
async def get_one_webhook(caller: ApiCaller, webhook_id: WebhookId) -> Response:
    """One webhook (never its secret)."""
    return await invoke("get_webhook", caller, webhook_id=webhook_id)


@router.patch(
    "/webhooks/{webhook_id}", response_model=WebhookAnswer, openapi_extra=op("update_webhook", errors=(404, 409)),
)
async def patch_webhook(caller: ApiCaller, webhook_id: WebhookId, body: UpdateWebhookBody) -> Response:
    """Change the URL, events, name or accounts, or turn it off (`is_enabled: false`) and on."""
    return await invoke("update_webhook", caller, webhook_id=webhook_id, **body.model_dump(exclude_none=True))


@router.delete("/webhooks/{webhook_id}", response_model=WebhookRemovedAnswer, openapi_extra=op("delete_webhook", errors=(404,)))
async def remove_webhook(caller: ApiCaller, webhook_id: WebhookId) -> Response:
    """Delete a webhook and its delivery log."""
    return await invoke("delete_webhook", caller, webhook_id=webhook_id)


@router.post(
    "/webhooks/{webhook_id}/test", response_model=WebhookDeliveryAnswer, openapi_extra=op("test_webhook", errors=(404, 409)),
)
async def post_webhook_test(caller: ApiCaller, webhook_id: WebhookId) -> Response:
    """Send a signed `webhook.test` now; answers the delivery with the
    endpoint's status code (a failed test is retried like any delivery)."""
    return await invoke("test_webhook", caller, webhook_id=webhook_id)


@router.post(
    "/webhooks/{webhook_id}/rotate-secret", response_model=WebhookSecretAnswer,
    openapi_extra=op("rotate_webhook_secret", errors=(404,)),
)
async def post_webhook_rotate(caller: ApiCaller, webhook_id: WebhookId) -> Response:
    """A new signing secret, used from the next delivery; the old one stops."""
    return await invoke("rotate_webhook_secret", caller, webhook_id=webhook_id)


@router.get(
    "/webhooks/{webhook_id}/deliveries", response_model=WebhookDeliveriesAnswer,
    openapi_extra=op("list_webhook_deliveries", errors=(404,)),
)
async def get_webhook_deliveries(
    caller: ApiCaller, webhook_id: WebhookId, limit: Annotated[int, Query(ge=1, le=100, description="How many deliveries, 1-100 (default 50).")] = 50,
) -> Response:
    """The newest deliveries: event, status, attempts, the endpoint's status
    code and when the next retry is due."""
    return await invoke("list_webhook_deliveries", caller, webhook_id=webhook_id, limit=limit)


# --------------------------------------------------------------------------- #
# The OpenAPI ``webhooks`` section
# --------------------------------------------------------------------------- #
events_router = APIRouter()

_SIGNATURE_NOTE = (
    "Signed with Standard Webhooks: headers `webhook-id` (the event id, the same on every retry), "
    "`webhook-timestamp` (Unix seconds) and `webhook-signature` (`v1,` + base64 HMAC-SHA256 of "
    "`{webhook-id}.{webhook-timestamp}.{raw body}`, keyed by the base64-decoded part of your "
    f"`{signing.SECRET_PREFIX}` secret). Refuse a timestamp more than {signing.TOLERANCE_S // 60} "
    "minutes off. Answer 2xx within 5 seconds; anything else is retried 1 m, 5 m, 30 m, 2 h, 6 h, "
    "12 h and 24 h after the event. 410 turns the webhook off."
)


def _event_model(name: str, data_model: type[BaseModel]) -> type[BaseModel]:
    title = "".join(part.capitalize() for part in name.replace(".", "_").split("_")) + "Event"
    return create_model(
        title, id=(str, ...), type=(Literal[name], ...),  # type: ignore[valid-type]
        timestamp=(str, ...), data=(data_model, ...),
    )


def _add_event(name: str, data_model: type[BaseModel]) -> None:
    model = _event_model(name, data_model)

    async def receive(body) -> None:
        return None

    # Set directly: under ``from __future__ import annotations`` a written
    # annotation is the string "model", which FastAPI cannot resolve here.
    receive.__annotations__ = {"body": model, "return": None}
    receive.__doc__ = _SIGNATURE_NOTE
    events_router.add_api_route(
        name, receive, methods=["POST"], summary=name, operation_id=f"webhook_{name.replace('.', '_')}",
        status_code=200,
        # Declared, so FastAPI adds no 422 schema: a receiver answers, it is not validated.
        responses={"default": {"description": "Any other status is retried; 410 turns the webhook off."}},
    )


for _name, _model in EVENT_DATA_MODELS.items():
    _add_event(_name, _model)
