"""Public delivery diagnostics, bounded search children, and usable recovery."""

import json
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import event

from app.mcp.errors import McpFailure
from app.mcp.tools_content import _decode_cursor_for, _next_cursor
from app.models.x_import import XImportedReply
from app.services import publish_failure_codes as failure_codes
from app.services.publish.error_summary import (
    GENERIC_ERROR,
    RECONNECT_ERROR,
    public_delivery_error,
)
from tests.factories import make_post, make_publish_task, make_scheduled_post, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.unit.mcp._publish_support import solo  # noqa: F401


@pytest.mark.parametrize("raw", [
    "Upload failed https://user:PRIVATE_PASSWORD@example.invalid/p?access_token=PRIVATE_TOKEN",
    'Authorization: Bearer PRIVATE_TOKEN; password="PRIVATE_PASSWORD"',
    '{"refresh_token":"PRIVATE_TOKEN","client_secret":"PRIVATE_PASSWORD"}',
    "Unexpected exception: PRIVATE_PASSWORD PRIVATE_TOKEN" + "x" * 20000,
    "PRIVATE_TOKEN\nSet-Cookie: secret=PRIVATE_PASSWORD; Secure",
])
def test_no_arbitrary_upstream_values_are_returned(raw):
    for code in (None, *sorted(failure_codes.FAILURE_CODES)):
        result = public_delivery_error(code, raw, "failed")
        assert result and len(result) <= 1000, code
        assert all(value not in result
                   for value in ("PRIVATE_TOKEN", "PRIVATE_PASSWORD", "https://", "example.invalid")), code


@pytest.mark.parametrize(("code", "cause"), [
    (failure_codes.AUTH, "reconnected"),
    (failure_codes.X_REAUTH_REQUIRED, "reconnected"),
    (failure_codes.AI_APP_NOT_AUTHORIZED, "approve"),
    (failure_codes.RATE_LIMITED, "rate limit"),
    (failure_codes.RETRIES_EXHAUSTED, "several attempts"),
    (failure_codes.CLIENT_ERROR, "rejected"),
    (failure_codes.DISPATCH_FAILED, "queued"),
])
def test_safe_errors_retain_actionable_cause(code, cause):
    assert cause in public_delivery_error(code, "x", "failed")


def test_every_failure_code_has_its_own_fixed_text():
    for code in failure_codes.FAILURE_CODES:
        assert public_delivery_error(code, None, "failed") != GENERIC_ERROR, code


def test_the_words_of_last_error_decide_nothing():
    """The cause is the code; the text is only present or absent."""
    assert public_delivery_error(None, "HTTP 401 token expired — reconnect", "failed") == GENERIC_ERROR
    assert public_delivery_error(None, "rate limit 429", "failed") == GENERIC_ERROR
    assert public_delivery_error(failure_codes.RATE_LIMITED, None, "failed") != GENERIC_ERROR
    assert public_delivery_error(None, "anything", "cancelled") == "The delivery was cancelled."
    assert public_delivery_error(None, None, "failed") is None
    assert public_delivery_error(None, "", "cancelled") is None


@pytest.mark.db
@pytest.mark.parametrize("surface", ["list", "schedule_status", "publish_status"])
async def test_all_delivery_response_paths_summarize_errors(db, fake_redis, solo, surface):
    from app.mcp.tools_publish import get_publish_status, list_scheduled

    user, connection, _ = solo
    raw = "HTTP 429 PRIVATE_TOKEN https://example.invalid/?password=PRIVATE_PASSWORD" + "x" * 20000
    code = failure_codes.RATE_LIMITED
    if surface == "publish_status":
        row = make_publish_task(db, user, connection=connection, status="failed", last_error=raw)
    else:
        row = make_scheduled_post(db, user, make_post(db, user), connection, status="failed", last_error=raw)
    row.failure_code = code
    db.commit()
    result = (await list_scheduled(status="failed") if surface == "list"
              else await get_publish_status(task_id=str(row.id)))
    result_error = result["items"][0]["last_error"] if surface == "list" else result["last_error"]
    assert result_error == public_delivery_error(code, raw, "failed")
    assert "PRIVATE_" not in json.dumps(result)
    if surface != "list":
        assert result["failure_code"] == code
        assert "reconnect_url" not in result
    db.refresh(row)
    assert row.last_error == raw, "Public sanitization must not destroy internal diagnostics"


