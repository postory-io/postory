"""``mcp_call_logs``: the content of every MCP tool call, kept 30 days.

Driven through the real ``@mcp_tool`` wrapper (only the caller's token is
faked, as in ``test_registry.py``) and the real pre-wrapper observer:

1. a successful call stores the arguments as sent and the stamped text the
   client got; a refusal stores the error body;
2. text over the cap is cut and the row says so;
3. a failing call-log write never fails the call (and never costs the audit
   row);
4. a call FastMCP refuses before the wrapper is logged as ``rejected``;
5. the retention sweep removes rows past 30 days and keeps the rest.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastmcp.exceptions import ToolError, ValidationError
from sqlalchemy import text

from app.mcp import call_log
from app.mcp.observe import McpTelemetryMiddleware
from app.mcp.registry import SCOPE_DRAFTS, SCOPE_READ, TOOL_MANIFEST, ToolClass, mcp_tool
from app.models.mcp_oauth import McpAuditEvent, McpCallLog
from app.tasks.retention import purge_mcp_call_logs
from tests.factories import make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db

TOOL_NAME = "call_log_probe_tool"


@pytest.fixture()
def probe():
    """A registered tool that echoes ``note`` back."""

    @mcp_tool(scope=SCOPE_DRAFTS, tool_class=ToolClass.WRITE, name=TOOL_NAME)
    async def _probe(post_id: str = "", note: str = "") -> dict:
        return {"ok": True, "echo": note}

    try:
        yield _probe
    finally:
        TOOL_MANIFEST.pop(TOOL_NAME, None)


def _rows(db) -> list[McpCallLog]:
    return db.query(McpCallLog).filter(McpCallLog.tool == TOOL_NAME).all()


async def test_success_stores_args_and_the_stamped_answer(db, fake_redis, monkeypatch, probe):
    user = make_user(db)
    grant_id = as_caller(monkeypatch, db, user)
    post_id = str(uuid.uuid4())

    result = await probe(post_id=post_id, note="my real draft text")

    (row,) = _rows(db)
    assert (row.status, row.error_code, row.truncated) == ("ok", None, False)
    assert (row.user_id, row.grant_id) == (user.id, grant_id)
    assert row.client_name == "Probe client"  # snapshot from the DCR client row
    # The content the audit row never holds: the arguments as sent…
    assert row.args == {"post_id": post_id, "note": "my real draft text"}
    # …and exactly what the client received, `acting_as` included.
    assert json.loads(row.response_text) == result
    assert result["acting_as"]["postory"] == user.email
    assert row.latency_ms is not None


SIGNED = "https://me:pw@cdn.example.com/a/b.png?X-Sig=secret,1&e=2#frag"
BARE = "https://cdn.example.com/a/b.png"


@pytest.mark.parametrize("args,kept", [
    ({"url": SIGNED}, {"url": BARE}),  # attach_media_from_url, feeds, webhooks
    ({"url": f" {SIGNED} "}, {"url": BARE}),
    ({"media": [SIGNED, "0d7f3c1e-0000-4000-8000-000000000001"]},
     {"media": [BARE, "0d7f3c1e-0000-4000-8000-000000000001"]}),
    ({"media": json.dumps([SIGNED])}, {"media": json.dumps([BARE])}),  # a form client
    ({"items": [{"url": SIGNED}]}, {"items": [{"url": BARE}]}),
    ({"media": [{"download_url": SIGNED}]}, {"media": [{"download_url": "[redacted:cdn.example.com]"}]}),
    ({"url": "https://[bad?sig=secret"}, {"url": ""}),
    ({"url": "cdn.example.com/a?sig=secret"}, {"url": "cdn.example.com/a"}),
    ({"url": None, "media": None}, {"url": None, "media": None}),
    ({"request": "see https://x.example/?q=tea", "url": BARE}, {"request": "see https://x.example/?q=tea", "url": BARE}),
])
def test_a_link_the_call_fetches_is_kept_without_what_may_sign_it(args, kept):
    assert call_log.args_payload(args) == (kept, False)


async def test_the_answer_and_a_refusal_keep_no_signed_link_of_the_arguments(db, fake_redis, monkeypatch):
    user = make_user(db)
    as_caller(monkeypatch, db, user)
    for response in ({"feed": {"url": SIGNED}, "buy_url": "https://postory.test/x?buy=1"}, ToolError(f"{SIGNED} failed")):
        call_log.record(user_id=user.id, tool=TOOL_NAME, status="ok", args={"url": SIGNED}, response=response)
    db.expire_all()
    rows = _rows(db)
    assert len(rows) == 2 and all(r.args == {"url": BARE} for r in rows)
    assert all(BARE in r.response_text and "secret" not in r.response_text for r in rows)
    assert any("https://postory.test/x?buy=1" in r.response_text for r in rows)


async def test_refusal_stores_the_error_body(db, fake_redis, monkeypatch, probe):
    user = make_user(db)
    as_caller(monkeypatch, db, user, scopes=[SCOPE_READ])

    with pytest.raises(ToolError) as raised:
        await probe(post_id=str(uuid.uuid4()), note="never ran")

    (row,) = _rows(db)
    assert (row.status, row.error_code) == ("denied", "scope_required")
    assert row.response_text == str(raised.value)
    assert row.args["note"] == "never ran"


async def test_oversize_args_and_answer_are_cut_and_flagged(db, fake_redis, monkeypatch, probe):
    user = make_user(db)
    as_caller(monkeypatch, db, user)
    big = "x" * (call_log.MAX_TEXT_CHARS + 500)

    await probe(note=big)

    (row,) = _rows(db)
    assert row.truncated is True
    # Over the cap the arguments are a truncated JSON string, not an object.
    assert isinstance(row.args, str) and len(row.args) == call_log.MAX_TEXT_CHARS
    assert row.args.startswith('{"note":"xxx')
    assert len(row.response_text) == call_log.MAX_TEXT_CHARS


async def test_a_failing_log_write_never_fails_the_call(
    db, fake_redis, monkeypatch, probe, caplog
):
    user = make_user(db)
    as_caller(monkeypatch, db, user)

    def _broken_lookup(session, _grant_id):
        # Fails the way Postgres does: the statement errors inside the
        # transaction the writer then has to roll back.
        session.execute(text("SELECT * FROM no_such_table_for_call_log"))

    monkeypatch.setattr(
        "app.services.mcp_client_names.client_name_for_grant", _broken_lookup
    )
    with caplog.at_level(logging.ERROR, logger="app.mcp.call_log"):
        result = await probe(note="still answered")

    assert result["ok"] is True and result["echo"] == "still answered"
    assert _rows(db) == []
    assert any(
        getattr(rec, "failure_kind", None) == "mcp_call_log_write" for rec in caplog.records
    )
    # The security record is a separate write and is not taken down with it.
    assert db.query(McpAuditEvent).filter(McpAuditEvent.tool == TOOL_NAME).count() == 1


async def test_a_call_refused_before_the_wrapper_is_logged_as_rejected(db, monkeypatch):
    user = make_user(db)
    token = SimpleNamespace(
        client_id="client-reject",
        claims={"user_id": str(user.id), "client_id": "client-reject", "grant_id": None},
    )
    monkeypatch.setattr("fastmcp.server.dependencies.get_access_token", lambda: token)
    arguments = {"post_id": 7, "note": "sent with a wrong type"}
    context = SimpleNamespace(message=SimpleNamespace(name="get_draft", arguments=arguments))
    exc = ValidationError('{"code":"invalid_argument"}')

    await McpTelemetryMiddleware._untracked_failure(
        context, exc, time.perf_counter(), logged=False
    )

    (row,) = db.query(McpCallLog).filter(McpCallLog.client_id == "client-reject").all()
    assert (row.tool, row.status, row.error_code) == ("get_draft", "rejected", "invalid_arguments")
    assert row.args == arguments
    assert row.response_text == '{"code":"invalid_argument"}'


def test_purge_removes_rows_past_30_days_and_keeps_newer(db):
    user = make_user(db)
    now = datetime.now(timezone.utc)
    old = McpCallLog(
        user_id=user.id, tool="t", status="ok",
        created_at=now - timedelta(days=call_log.CALL_LOG_RETENTION_DAYS + 1),
    )
    fresh = McpCallLog(
        user_id=user.id, tool="t", status="ok",
        created_at=now - timedelta(days=call_log.CALL_LOG_RETENTION_DAYS - 1),
    )
    db.add_all([old, fresh])
    db.flush()
    old_id, fresh_id = old.id, fresh.id

    deleted = purge_mcp_call_logs(
        db, now - timedelta(days=call_log.CALL_LOG_RETENTION_DAYS)
    )

    assert deleted == 1
    db.expire_all()
    remaining = {r.id for r in db.query(McpCallLog).filter(McpCallLog.user_id == user.id)}
    assert remaining == {fresh_id}
    assert old_id not in remaining
