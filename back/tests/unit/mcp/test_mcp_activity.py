"""Account isolation, stable history pagination, and safe audit projection."""
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.models.mcp_oauth import McpAuditEvent, McpOAuthClient, McpOAuthGrant
from app.services.mcp_activity import safe_metadata
from app.utils.security import create_access_token
from tests.factories import auth_headers, make_user

pytestmark = pytest.mark.db
URL = "/api/mcp/grants/activity"


def event(db, user, **overrides):
    row = McpAuditEvent(user_id=user.id, tool="list_accounts", tool_class="READ", status="ok")
    for key, value in overrides.items():
        setattr(row, key, value)
    db.add(row)
    db.flush()
    return row


def test_history_and_filter_options_are_user_scoped(client, db, user):
    other = make_user(db)
    mine = event(db, user, client_id="mine")
    event(db, other, tool="secret_tool", client_id="other", args_summary={"token": "secret"})
    body = client.get(URL, headers=auth_headers(user)).json()
    assert [row["id"] for row in body["events"]] == [str(mine.id)]
    assert [app["client_id"] for app in body["apps"]] == ["mine"]
    assert body["tools"] == ["list_accounts"]
    assert client.get(URL, params={"client_id": "other"}, headers=auth_headers(user)).json()["events"] == []


def test_cursor_filters_and_new_events_do_not_duplicate_pages(client, db, user):
    first = event(db, user, client_id="one", status="denied")
    second = event(db, user, client_id="one", status="denied")
    event(db, user, client_id="two")
    filters = {"limit": 1, "client_id": "one", "status": "denied", "tool": "list_accounts"}
    body = client.get(URL, params=filters, headers=auth_headers(user)).json()
    assert [e["id"] for e in body["events"]] == [str(second.id)]
    assert body["next_cursor"] == str(second.id)
    event(db, user, client_id="one", status="denied")
    page = client.get(URL, params={**filters, "before": body["next_cursor"]}, headers=auth_headers(user)).json()
    assert [e["id"] for e in page["events"]] == [str(first.id)]
    assert page["next_cursor"] is None


def test_revoked_and_deleted_clients_keep_attribution_without_secrets(client, db, user):
    grant_id = uuid4()
    client_row = McpOAuthClient(client_id="retired", client_data={"client_name": "Old app", "client_secret": "never-show"})
    db.add(client_row)
    db.add(McpOAuthGrant(id=grant_id, user_id=user.id, client_id="retired", scopes=["postory:read"], token_version=0, revoked_at=datetime.now(timezone.utc)))
    event(db, user, client_id="retired", grant_id=grant_id, args_summary={"content": "private post", "url": "https://example.com/token", "limit": 10, "post_id": str(uuid4())})
    response = client.get(URL, headers=auth_headers(user))
    body = response.json()
    assert body["apps"] == [{
        "client_id": "retired", "client_name": "Old app", "client_kind": "ai_app",
        "client_label": "Old app", "connected": False,
    }]
    assert body["events"][0]["client_name"] == "Old app"
    assert "private post" not in response.text and "never-show" not in response.text and "example.com/token" not in response.text
    assert body["events"][0]["metadata"]["limit"] == 10
    db.delete(client_row)
    db.flush()
    record = client.get(URL, headers=auth_headers(user)).json()["events"][0]
    assert record["client_id"] == "retired" and record["client_name"] is None


def test_browser_login_required_and_cursor_validated(client, user):
    token = create_access_token(str(user.id), purpose="mcp")
    assert client.get(URL, headers={"Authorization": f"Bearer {token}"}).status_code == 401
    for params in ({"before": -1}, {"before": "999999999999999999999999999999"}, {"limit": 101}, {"status": "anything"}):
        assert client.get(URL, params=params, headers=auth_headers(user)).status_code == 422


def test_bad_legacy_summary_cannot_expose_raw_arguments():
    assert safe_metadata(["secret"]) == {}
    assert safe_metadata({"prompt": "secret", "nested": {"token": "secret"}, "count": 4, "drafts": True}) == {"count": 4, "drafts": True}


