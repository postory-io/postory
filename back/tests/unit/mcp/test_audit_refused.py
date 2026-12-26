"""An expected refusal is ``refused``, never ``error``.

"if there is no error, I don't want it to say anywhere that it is
an error". ``error`` is Postory's own failure only (``errors.OUR_FAULT_CODES``,
an HTTP 5xx, an unexpected exception); a request we declined that the caller
caused or can resolve is ``refused``, on MCP and REST alike, and the admin's
error counts read only the failures.
"""

from __future__ import annotations

import ast
import uuid
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from fastmcp.exceptions import ToolError

from app.edition import source_files
from app.mcp import auth as auth_mod
from app.mcp import errors
from app.mcp.errors import Denied, McpFailure, RateLimited, Unavailable
from app.mcp.guard import invoke
from app.mcp.registry import SCOPE_DRAFTS, TOOL_MANIFEST, ToolClass, mcp_tool
from app.models.mcp_oauth import McpAuditEvent, McpCallLog, McpOAuthGrant
from app.services.coded_http_error import CodedHTTPException
from app.services.plan_limits import LimitExceeded
from tests.factories import auth_headers, make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller, connect_client
from tests.unit.mcp.test_guard_invoke import _principal

TOOL_NAME = "t150_refusal_probe"


# --------------------------------------------------------------------------- #
# The classification
# --------------------------------------------------------------------------- #
def test_our_fault_codes_are_errors_and_the_rest_are_refusals():
    for code in errors.OUR_FAULT_CODES:
        assert McpFailure("x", code=code).status == "error", code
    for code in ("conflict", "not_found", "invalid_argument", "account_choice_required", "credit_limit",
                 "media_delete_in_app", "no_account", "preflight_failed", "capability_unsupported",
                 "bulk_approval_required", "parameter_retired"):
        assert McpFailure("x", code=code).status == "refused", code
    assert McpFailure("x").status == "error"  # no code: internal_error, a bug of ours
    assert McpFailure("x", code="rate_limited").status == "rate_limited"
    # The subclasses pin theirs, whatever the code.
    assert Denied("x", code="network_not_available").status == "denied"
    assert RateLimited("x").status == "rate_limited"
    assert Unavailable("x", code="storage_unavailable").status == "error"


@pytest.mark.parametrize(
    "exc, status",
    [
        (HTTPException(404, "gone"), "refused"),
        (HTTPException(409, "conflict"), "refused"),
        (HTTPException(422, "bad"), "refused"),
        (HTTPException(401, "who"), "denied"),
        (HTTPException(403, "no"), "denied"),
        (HTTPException(429, "slow"), "rate_limited"),
        (HTTPException(500, "boom"), "error"),
        (HTTPException(503, "down"), "error"),
        (CodedHTTPException(503, "down", code="token_check_unavailable"), "error"),
        (CodedHTTPException(502, "provider", code="tiktok_request_failed"), "error"),
        (CodedHTTPException(401, "reconnect", code="tiktok_request_failed"), "denied"),
        (CodedHTTPException(422, "declined", code="youtube_refused"), "refused"),
        (CodedHTTPException(409, "unknown", code="telegram_outcome_unknown"), "error"),
        (LimitExceeded("credit_limit", "credits", 0, 1, "free"), "refused"),
        (LimitExceeded("media_library_full", "library_bytes", 9, 9, "free"), "refused"),
        (ValueError("bad"), "refused"),
        (TimeoutError(), "timeout"),
        (RuntimeError("bug"), "error"),
    ],
)
def test_audit_status_of_each_exception_kind(exc, status):
    assert errors.audit_status(exc) == status


def _raised_codes() -> set[str]:
    """Every literal ``code=`` a raise site hands an ``McpFailure`` or a coded
    HTTP exception in ``app/``."""
    names = {"McpFailure", "Denied", "RateLimited", "Unavailable", "CodedHTTPException"}
    found: set[str] = set()
    for path in source_files():
        source = path.read_text()
        if not any(name in source for name in names):
            continue
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
            if name not in names:
                continue
            for kw in node.keywords:
                if kw.arg == "code" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                    found.add(kw.value.value)
    return found


def test_every_our_fault_code_is_still_raised():
    """No stale entry: each code in the set is one a raise site still uses (or
    the bare default / an import run's crash code, which no raise site names)."""
    raised = _raised_codes()
    named = raised | {"internal_error", "internal", "enqueue_failed", "dependency_failed"}
    assert errors.OUR_FAULT_CODES <= named, errors.OUR_FAULT_CODES - named
    # And every raised code classifies: refused unless ours.
    for code in raised:
        assert errors.status_for_code(code) in errors.AUDIT_STATUSES


# --------------------------------------------------------------------------- #
# run_guarded on both transports
# --------------------------------------------------------------------------- #
@pytest.fixture()
def probe():
    raises: list[BaseException] = []

    @mcp_tool(scope=SCOPE_DRAFTS, tool_class=ToolClass.WRITE, name=TOOL_NAME)
    async def _probe(post_id: str = "") -> dict:
        raise raises[0]

    try:
        yield _probe, raises
    finally:
        TOOL_MANIFEST.pop(TOOL_NAME, None)


def _rows(db):
    return {
        r.transport: (r.status, r.error_code)
        for r in db.query(McpAuditEvent).filter(McpAuditEvent.tool == TOOL_NAME).all()
    }


def _log(db):
    rows = db.query(McpCallLog).filter(McpCallLog.tool == TOOL_NAME).all()
    assert len(rows) == 2  # one per transport
    (word,) = {(row.status, row.error_code) for row in rows}
    return word


async def _both(db, monkeypatch, tool, raises, exc):
    user = make_user(db)
    raises[:] = [exc]
    as_caller(monkeypatch, db, user, scopes=[SCOPE_DRAFTS])
    with pytest.raises(ToolError):
        await tool(post_id=str(uuid.uuid4()))

    def _no_request():
        raise RuntimeError("no FastMCP request in this context")

    monkeypatch.setattr(auth_mod, "get_access_token", _no_request)
    with pytest.raises(type(exc)):
        await invoke(TOOL_NAME, _principal(db, user, scopes=[SCOPE_DRAFTS]))


@pytest.mark.db
@pytest.mark.parametrize(
    "exc, expected",
    [
        (McpFailure("That upload is already attached.", code="conflict"), ("refused", "conflict")),
        (HTTPException(404, "Post not found"), ("refused", "not_found")),
        (RuntimeError("a bug"), ("error", "internal_error")),
        (HTTPException(500, "boom"), ("error", "request_failed")),
    ],
)
async def test_run_guarded_records_the_status_on_both_transports(db, fake_redis, monkeypatch, probe, exc, expected):
    tool, raises = probe
    await _both(db, monkeypatch, tool, raises, exc)
    assert _rows(db) == {"mcp": expected, "rest": expected}
    assert _log(db) == expected  # the call log carries the same word


# --------------------------------------------------------------------------- #
# The readers: admin counts and the activity filter
# --------------------------------------------------------------------------- #
def _seed(db, user, statuses):
    for status in statuses:
        db.add(McpAuditEvent(user_id=user.id, tool="list_accounts", tool_class="READ", status=status,
                             created_at=datetime.now(timezone.utc)))
    db.flush()


@pytest.mark.db
def test_the_activity_filter_takes_refused(client, db, user):
    _seed(db, user, ["ok", "refused", "error"])
    body = client.get("/api/mcp/grants/activity", params={"status": "refused"}, headers=auth_headers(user)).json()
    assert [e["status"] for e in body["events"]] == ["refused"]


