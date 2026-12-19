"""MCP tools: the user's webhooks — signed events Postory sends to a URL,
the same operations ``/api/v1/webhooks`` runs (the API
and the MCP server expose the same operations).

Each tool is the operation itself: the REST routes run these bodies through
the same guard (``api/routes/v1/webhooks.py``). The work is
``services/webhooks/endpoints.py``.

Scope: every tool sits on the base ``postory:read``, writes included (a
deliberate exception to the class/scope binding, held in
``tests/unit/mcp/test_tool_manifest.py``): a webhook only carries events the
connection may read — ``post.*`` needs ``postory:read``, ``reply.received`` and
``import.completed`` need ``postory:data`` (``scope_required`` otherwise) —
and a webhook a connection creates follows its grant: revoking the AI app or
the key turns it off. Writes are class WRITE (rate WRITE), so the kill switch
and the user's WRITE bucket hold. ``delete_webhook`` is destructive (it drops
the delivery log too); ``test_webhook`` is open-world (it calls the URL).

The signing secret is answered once, by ``create_webhook`` and
``rotate_webhook_secret``; the MCP call log never keeps it
(``call_log.response_payload``).
"""

from __future__ import annotations

from functools import partial
from typing import Annotated, Any, Literal, Optional

import anyio.to_thread
from pydantic import Field

from app.mcp import errors
from app.mcp.auth import resolve_caller
from app.mcp.ratelimit import RateClass
from app.mcp.registry import SCOPE_READ, ToolClass, mcp_tool
from app.mcp.scope_refusal import scope_denial

WebhookId = Annotated[str, Field(max_length=36)]
Url = Annotated[str, Field(min_length=1, max_length=2000)]
Name = Annotated[Optional[str], Field(max_length=80)]
EventName = Literal["post.published", "post.failed", "post.scheduled", "reply.received", "import.completed"]
Events = Annotated[list[EventName], Field(min_length=1, max_length=10)]
ConnectionIds = Annotated[Optional[list[Annotated[str, Field(max_length=36)]]], Field(max_length=50)]

#: How many deliveries one read may ask for.
DELIVERIES_MAX, DELIVERIES_DEFAULT = 100, 50


def _plan_cap(db, user_id) -> Optional[int]:
    """How many webhooks the account's plan has; None without a limit."""
    from app.models.user import User
    from app.services.plan_limits import plan_features

    return plan_features.cap(db.get(User, user_id), "webhooks")


def _run(fn, *args, **kwargs) -> Any:
    """``fn(db, …)`` in a session of its own; a refusal as an MCP failure."""
    from app.database import SessionLocal
    from app.services.webhooks.endpoints import WebhookError

    db = SessionLocal()
    try:
        return fn(db, *args, **kwargs)
    except WebhookError as exc:
        db.rollback()
        cls = errors.Denied if exc.code in ("scope_required", "private_address") else errors.McpFailure
        raise cls(exc.message, code=exc.code, **exc.fields) from None
    finally:
        db.close()


async def _call(fn, *args, **kwargs) -> Any:
    try:
        return await anyio.to_thread.run_sync(partial(_run, fn, *args, **kwargs))
    except errors.Denied as exc:
        if exc.code != "scope_required":
            raise
        raise _permission_refusal(exc) from None


def _permission_refusal(exc: errors.Denied) -> errors.Denied:
    """An event's missing permission in the words every other ``scope_required``
    uses (``scope_refusal``: the row's name, ``settings_url``, a key's whole
    replacement set), after the sentence that says which event needs it."""
    caller = resolve_caller()
    denial = scope_denial(exc.fields["required_scope"], api_key=caller.key_kind is not None, held=caller.scopes)
    denial.message = f"{exc.message} {denial.message}"
    denial.args = (denial.message,)
    denial.fields["event"] = exc.fields["event"]
    return denial


def _service():
    from app.services.webhooks import endpoints

    return endpoints


@mcp_tool(scope=SCOPE_READ, tool_class=ToolClass.READ, title="List webhooks")
async def list_webhooks() -> dict:
    """The user's webhooks (URLs Postory sends signed events to), newest first, with the events one can subscribe to[$ and how many the plan holds$]. Never a secret. Free."""
    from app.services.webhooks.events import EVENT_TYPES

    caller = resolve_caller()
    rows = await _call(_service().list_endpoints, caller.user_id)
    return {"webhooks": rows, "available_events": list(EVENT_TYPES), "max_webhooks": await _call(_plan_cap, caller.user_id)}


