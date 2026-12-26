"""Client-validation regressions at the real SDK boundary; never deliver posts."""
import json
import logging
from uuid import UUID

import pytest
from fastmcp import Client, FastMCP
from mcp.shared.exceptions import MCPError
from pydantic import BaseModel

from app.mcp.common import decode_cursor, parse_datetime, parse_period
from app.mcp.errors import McpFailure
from app.mcp.observe import McpTelemetryMiddleware
from app.mcp.server import TOOL_MANIFEST
from app.mcp.tools_bulk import _delivery_items, _draft_ids
from app.mcp.draft_inputs import EditPart, NewPart, _coerce_parts
from app.models.post import Post
from tests.unit.mcp.test_mcp_adversarial_qa import SECRET, call, wire  # noqa: F401
from tests.support.fakes.redis import fake_redis  # noqa: F401

pytestmark = pytest.mark.db
ID = str(UUID(int=1))
READS = ["list_posts", "list_replies", "list_drafts", "list_scheduled"]


async def test_every_tool_rejects_a_private_unknown_field(wire, caplog, capsys):
    sdk_logger = logging.getLogger("fastmcp")
    sdk_logger.addHandler(caplog.handler)
    try:
        async with Client(wire[0]) as client:
            for name in TOOL_MANIFEST:
                result = await client.call_tool(
                    name, {SECRET: {"url": "https://private.invalid/" + SECRET}}, raise_on_error=False)
                response = "\n".join(getattr(item, "text", "") for item in result.content)
                assert result.is_error and "invalid_argument" in response, (name, response)
                assert SECRET not in response, name
                assert len(response.encode()) < 4096, name
    finally:
        sdk_logger.removeHandler(caplog.handler)
    assert SECRET not in caplog.text + capsys.readouterr().err


@pytest.mark.parametrize("name", READS)
async def test_private_wrong_type_is_absent_from_wire_and_sdk_logs(wire, name, caplog, capsys):
    sdk_logger = logging.getLogger("fastmcp")
    sdk_logger.addHandler(caplog.handler)
    try:
        error, response = await call(wire, name, {"limit": SECRET})
    finally:
        sdk_logger.removeHandler(caplog.handler)
    assert error and "limit" in response and "int_parsing" in response
    assert SECRET not in response + caplog.text + capsys.readouterr().err


@pytest.mark.parametrize("name,args", [
    ("create_draft", {"parts": [{"text": "safe", SECRET: SECRET}]}),
    ("update_draft", {"post_id": ID, "parts": [{"text": "safe", SECRET: SECRET}]}),
    ("bulk_drafts", {"action": "archive", "items": [{"post_id": ID, SECRET: SECRET}]}),
    ("bulk_deliveries", {"action": "schedule", "items": [{"post_id": ID, "scheduled_at": "2026-09-20", SECRET: SECRET}]}),
    ("bulk_deliveries", {"action": "cancel", "items": [{"scheduled_post_id": ID, SECRET: SECRET}]}),
])
async def test_nested_unknown_keys_refuse_before_writes(db, wire, name, args, caplog, capsys):
    before = db.query(Post).filter(Post.user_id == wire[1].id).count()
    error, response = await call(wire, name, args)
    assert error and "extra_forbidden" in response and "unknown_field" in response
    assert SECRET not in response + caplog.text + capsys.readouterr().err
    assert db.query(Post).filter(Post.user_id == wire[1].id).count() == before


@pytest.mark.parametrize("model", [NewPart, EditPart])
def test_direct_parts_reject_unknown_fields(model):
    with pytest.raises(McpFailure) as caught:
        _coerce_parts([{"text": "safe", SECRET: SECRET}], model)
    assert SECRET not in str(caught.value)


def _drafts(_action, items):
    return _draft_ids(items)


@pytest.mark.parametrize("parse,action,items", [
    (_drafts, "archive", [{"post_id": ID, "share_with_followers": False}]),
    (_drafts, "delete", [{"post_id": ID, SECRET: SECRET}]),
    (_delivery_items, "schedule", [{"post_id": ID, "scheduled_at": "2026-09-20", "return_to_draft": False}]),
    (_delivery_items, "cancel", [{"scheduled_post_id": ID, "post_id": ID}]),
    (_delivery_items, "cancel", [{"scheduled_post_id": ID, SECRET: SECRET}]),
])
def test_direct_bulk_rejects_unsupported_fields(parse, action, items):
    with pytest.raises(McpFailure) as caught:
        parse(action, items)
    assert SECRET not in str(caught.value)