@pytest.mark.db
@pytest.mark.parametrize("code", [failure_codes.AUTH, failure_codes.RETRIES_EXHAUSTED])
async def test_delivery_status_hands_the_reconnect_link_by_code(db, fake_redis, solo, code):
    """A media 403 fails the row as ``auth`` and leaves the connection valid, so
    only the code says reconnect; any other code on a valid connection does not."""
    from app.mcp.tools_publish import get_publish_status

    user, connection, _ = solo
    row = make_publish_task(db, user, connection=connection, status="failed",
                            last_error="The account needs to be reconnected in Postory before retrying.")
    row.failure_code = code
    db.commit()
    result = await get_publish_status(task_id=str(row.id))
    if code == failure_codes.AUTH:
        assert result["last_error"] == RECONNECT_ERROR
        assert result["needs_reconnect"] is True and result["reconnect_url"]
    else:
        assert result["last_error"] != RECONNECT_ERROR
        assert "reconnect_url" not in result and result["needs_reconnect"] is False


TOO_LONG = failure_codes.MEDIA_REASON_TEXT[failure_codes.THREADS_VIDEO_TOO_LONG]


def test_a_client_error_says_why_threads_refused_the_media():
    """The row's ``media_reason`` (a fixed code) words a client
    error; an unknown reason, no reason, or another code keeps its own line."""
    raw = "PRIVATE_TOKEN video longer than 300 seconds"
    generic = public_delivery_error(failure_codes.CLIENT_ERROR, raw, "failed")
    assert public_delivery_error(
        failure_codes.CLIENT_ERROR, raw, "failed", failure_codes.THREADS_VIDEO_TOO_LONG,
    ) == TOO_LONG
    assert "5 minutes" in TOO_LONG and generic != TOO_LONG
    for reason in failure_codes.MEDIA_REASONS:
        assert public_delivery_error(failure_codes.CLIENT_ERROR, None, "failed", reason) == (
            failure_codes.MEDIA_REASON_TEXT[reason]
        )
    assert public_delivery_error(failure_codes.CLIENT_ERROR, raw, "failed", "threads_new_thing") == generic
    assert public_delivery_error(failure_codes.CLIENT_ERROR, raw, "failed", None) == generic
    assert public_delivery_error(
        failure_codes.RETRIES_EXHAUSTED, raw, "failed", failure_codes.THREADS_VIDEO_TOO_LONG,
    ) == public_delivery_error(failure_codes.RETRIES_EXHAUSTED, raw, "failed")
    assert public_delivery_error(
        failure_codes.AUTH, raw, "failed", failure_codes.THREADS_VIDEO_TOO_LONG,
    ) == RECONNECT_ERROR


@pytest.mark.db
@pytest.mark.parametrize("surface", ["list", "schedule_status", "publish_status"])
@pytest.mark.parametrize("reason", [failure_codes.THREADS_VIDEO_TOO_LONG, None])
async def test_delivery_reads_give_the_media_reason_line(db, fake_redis, solo, surface, reason):
    from app.mcp.tools_publish import get_publish_status, list_scheduled

    user, connection, _ = solo
    raw = "Threads said PRIVATE_TOKEN https://example.invalid/ INVALID_DURATION"
    if surface == "publish_status":
        row = make_publish_task(db, user, connection=connection, status="failed", last_error=raw)
    else:
        row = make_scheduled_post(db, user, make_post(db, user), connection, status="failed", last_error=raw)
    row.failure_code = failure_codes.CLIENT_ERROR
    row.media_reason = reason
    db.commit()
    result = (await list_scheduled(status="failed") if surface == "list"
              else await get_publish_status(task_id=str(row.id)))
    result_error = result["items"][0]["last_error"] if surface == "list" else result["last_error"]
    if reason:
        assert result_error == TOO_LONG
    else:
        assert result_error == public_delivery_error(failure_codes.CLIENT_ERROR, raw, "failed")
    if surface != "list":
        assert result["failure_code"] == failure_codes.CLIENT_ERROR
        assert result["media_reason"] == reason
    dumped = json.dumps(result)
    assert "PRIVATE_" not in dumped and "INVALID_DURATION" not in dumped and "example.invalid" not in dumped


@pytest.mark.parametrize("sort", ["recent", "likes"])
def test_reply_cursor_cannot_be_reused_for_another_parent(sort):
    cursor = _next_cursor([{"id": "r1", "timestamp": None}], sort, 0, "p1")
    _decode_cursor_for(sort, cursor, "p1")
    for parent in (None, "p2"):
        with pytest.raises(McpFailure, match="cursor"):
            _decode_cursor_for(sort, cursor, parent)


