"""The planner's "Cancel send" puts the post back in Drafts.

A post whose rows are all cancelled stays ``scheduled``
(``derive_scheduled_status``), so after "Cancel send" on an AI app's frozen rows
it would sit in the Scheduled tab looking queued while nothing goes out. ``PATCH /scheduled-posts/{id}``
with ``return_to_draft`` ends the delivery the way the MCP ``cancel_scheduled``
tool does: once nothing else of the post is live or out, it is a draft again.
Without the flag a web cancel keeps its old outcome.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.database import SessionLocal
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from tests.factories import auth_headers, make_connection, make_post, make_scheduled_post
from tests.unit.mcp._publish_support import solo  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db


def _frozen_row(db, user, post, conn, grant):
    """The row ``apply_bulk_deliveries`` / ``schedule_draft`` writes."""
    return make_scheduled_post(
        db, user, post, conn, status="pending", created_via="mcp",
        mcp_grant_id=grant, mcp_grant_token_version=user.token_version or 0,
        parts_confirmed_at=datetime.now(timezone.utc),
        resolved_parts=[{"text": "approved copy", "media_ids": []}],
    )


def _setup(db, solo, *, sibling: bool):
    user, conn, grant = solo
    post = make_post(db, user, content="approved copy", status="scheduled",
                     social_connection_id=conn.id)
    row = _frozen_row(db, user, post, conn, grant)
    other = None
    if sibling:
        bsky = make_connection(db, user, platform="bluesky",
                               platform_username="me.bsky.social")
        other = _frozen_row(db, user, post, bsky, grant)
    db.commit()
    return user, post.id, row.id, (other.id if other else None)


def _cancel(raw_client, user, row_id, **extra):
    return raw_client.patch(
        f"/api/v1/scheduled-posts/{row_id}",
        headers=auth_headers(user),
        json={"status": "cancelled", **extra},
    )


def _read(post_id, row_ids):
    with SessionLocal() as fresh:
        post = fresh.get(Post, post_id)
        rows = {rid: fresh.get(ScheduledPost, rid) for rid in row_ids if rid}
        return post.status, {rid: (r.status if r else None) for rid, r in rows.items()}


def test_cancel_send_on_the_only_row_returns_the_post_to_drafts(db, solo, raw_client):
    user, post_id, row_id, _ = _setup(db, solo, sibling=False)

    resp = _cancel(raw_client, user, row_id, return_to_draft=True)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["id"] == str(row_id) and body["status"] == "cancelled"
    post_status, rows = _read(post_id, [row_id])
    assert post_status == "draft"
    # A draft has no schedule rows: the cancelled delivery is gone with it.
    assert rows[row_id] is None


def test_cancel_send_with_a_queued_sibling_keeps_the_post_scheduled(db, solo, raw_client):
    user, post_id, row_id, other_id = _setup(db, solo, sibling=True)

    resp = _cancel(raw_client, user, row_id, return_to_draft=True)

    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "cancelled"
    post_status, rows = _read(post_id, [row_id, other_id])
    assert post_status == "scheduled"
    assert rows == {row_id: "cancelled", other_id: "pending"}


def test_a_plain_web_cancel_still_keeps_the_post_scheduled(db, solo, raw_client):
    user, post_id, row_id, _ = _setup(db, solo, sibling=False)

    resp = _cancel(raw_client, user, row_id)

    assert resp.status_code == 200, resp.text
    post_status, rows = _read(post_id, [row_id])
    assert post_status == "scheduled"
    assert rows[row_id] == "cancelled"


@pytest.mark.parametrize(
    "extra",
    [
        {"status": "skipped"},
        {"scheduled_at": "2099-01-01T09:00:00+00:00"},
        {"mode": "reminder"},
    ],
)
def test_return_to_draft_goes_only_with_a_bare_cancel(db, solo, raw_client, extra):
    user, post_id, row_id, _ = _setup(db, solo, sibling=False)

    resp = raw_client.patch(
        f"/api/v1/scheduled-posts/{row_id}",
        headers=auth_headers(user),
        json={"status": "cancelled", "return_to_draft": True, **extra},
    )

    assert resp.status_code == 422
    assert "return_to_draft" in resp.text
    assert _read(post_id, [row_id]) == ("scheduled", {row_id: "pending"})