def test_numeric_metadata_reaches_the_activity_log_unchanged(client, db, user):
    """A price is a NUMBER. The projection keeps ints and finite floats and
    drops strings, and `McpActivityEvent.metadata` types them `str|int|float|
    bool` — so a `credits` key needs no schema or projection change to land."""
    event(db, user, tool="publish_draft", tool_class="WRITE",
          args_summary={"credits": 1.5, "deliveries": 2, "note": "dropped"})
    metadata = client.get(URL, headers=auth_headers(user)).json()["events"][0]["metadata"]
    assert metadata["credits"] == 1.5 and metadata["deliveries"] == 2
    assert "note" not in metadata


def test_a_ten_reply_batch_names_every_delivery_it_wrote():
    """One `answer_replies` batch writes up to ten rows across two tables, and
    the activity row must name each one WITHOUT losing its totals.

    `safe_metadata` keeps a string only under an id-shaped key whose value is
    id-shaped, so `_delivery_keys` puts the outcome in the KEY
    (`delivery_01_task_error_id`) and the bare id in the value — a compound
    value or a separate `delivery_01_status` word would be dropped silently and
    the row would look built while recording nothing. This is that measurement,
    not a restatement of it: the summaries go through the real projection.

    The worst realistic shape: item 0 sent and its awaited outcome `failed`,
    eight queued, one refusal. The failed delivery is still named — that row
    exists and is the one the user asks about — and the refusal names none,
    because it never reached a table.
    """
    from app.mcp.tools_reply import _reply_result_summary, _reply_summary

    token, connection_id = "tok-" + "a" * 40, str(uuid4())
    results = [{
        "index": 0, "ok": True, "kind": "sent", "post_id": str(uuid4()),
        "task_id": str(uuid4()), "status": "failed",
    }]
    results += [{
        "index": i, "ok": True, "kind": "queued", "post_id": str(uuid4()),
        "scheduled_post_id": str(uuid4()), "status": "pending",
    } for i in range(1, 9)]
    results.append({"index": 9, "ok": False, "error": {"code": "reply_target_unavailable"}})
    body = {
        "results": results, "sent": 1, "queued": 8, "failed": 1,
        "credits": 9.0, "approval_mode": "chat", "note": "…",
    }
    # `registry`'s wrapper merges the two halves in exactly this order before
    # the row is written; `safe_metadata` is what the activity API then serves.
    merged = {
        **_reply_summary({"items": [{}] * 10, "connection_id": connection_id,
                          "confirmation_token": token}),
        **_reply_result_summary(body),
    }
    metadata = safe_metadata(merged)

    delivery = {k: v for k, v in metadata.items() if k.startswith("delivery_")}
    assert set(delivery) == {"delivery_01_task_error_id"} | {
        f"delivery_{slot:02d}_schedule_scheduled_id" for slot in range(2, 10)
    }
    assert delivery["delivery_01_task_error_id"] == results[0]["task_id"]
    assert all(v == results[i]["scheduled_post_id"] for i, v in
               enumerate((delivery[f"delivery_{s:02d}_schedule_scheduled_id"]
                          for s in range(2, 10)), start=1))
    # The totals survive beside them: the counts are emitted first precisely so
    # a truncated tail can never cost the row its arithmetic.
    assert metadata["sent"] == 1 and metadata["queued"] == 8 and metadata["failed"] == 1
    assert metadata["credits"] == 9.0 and metadata["approval_mode"] == "chat"
    assert metadata["items_count"] == 10 and metadata["connection_id"] == connection_id
    assert metadata["confirmation_token_len"] == len(token) and token not in str(metadata)
    # Nine ids + four counts + `approval_mode` + three args is 17: under
    # `audit.MAX_SUMMARY_KEYS`, where `safe_metadata` starts dropping keys —
    # and nothing was dropped on the way, which is the other half of the point.
    assert len(metadata) == len(merged) < 24