@pytest.mark.db
@pytest.mark.parametrize("period", [False, True])
async def test_parent_search_pages_every_child_without_fanout_or_scope_leak(db, solo, monkeypatch, period):
    from app.mcp import tools_search
    from app.mcp.tools_content import list_replies
    from app.services.x_import_mcp import PARENT_REPLY_CAP

    user, connection, _ = solo
    foreign = make_x_connection(db, make_user(db), platform_user_id="foreign")
    other_account = make_x_connection(db, user, platform_user_id="other")
    at = datetime(2026, 8, 1, tzinfo=timezone.utc)
    expected = set()
    for conn, parent, count in (
        (connection, "p1", 37), (connection, "p2", 2),
        (foreign, "p1", 12), (other_account, "p1", 12),
    ):
        for index in range(count):
            post_id = f"{conn.id}-{parent}-{index:03}"
            # Include null timestamps and equal timestamps to exercise both
            # keyset regions and the snowflake tie-break.
            db.add(XImportedReply(
                user_id=conn.user_id, social_connection_id=conn.id,
                platform_post_id=post_id, parent_post_id=parent,
                parent_text="shared parent", text=post_id,
                posted_at=at if index % 3 else None,
            ))
            if conn is connection and parent == "p1" and (not period or index % 3):
                expected.add(post_id)
    db.flush()

    statements = []
    sql_connection = db.connection()

    def capture(_conn, _cursor, statement, _params, _context, _many):
        # Mixin columns (including id) follow the reply-specific ones, and the
        # vector columns are deferred on every archive read (F13),
        # so id is not necessarily the first column of the SELECT — match on it
        # anywhere in the projection. Inspect only the outer projection: COUNT's
        # nested SELECT also mentions id but does not hydrate replies and should
        # not be required to carry LIMIT.
        # An aggregate hydrates nothing either (a `count(id)`).
        projection = statement.partition("FROM")[0]
        if (
            "FROM x_imported_replies" in statement
            and "x_imported_replies.id" in projection
            and "count(" not in projection.lower()
        ):
            statements.append(statement)

    event.listen(sql_connection, "before_cursor_execute", capture)
    try:
        response = await tools_search.search_replies_by_parent(
            query="shared", limit=2, connection_id=str(connection.id),
            since=at.isoformat() if period else None,
            until=at.isoformat() if period else None,
        )
    finally:
        event.remove(sql_connection, "before_cursor_execute", capture)
    assert len(statements) == 2, statements  # one bounded hydration per parent
    assert all("LIMIT" in sql for sql in statements), statements
    parents = {item["parent"]["id"]: item for item in response["items"]}
    first = parents["p1"]
    assert first["replies_total"] == len(expected) and first["replies_truncated"]
    assert len(first["replies"]) == PARENT_REPLY_CAP
    assert parents["p2"]["replies_total"] == (1 if period else 2)
    assert not parents["p2"]["replies_truncated"]
    assert "replies_followup" not in parents["p2"]
    seen = [item["id"] for item in first["replies"]]
    followup = first["replies_followup"]
    assert followup["tool"] == "list_replies"
    arguments = dict(followup["arguments"])
    for _ in range(10):
        page = await list_replies(**arguments)
        assert all(item["parent"]["id"] == "p1" for item in page["items"])
        seen.extend(item["id"] for item in page["items"])
        if not page["has_more"]:
            break
        arguments["cursor"] = page["next_cursor"]
    else:
        pytest.fail("Parent reply pagination did not terminate")
    assert len(seen) == len(set(seen)) == len(expected)
    assert set(seen) == expected


@pytest.mark.db
async def test_removing_media_from_a_second_draft_is_no_longer_refused(
    db, solo, fake_redis, real_mcp_guards, monkeypatch,
):
    """``remove_media`` left the ``drafts-remove`` family.

    It used to answer ``bulk_approval_required`` for a second draft inside five
    minutes, and needed a hand-written hint because there is no bulk
    media-removal action to send the agent to — a refusal whose only way
    forward was waiting. Detaching a file from a draft reaches nobody outside
    Postory, so it is not guarded at all now (the burst guard itself left with).
    """
    from app.mcp import media_ops
    from app.mcp.tools_media import remove_media

    called = []
    monkeypatch.setattr(
        media_ops, "remove", lambda *_args: called.append(True) or {"removed": True}
    )

    for _ in range(3):
        body = await remove_media(post_id=str(uuid4()), media_id=str(uuid4()))
        assert body["removed"] is True
    assert called == [True, True, True]