@pytest.mark.parametrize("name", READS)
async def test_empty_object_cursor_is_not_an_omitted_cursor(wire, name):
    arguments = {"cursor": "e30"}
    error, response = await call(wire, name, arguments)
    assert error and "bad_cursor" in response


@pytest.mark.parametrize("value", [0, -1, 365_251, 10**40])
def test_period_bounds(value):
    with pytest.raises(McpFailure):
        parse_period(value, None, None)


def test_supported_period_bounds_and_equal_instants():
    assert parse_period(1, None, None)[0] is not None
    assert parse_period(365_250, None, None)[0] is not None
    start, end = parse_period(None, "2026-09-02T01:00:00+02:00", "2026-09-01T23:00:00Z")
    assert start == end
    assert decode_cursor(None) == {}


@pytest.mark.parametrize("date", ["0001-01-01T00:00:00+01:00", "9999-12-31T23:59:59-01:00"])
def test_utc_conversion_overflow_is_an_argument_error(date):
    with pytest.raises(McpFailure):
        parse_datetime(date, "date_from")
    with pytest.raises(McpFailure):
        parse_period(None, date, None)


@pytest.mark.parametrize("name,args", [
    ("list_posts", {"since": "2026-09-01T23:00:00-02:00", "until": "2026-09-02T00:00:00Z"}),
    ("list_replies", {"days": 10**40}),
    ("search_posts", {"query": "safe", "days": 10**40}),
    ("search_replies", {"query": "safe", "since": "2026-09-02", "until": "2026-09-01"}),
    ("search_replies_by_parent", {"query": "safe", "days": 10**40}),
    ("list_drafts", {"date_from": "2026-09-01T23:00:00-02:00", "date_to": "2026-09-02T00:00:00Z"}),
])
async def test_all_period_surfaces_refuse_before_search_or_db(wire, name, args):
    error, response = await call(wire, name, args)
    assert error and "invalid_argument" in response and "internal_error" not in response


async def test_empty_draft_remains_a_supported_save(wire):
    error, response = await call(wire, "create_draft", {"parts": [{"text": ""}]})
    assert not error, response
    assert json.loads(response)["draft"]["validation"]["issues"]


async def test_middleware_does_not_reclassify_tool_body_validation_failures():
    """A ValidationError raised INSIDE a tool body is never OUR invalid_argument.

    fastmcp 4 changed where such a failure lands: ``FastMCP._call_tool``
    re-raises a bare ``pydantic.ValidationError`` as a protocol error (-32602,
    "Invalid request parameters") instead of masking it into an ``isError``
    result — it cannot tell a body failure from an argument failure (see the
    ``except PydanticValidationError: ... raise`` branch in
    ``fastmcp/server/server.py``, kept there "for backward compatibility").
    No real tool reaches that branch: ``registry.mcp_tool`` converts every body
    exception into a ``ToolError`` before the SDK sees it, which is why this
    probe has to register a raw ``@server.tool`` to exercise the path at all.
    Either way, what is pinned here is ours — the telemetry middleware must not
    stamp the failure ``invalid_argument``, the code that tells the model its
    ARGUMENTS were wrong and that retrying with different ones would help.
    """
    server = FastMCP("internal-error-probe", middleware=[McpTelemetryMiddleware()])

    class InternalResult(BaseModel):
        count: int

    @server.tool
    async def broken_internal_result() -> dict:
        InternalResult(count="broken")
        return {}

    async with Client(server) as client:
        try:
            result = await client.call_tool("broken_internal_result", {}, raise_on_error=False)
        except MCPError as raised:
            # fastmcp 4: the SDK's own -32602, with nothing of ours added.
            text = f"{raised}{json.dumps(getattr(raised, 'data', None), default=str)}"
        else:
            # fastmcp 3's masking, and any future version that restores it.
            assert result.is_error
            text = "".join(getattr(item, "text", "") for item in result.content)
    assert '"code": "invalid_argument"' not in text


async def test_wire_bulk_archive_applies_in_one_call(wire, db):
    """No preview, no token — the wire call itself archives."""
    from tests.factories import make_post

    ids = [str(make_post(db, wire[1], content=f"draft {n}").id) for n in range(2)]
    error, response = await call(wire, "bulk_drafts", {
        "action": "archive", "items": [{"post_id": pid} for pid in ids],
    })
    assert not error, response
    body = json.loads(response)
    assert body["applied"] == 2 and body["refused"] == 0