@mcp_tool(scope=SCOPE_READ, tool_class=ToolClass.WRITE, rate_class=RateClass.WRITE, open_world=True, title="Create a webhook")
async def create_webhook(
    url: Url, events: Events, name: Name = None, connection_ids: ConnectionIds = None,
) -> dict:
    """Create a webhook: Postory POSTs each chosen event, signed (Standard Webhooks), to `url` (https, a public address; a private one is refused `private_address`). Events: post.published, post.failed, post.scheduled; reply.received and import.completed need the account-data permission. `connection_ids`: only these accounts' events (omitted: every account). At most 10 webhooks.

    Returns `webhook` and `secret` (`whsec_…`) — shown only now; the receiver verifies signatures with it. Revoking this connection turns the webhook off."""
    caller = resolve_caller()
    row, secret = await _call(
        _service().create_endpoint, caller.user_id, url=url, events_=events, name=name,
        connection_ids=connection_ids, created_via=caller.created_via, grant_id=caller.grant_id,
        scopes=frozenset(caller.scopes),
    )
    return {"webhook": row, "secret": secret}


@mcp_tool(scope=SCOPE_READ, tool_class=ToolClass.READ, title="Get a webhook")
async def get_webhook(webhook_id: WebhookId) -> dict:
    """One webhook: URL, events, accounts, on or off (`disabled_reason`[$; `plan`: past what the plan has, it works again on a bigger one or when another is turned off$]), last success and failure. Never its secret. Free."""
    caller = resolve_caller()
    svc = _service()
    return await _call(lambda db: svc.row(db, svc.load(db, caller.user_id, webhook_id)))


@mcp_tool(scope=SCOPE_READ, tool_class=ToolClass.WRITE, rate_class=RateClass.WRITE, destructive=True, open_world=True, title="Change a webhook")
async def update_webhook(
    webhook_id: WebhookId, url: Optional[Url] = None, events: Optional[Events] = None, name: Name = None,
    connection_ids: ConnectionIds = None, is_enabled: Optional[bool] = None,
) -> dict:
    """Change a webhook: only what is passed changes. `connection_ids: []` = every account again; `is_enabled` false turns it off, true back on. Returns the webhook."""
    caller = resolve_caller()
    return await _call(
        _service().update_endpoint, caller.user_id, webhook_id, url=url, events_=events, name=name,
        connection_ids=connection_ids, set_connections=connection_ids is not None, is_enabled=is_enabled,
        scopes=frozenset(caller.scopes), grant_id=caller.grant_id,
    )


@mcp_tool(
    scope=SCOPE_READ, tool_class=ToolClass.WRITE, rate_class=RateClass.WRITE, destructive=True,
    title="Delete a webhook",
)
async def delete_webhook(webhook_id: WebhookId) -> dict:
    """Delete a webhook and its delivery log, permanently. To stop it for now, `update_webhook` with is_enabled false."""
    caller = resolve_caller()
    return await _call(_service().delete_endpoint, caller.user_id, webhook_id, scopes=frozenset(caller.scopes))


@mcp_tool(
    scope=SCOPE_READ, tool_class=ToolClass.WRITE, rate_class=RateClass.WRITE, open_world=True,
    title="Send a webhook test event",
)
async def test_webhook(webhook_id: WebhookId) -> dict:
    """Send a signed `webhook.test` event to the webhook's URL now. Returns the delivery: `status`, the endpoint's `last_status_code`, `last_error`, `response_ms`; a failed test is retried like any delivery."""
    caller = resolve_caller()
    return await _call(_service().send_test, caller.user_id, webhook_id)


@mcp_tool(
    scope=SCOPE_READ, tool_class=ToolClass.WRITE, rate_class=RateClass.WRITE, destructive=True, title="Rotate a webhook's secret",
)
async def rotate_webhook_secret(webhook_id: WebhookId) -> dict:
    """A new signing secret for the webhook, used from the next delivery; the old one stops. Returns `webhook` and `secret` (`whsec_…`), shown only now."""
    caller = resolve_caller()
    row, secret = await _call(
        _service().rotate_secret, caller.user_id, webhook_id, scopes=frozenset(caller.scopes),
    )
    return {"webhook": row, "secret": secret}


@mcp_tool(scope=SCOPE_READ, tool_class=ToolClass.READ, title="List a webhook's deliveries")
async def list_webhook_deliveries(webhook_id: WebhookId, limit: int = DELIVERIES_DEFAULT) -> dict:
    """A webhook's newest deliveries (`limit` 1-100, default 50): event type, `status` (pending, succeeded, failed, abandoned), attempts, the endpoint's status code, `last_error` and `next_attempt_at` for a retry. Free."""
    caller = resolve_caller()
    bounded = DELIVERIES_DEFAULT if isinstance(limit, bool) or not isinstance(limit, int) else limit
    return await _call(
        _service().list_deliveries, caller.user_id, webhook_id, limit=max(1, min(DELIVERIES_MAX, bounded)),
    )
