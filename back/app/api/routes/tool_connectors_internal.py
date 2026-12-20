"""The tool connectors broker, for the agent-worker only.

``POST /internal/tool-connectors/call`` and ``/approve``: no user session and no
API key — the caller is our own agent-worker, which holds no TOKEN_ENCRYPTION_KEY
and so cannot call a user's connector itself. Each request is signed
with HMAC-SHA256 over ``timestamp.call_id.body`` under ``TOOL_BROKER_SECRET``
(``broker_signing``): a bad signature or a timestamp more than 60 s off is a 401,
a role without the secret answers 503 (the worker then offers no tools). The
body carries ids only; the broker checks each against the database and the
running turn itself (``services/tool_connectors/broker.py``).

Not public: outside the OpenAPI schema, mounted at ``/internal`` (not ``/api``),
and refused by nginx on every public host (``location ^~ /internal/``,
``nginx.conf``). The worker reaches it at ``TOOL_BROKER_URL`` inside the Docker
network.
"""

from __future__ import annotations

import json
import uuid
from typing import Any, TypeVar

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.config import settings
from app.services.tool_connectors import broker, broker_approval, broker_signing, mcp_client

router = APIRouter(prefix="/internal/tool-connectors", tags=["internal"], include_in_schema=False)

MAX_BODY_BYTES = 256 * 1024


class _Ids(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    session_id: str = Field(min_length=1, max_length=128)
    turn_id: str = Field(min_length=1, max_length=128)
    call_id: uuid.UUID


class BrokerCallRequest(_Ids):
    connection_id: uuid.UUID
    tool: str = Field(min_length=1, max_length=128)
    args: dict[str, Any] = Field(default_factory=dict)
    turn_tainted: bool = False


class BrokerApproveRequest(_Ids):
    pending_id: uuid.UUID
    decision: str = Field(pattern="^(approve|deny)$")


SignedModel = TypeVar("SignedModel", bound=BaseModel)


def _refuse(status: int, code: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"outcome": "refused", "code": code})


async def signed_request(request: Request, model: type[SignedModel]) -> SignedModel | JSONResponse:
    """The request's body as ``model`` (it carries ``call_id``) once its signature holds, else the refusal."""
    secret = settings.tool_broker_secret
    if not secret:
        return _refuse(503, "broker_unavailable")
    body = await request.body()
    if len(body) > MAX_BODY_BYTES:
        return _refuse(413, "too_large")
    headers = request.headers
    why = broker_signing.verify(
        secret, headers.get(broker_signing.TIMESTAMP_HEADER), headers.get(broker_signing.CALL_ID_HEADER),
        headers.get(broker_signing.SIGNATURE_HEADER), body,
    )
    if why is not None:
        return _refuse(401, why)
    try:
        # Decoded and cleaned before validation (the signature is over the raw body): a
        # lone surrogate or a NUL a model put in its args is cleaned and the call logged,
        # never a 422 (pydantic's JSON parser refuses a lone surrogate outright).
        parsed = model.model_validate(mcp_client.clean(json.loads(body)))
    except (ValueError, RecursionError):  # pydantic.ValidationError is a ValueError
        return _refuse(422, "bad_request")
    if str(parsed.call_id) != headers.get(broker_signing.CALL_ID_HEADER, "").strip().lower():
        return _refuse(401, "bad_signature")
    return parsed


@router.post("/call")
async def broker_call(request: Request) -> JSONResponse:
    """One model tool call through a user's connection."""
    parsed = await signed_request(request, BrokerCallRequest)
    if isinstance(parsed, JSONResponse):
        return parsed
    outcome = await broker.call_tool(
        user_id=parsed.user_id, connection_id=parsed.connection_id, tool_name=parsed.tool, args=parsed.args,
        session_id=parsed.session_id, turn_id=parsed.turn_id, call_id=parsed.call_id,
        turn_tainted=parsed.turn_tainted,
    )
    return JSONResponse(content=outcome)


@router.post("/approve")
async def broker_approve(request: Request) -> JSONResponse:
    """The user's Approve or Deny of a pending call, from the card-button turn."""
    parsed = await signed_request(request, BrokerApproveRequest)
    if isinstance(parsed, JSONResponse):
        return parsed
    outcome = await broker_approval.approve_pending(
        user_id=parsed.user_id, session_id=parsed.session_id, turn_id=parsed.turn_id,
        pending_id=parsed.pending_id, call_id=parsed.call_id, decision=parsed.decision,
    )
    return JSONResponse(content=outcome)
