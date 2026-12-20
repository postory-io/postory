"""``POST /internal/agent-network``: one network call of the chat, for the agent-worker only.

The worker holds no network key (``services/agent_network_ops``). The request is signed and
checked as the tool broker's are (``tool_connectors_internal``): no session, no API key, out of
the OpenAPI schema, and ``/internal/`` is refused by nginx on every public host.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from fastapi import APIRouter, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.api.routes.tool_connectors_internal import signed_request
from app.services.agent_network_ops import EDIT_POST, OPS, PATH, READ_CHOICES

router = APIRouter(tags=["internal"], include_in_schema=False)


class NetworkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: str = Field(max_length=64)
    user_id: uuid.UUID
    call_id: uuid.UUID
    args: dict[str, Any] = Field(default_factory=dict)


@router.post(PATH)
async def agent_network(request: Request) -> JSONResponse:
    from app.agents.graph.pipeline.schedule_settings import read_account_choices
    from app.agents.graph.agent_v2.post_link_adapters import EditRefused, edit_here
    from app.agents.tools.account_data import AccountDataError, chat_caller, run_op

    asked = await signed_request(request, NetworkRequest)
    if isinstance(asked, JSONResponse):
        return asked
    if asked.op not in OPS:
        return JSONResponse(status_code=422, content={"code": "bad_request"})
    try:
        if asked.op == READ_CHOICES:
            result = await read_account_choices(asked.user_id, [str(c) for c in asked.args["connection_ids"]])
        elif asked.op == EDIT_POST:
            result = await asyncio.to_thread(edit_here, chat_caller({"_user_id": asked.user_id}), **asked.args)
        else:
            result = await run_op(asked.op, chat_caller({"_user_id": asked.user_id}), **asked.args)
    except (AccountDataError, EditRefused) as exc:
        return JSONResponse(content=jsonable_encoder(
            {"refused": {"code": exc.code, "message": exc.message, "fields": exc.fields}}))
    return JSONResponse(content=jsonable_encoder({"result": result}))
