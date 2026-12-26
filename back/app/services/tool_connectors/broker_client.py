"""The agent-worker's side of the broker: ask ``back`` to call or approve a connector tool.

Imports no model, no decrypt path and no token reader: the agent-worker role has
no TOKEN_ENCRYPTION_KEY, and ``tests/unit/tool_connectors/
test_broker_imports.py`` keeps this module's import graph clean of
``tokens``, ``credentials``, ``broker`` and ``oauth``.

The caller (the chat's toolset, AGENT stage B) makes ONE ``call_id`` (a UUID)
per model tool call and passes the turn's task id as ``turn_id``. Every answer
is the broker's outcome dict (``outcome``, ``code``, ``message``, ``result``,
``pending``, …); this module raises nothing and never logs a body:

* no ``TOOL_BROKER_SECRET`` in this role, or ``back`` answers 503 or cannot be
  reached before the request went out: ``outcome: unavailable`` (offer no tools);
* the request may have reached ``back`` but no answer came (a read timeout, a
  dropped connection): one retry with the same ``call_id`` — the broker answers
  the stored outcome and never runs the call twice — else ``outcome_unknown``.
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any

import httpx

from app.config import settings
from app.services.tool_connectors import broker_signing

logger = logging.getLogger(__name__)

CALL_PATH = "/internal/tool-connectors/call"
APPROVE_PATH = "/internal/tool-connectors/approve"
#: The broker's own bounds: a 180 s call, a 20 s token refresh, a 40 s lock wait at most.
TIMEOUT_S = 245.0
CONNECT_TIMEOUT_S = 5.0

UNAVAILABLE = "unavailable"
OUTCOME_UNKNOWN = "outcome_unknown"
_MESSAGES = {
    UNAVAILABLE: "Connectors are not available right now.",
    OUTCOME_UNKNOWN: "This call's outcome is unknown; it is not run again.",
    "broker_error": "Connectors are not available right now.",
}


def available() -> bool:
    """Whether this role can reach the broker at all (the toolset offers no tools otherwise)."""
    return bool(settings.tool_broker_secret)


def _answer(outcome: str, code: str | None = None, **extra: Any) -> dict:
    code = code or outcome
    return {"outcome": outcome, "code": code, "message": _MESSAGES.get(code), **extra}


def _transport() -> httpx.AsyncBaseTransport | None:
    """httpx's own (None). The one seam a test replaces (the app over ASGI)."""
    return None


async def _send(client: httpx.AsyncClient, url: str, secret: str, call_id: str, body: bytes) -> httpx.Response:
    headers = {"Content-Type": "application/json", **broker_signing.headers(secret, call_id, body)}
    return await client.post(url, content=body, headers=headers)


async def _post(path: str, payload: dict, call_id: str) -> dict:
    secret = settings.tool_broker_secret
    if not secret:
        return _answer(UNAVAILABLE)
    body = json.dumps(payload, separators=(",", ":"), default=str).encode("utf-8")
    url = settings.tool_broker_url.rstrip("/") + path
    timeout = httpx.Timeout(TIMEOUT_S, connect=CONNECT_TIMEOUT_S)
    async with httpx.AsyncClient(transport=_transport(), timeout=timeout, trust_env=False,
                                 follow_redirects=False) as client:
        response = None
        for attempt in range(2):
            try:
                response = await _send(client, url, secret, call_id, body)
                break
            except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
                logger.warning("Tool broker unreachable at %s", path)
                return _answer(UNAVAILABLE, call_id=call_id)
            except httpx.HTTPError as exc:
                # It may have arrived: the retry carries the same call_id, so the
                # broker answers what it stored and never runs the call again.
                logger.warning("Tool broker %s: no answer (%s), attempt %d", path, type(exc).__name__, attempt + 1)
        if response is None:
            return _answer(OUTCOME_UNKNOWN, call_id=call_id)
    if response.status_code == 503:
        return _answer(UNAVAILABLE, call_id=call_id)
    if response.status_code != 200:
        logger.error("Tool broker %s answered %s", path, response.status_code)
        return _answer("error", "broker_error", call_id=call_id)
    try:
        answer = response.json()
    except ValueError:
        answer = None
    if not isinstance(answer, dict) or not isinstance(answer.get("outcome"), str):
        logger.error("Tool broker %s answered an unreadable body", path)
        return _answer("error", "broker_error", call_id=call_id)
    return answer


async def broker_call(*, user_id: uuid.UUID | str, session_id: str, turn_id: str, connection_id: uuid.UUID | str,
                      tool: str, args: dict, call_id: uuid.UUID | str, turn_tainted: bool = False) -> dict:
    """One model tool call (``tool``: the model-facing ``<prefix>__<tool>``, ``naming``)."""
    call_id = str(call_id)
    return await _post(CALL_PATH, {
        "user_id": str(user_id), "session_id": session_id, "turn_id": turn_id,
        "connection_id": str(connection_id), "tool": tool, "args": args, "call_id": call_id,
        "turn_tainted": bool(turn_tainted),
    }, call_id)


async def broker_approve(*, user_id: uuid.UUID | str, session_id: str, turn_id: str, pending_id: uuid.UUID | str,
                         call_id: uuid.UUID | str, decision: str) -> dict:
    """The user's Approve (``approve``) or Deny (``deny``) of a pending call, from the
    card-button turn: ``turn_id`` is THAT turn, ``call_id`` a new one for it."""
    call_id = str(call_id)
    return await _post(APPROVE_PATH, {
        "user_id": str(user_id), "session_id": session_id, "turn_id": turn_id,
        "pending_id": str(pending_id), "call_id": call_id, "decision": decision,
    }, call_id)
