"""A ``/api/v1`` call from our own n8n node is counted apart:
its ``User-Agent`` product token puts ``integration`` on the audit row's
``args_summary`` and on ``$mcp_tool_call``; anything else carries none."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.api import integration_client
from app.mcp import guard
from app.mcp.ratelimit import RateClass
from app.mcp.registry import ToolClass


@pytest.mark.parametrize(
    "agent, expected",
    [
        ("n8n-nodes-postory/1.0.3", "n8n_node"),
        ("n8n-nodes-postory/1.0.3 n8n/2.4.0", "n8n_node"),
        ("N8N-Nodes-Postory/0.1", "n8n_node"),
        ("n8n", None),
        ("curl/8.0", None),
        ("", None),
        (None, None),
    ],
)
def test_product_token(agent, expected):
    assert integration_client.integration_of(agent) == expected


def _record(monkeypatch, transport: str, integration):
    seen: dict = {}
    monkeypatch.setattr(guard.audit, "record", lambda **kw: seen.setdefault("audit", kw))
    monkeypatch.setattr(guard.call_log, "record", lambda **kw: None)
    monkeypatch.setattr(guard.telemetry, "tool_call", lambda **kw: seen.setdefault("event", kw))
    caller = SimpleNamespace(user_id=uuid4(), grant_id=None, client_id="apikey:x", credential="api_key")
    token = integration_client.current.set(integration)
    try:
        guard._record_call(
            spec_class=ToolClass.READ, rate=RateClass.READ, caller=caller, transport=transport,
            tool="list_accounts", status="ok", args_summary={"limit": 5},
        )
    finally:
        integration_client.current.reset(token)
    return seen


def test_a_rest_call_from_the_node_is_labelled(monkeypatch):
    seen = _record(monkeypatch, "rest", "n8n_node")
    assert seen["audit"]["args_summary"] == {"limit": 5, "integration": "n8n_node"}
    assert seen["event"]["extra"]["integration"] == "n8n_node"


@pytest.mark.parametrize("transport, integration", [("rest", None), ("mcp", "n8n_node")])
def test_no_label_otherwise(monkeypatch, transport, integration):
    seen = _record(monkeypatch, transport, integration)
    assert seen["audit"]["args_summary"] == {"limit": 5}
    assert "integration" not in seen["event"]["extra"]
