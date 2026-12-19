"""A delivery a key schedules carries the key's provenance: the
``scheduled_posts`` row is stamped ``api`` like the draft, and the
answer's note names what ends a key's access (revoking it), not an AI app's
(disconnecting it)."""

from __future__ import annotations

import pytest

from app.mcp import schedule_ops
from app.mcp.auth import McpCaller
from app.models.scheduled_post import ScheduledPost
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.api_v1.test_v1_writes import _call, _key, _soon, owner  # noqa: F401  (owner: fixture)


def _caller(**kw) -> McpCaller:
    return McpCaller(user_id="00000000-0000-0000-0000-000000000001", is_admin=False, **kw)


def test_the_queued_note_names_what_ends_the_callers_access():
    assert "Disconnecting this AI app cancels it." in schedule_ops.queued_note(_caller())
    assert "Disconnecting this AI app cancels it." in schedule_ops.queued_note(None)
    note = schedule_ops.queued_note(_caller(credential="api_key", key_kind="api_key"))
    assert "Revoking this API key cancels it." in note
    assert "AI app" not in note.replace("AI access", "")


@pytest.mark.db
async def test_a_key_schedule_stamps_the_row_and_words_the_note(fastapi_app, db, fake_redis, owner):
    user, _ = owner
    _, key = _key(db, user)
    post_id = (await _call(fastapi_app, "POST", "/api/v1/drafts", key, {"parts": [{"text": "plan"}]})).json()["draft"]["id"]

    scheduled = await _call(fastapi_app, "POST", f"/api/v1/drafts/{post_id}/schedule", key, {"scheduled_at": _soon(60)})

    assert scheduled.status_code == 201, scheduled.text
    body = scheduled.json()
    row = db.get(ScheduledPost, body["scheduled_post_id"])
    assert row.created_via == "api" and row.mcp_grant_id is not None
    assert "Revoking this API key cancels it." in body["note"]
    assert "Disconnecting" not in body["note"]


# --------------------------------------------------------------------------- #
# share_preview → preview_url, as on MCP (E5 step 7)
# --------------------------------------------------------------------------- #
@pytest.mark.db
async def test_share_preview_answers_the_public_link_on_every_write(fastapi_app, db, fake_redis, owner):
    user, _ = owner
    _, key = _key(db, user)

    plain = await _call(fastapi_app, "POST", "/api/v1/drafts", key, {"parts": [{"text": "no link"}]})
    assert plain.status_code == 201, plain.text
    assert plain.json()["preview_url"] is None

    shared = await _call(fastapi_app, "POST", "/api/v1/drafts", key, {"parts": [{"text": "link"}], "share_preview": True})
    assert shared.status_code == 201, shared.text
    url = shared.json()["preview_url"]
    assert url and "/p/" in url

    # Scheduling a post that already has a link answers it; asking makes one.
    post_id = plain.json()["draft"]["id"]
    scheduled = await _call(
        fastapi_app, "POST", f"/api/v1/drafts/{post_id}/schedule", key,
        {"scheduled_at": _soon(60), "share_preview": True},
    )
    assert scheduled.status_code == 201, scheduled.text
    assert "/p/" in scheduled.json()["preview_url"]

    posted = await _call(
        fastapi_app, "POST", "/api/v1/posts", key,
        {"parts": [{"text": "one call"}], "mode": "schedule", "scheduled_at": _soon(90), "share_preview": True},
    )
    assert posted.status_code == 201, posted.text
    assert "/p/" in posted.json()["preview_url"]
    assert posted.json()["status"] == "scheduled"


# --------------------------------------------------------------------------- #
# credits_outlook, as on MCP
# --------------------------------------------------------------------------- #
