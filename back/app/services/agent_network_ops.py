"""The chat's few calls to a user's social network, run by ``back`` for the agent-worker.

The agent-worker holds no TOKEN_ENCRYPTION_KEY and no network's keys: it can read
neither a Pinterest account's boards nor a Discord server's channels, make a board, or edit a
sent post. It asks ``back`` over the tool broker's signed internal HTTP
(``tool_connectors/broker_signing``, ``TOOL_BROKER_SECRET``): :func:`ask` here, the endpoint in
``api/routes/agent_network_internal``. Only the operations of :data:`OPS` run, each as the user
named and under that operation's own checks (the account or post is theirs, their plan).

A role with the key (one process for everything, a test) runs the body itself: :func:`keyless`.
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

PATH = "/internal/agent-network"
#: An account's own choices by id (``schedule_settings.read_account_choices``), one made
#: (``account_data.run_op``), a sent post's edit (``agent_v2.post_link_adapters.edit_here``).
READ_CHOICES = "read_account_choices"
CREATE_CHOICE = "create_account_choice"
EDIT_POST = "edit_published_post"
OPS = frozenset({READ_CHOICES, CREATE_CHOICE, EDIT_POST})
#: The network's own answer included; the chat's callers stop waiting sooner.
TIMEOUT = httpx.Timeout(60.0, connect=5.0)


class Refused(Exception):
    """The operation's own refusal, as ``back`` said it."""

    def __init__(self, code: str, message: str = "", fields: dict | None = None) -> None:
        super().__init__(message or code)
        self.code, self.message, self.fields = code, message, dict(fields or {})


def keyless() -> bool:
    """This role cannot call a network itself."""
    return settings.is_agent_worker and not settings.token_encryption_key


def _transport() -> httpx.BaseTransport | None:
    """httpx's own (None). The one seam a test replaces."""
    return None


def ask(op: str, user_id: uuid.UUID | str, args: dict[str, Any]) -> Any:
    """Worker thread: ``op``'s answer from ``back``. Raises :class:`Refused`, or httpx's own error when no
    answer came — never asked twice, since a board may have been made or a post changed."""
    secret = settings.tool_broker_secret
    if not secret:
        raise RuntimeError("TOOL_BROKER_SECRET is not set: the chat cannot reach a network from this role")
    call_id = str(uuid.uuid4())
    body = json.dumps({"op": op, "user_id": str(user_id), "call_id": call_id, "args": args}, default=str).encode()
    with httpx.Client(transport=_transport(), timeout=TIMEOUT, trust_env=False, follow_redirects=False) as client:
        response = client.post(settings.tool_broker_url.rstrip("/") + PATH, content=body, headers={
            "Content-Type": "application/json", **broker_signing.headers(secret, call_id, body)})
    response.raise_for_status()
    answer = response.json()
    if "refused" in answer:
        raise Refused(**answer["refused"])
    return answer["result"]
