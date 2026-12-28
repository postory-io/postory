"""A post that went out, on MCP and ``/api/v1``:
the app's menu on a sent post through the web's own writers
(``platform_edit.request_platform_edit``, ``platform_delete.request_platform_delete``)
and the calendar's remove (``delivery_remove.remove_delivery``).

* ``edit_published_post`` edits the post's one live delivery that takes an edit
  (Facebook's Graph call, then Postory's copy); two such deliveries and none
  named is ``delivery_choice_required`` listing them; none is ``not_editable``,
  each delivery saying why, with the post's app link; a read-only grant is
  ``scope_required``; the refusals are audited ``refused``, never ``error``;
* ``POST /api/v1/posts/{id}/edit-on-network`` runs the same operation;
* ``POST /api/v1/posts/{id}/delete-from-network`` deletes on Facebook and answers
  each delivery as the app's dialog reads it; a Threads delivery of a user
  Meta's grant does not cover is left live (``not_deleted``, its capability);
  an id that is no delivery of the post is 404 before anything is deleted;
* ``POST /api/v1/deliveries/{id}/remove`` removes a cancelled and a failed
  delivery (the post back to a draft), refuses a pending one and a failed
  thread whose part 1 is live, and the web calendar's own remove still answers
  204 / 400 as before;
* no MCP tool deletes a sent post or removes a delivery.
Only Graph's HTTP is stubbed (respx).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import httpx
import pytest
from fastmcp.exceptions import ToolError

from app.models.mcp_oauth import McpAuditEvent
from app.models.platform_deletion import PlatformDeletion
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.services import api_keys
from tests.factories import auth_headers, make_connection, make_post, make_scheduled_post, make_user, make_x_connection
from tests.support.fakes.http import mock_http  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db

GRAPH = "graph.facebook.com"
V = "/v25.0"
SCOPES = "pages_show_list pages_manage_posts pages_manage_engagement pages_read_engagement"


def _error(raised) -> dict:
    return json.loads(str(raised.value))


def _page(db, user, page: str, name: str):
    return make_connection(
        db, user, platform="facebook", platform_user_id=page, platform_username=name,
        access_token="page-tok", refresh_token="user-tok", granted_scopes=SCOPES,
    )


def _published(db, user, conn, post, pid: str, text: str = "Old text", **extra):
    return make_scheduled_post(
        db, user, post, conn, status="published", platform_post_ids=[pid], platform_post_id=pid,
        published_part_count=1, published_at=datetime.now(timezone.utc),
        resolved_parts=[{"text": text, "media_ids": []}], **extra,
    )


@pytest.fixture()
def admin(db, fake_redis):  # noqa: F811 — Facebook is a preview network: an admin's
    user = make_user(db, is_admin=True)
    page = _page(db, user, "1000", "Reverie Studio")
    db.commit()
    return user, page


def _audits(db, tool: str) -> list[str]:
    db.expire_all()
    return [row.status for row in db.query(McpAuditEvent).filter(McpAuditEvent.tool == tool)]


# --------------------------------------------------------------------------- #
# MCP edit_published_post
# --------------------------------------------------------------------------- #
async def test_the_one_editable_delivery_is_edited_on_facebook_then_in_postory(db, monkeypatch, admin, mock_http):  # noqa: F811
    from app.mcp.tools_published import edit_published_post

    user, page = admin
    x = make_x_connection(db, user)
    post = make_post(db, user, content="Old text", status="archived", social_connection_id=page.id)
    row = _published(db, user, page, post, "1000_1", platform_post_url="https://www.facebook.com/p/1")
    # A second delivery on X takes no edit, so it is no choice to make.
    _published(db, user, x, post, "55")
    db.commit()
    graph = mock_http.route(method="POST", host=GRAPH, path=f"{V}/1000_1").mock(
        return_value=httpx.Response(200, json={"success": True}))
    as_caller(monkeypatch, db, user)

    out = await edit_published_post(post_id=str(post.id), text="New text")

    assert out["status"] == "edited" and out["delivery_id"] == str(row.id) and out["network"] == "facebook"
    assert out["permalink"] == "https://www.facebook.com/p/1" and str(post.id) in out["post_url"]
    assert json.loads(graph.calls.last.request.content) == {"message": "New text"}
    db.expire_all()
    assert db.get(ScheduledPost, row.id).resolved_parts[0]["text"] == "New text"
    assert db.get(Post, post.id).per_connection_settings[str(page.id)]["parts_override"] == ["New text"]
    assert _audits(db, "edit_published_post") == ["ok"]


async def test_two_editable_deliveries_need_a_choice_then_the_named_one_is_edited(db, monkeypatch, admin, mock_http):  # noqa: F811
    from app.mcp.tools_published import edit_published_post

    user, page = admin
    other = _page(db, user, "2000", "Second")
    post = make_post(db, user, content="Old text", status="archived", social_connection_id=page.id)
    first = _published(db, user, page, post, "1000_1")
    second = _published(db, user, other, post, "2000_1")
    db.commit()
    graph = mock_http.route(method="POST", host=GRAPH, path=f"{V}/2000_1").mock(
        return_value=httpx.Response(200, json={"success": True}))
    as_caller(monkeypatch, db, user)

    with pytest.raises(ToolError) as refused:
        await edit_published_post(post_id=str(post.id), text="New text")
    body = _error(refused)
    assert body["code"] == "delivery_choice_required"
    assert {(d["delivery_id"], d["network"], d["handle"]) for d in body["deliveries"]} == {
        (str(first.id), "facebook", "Reverie Studio"), (str(second.id), "facebook", "Second"),
    }
    assert not graph.called

    out = await edit_published_post(post_id=str(post.id), text="New text", delivery_id=str(second.id))
    assert out["delivery_id"] == str(second.id) and graph.call_count == 1
    assert sorted(_audits(db, "edit_published_post")) == ["ok", "refused"]


async def test_no_editable_delivery_says_why_per_delivery_with_the_post_link(db, monkeypatch, fake_redis):  # noqa: F811
    from app.mcp.tools_published import edit_published_post

    user = make_user(db)
    x = make_x_connection(db, user, platform_username="me")
    post = make_post(db, user, content="X post", status="archived", social_connection_id=x.id)
    row = _published(db, user, x, post, "55")
    draft = make_post(db, user, content="Never sent", social_connection_id=x.id)
    db.commit()
    as_caller(monkeypatch, db, user)

    with pytest.raises(ToolError) as refused:
        await edit_published_post(post_id=str(post.id), text="New")
    body = _error(refused)
    assert body["code"] == "not_editable" and str(post.id) in body["post_url"]
    [entry] = body["deliveries"]
    assert (entry["delivery_id"], entry["network"], entry["handle"]) == (str(row.id), "x", "me")
    assert entry["reason"] and "X" in entry["reason"]

    # Named, the X delivery gets the web's own refusal (the capability's code and state).
    with pytest.raises(ToolError) as named:
        await edit_published_post(post_id=str(post.id), text="New", delivery_id=str(row.id))
    assert _error(named)["code"] == "capability_unsupported"
    assert _error(named)["capability"] == "edit_published"
    # Every refusal once the post is known to be the user's carries its link.
    assert str(post.id) in _error(named)["post_url"]

    with pytest.raises(ToolError) as never_sent:
        await edit_published_post(post_id=str(draft.id), text="New")
    assert (_error(never_sent)["code"], _error(never_sent)["deliveries"]) == ("not_editable", [])
    assert set(_audits(db, "edit_published_post")) == {"refused"}


async def test_a_grant_without_publish_is_refused_scope_required(db, monkeypatch, fake_redis):  # noqa: F811
    from app.mcp.registry import SCOPE_DRAFTS, SCOPE_READ
    from app.mcp.tools_published import edit_published_post

    user = make_user(db)
    post = make_post(db, user, content="x")
    db.commit()
    as_caller(monkeypatch, db, user, scopes=[SCOPE_READ, SCOPE_DRAFTS])

    with pytest.raises(ToolError) as refused:
        await edit_published_post(post_id=str(post.id), text="New")
    assert _error(refused)["code"] == "scope_required"


def test_no_mcp_tool_deletes_a_sent_post_or_removes_a_delivery():
    import app.main  # noqa: F401 — fills TOOL_MANIFEST
    from app.api.v1_invoke import API_OPERATIONS
    from app.mcp.registry import TOOL_MANIFEST

    for name in ("delete_published_post", "remove_delivery"):
        assert name in API_OPERATIONS and name not in TOOL_MANIFEST
    assert "edit_published_post" in TOOL_MANIFEST


# --------------------------------------------------------------------------- #
# /api/v1
# --------------------------------------------------------------------------- #
def _key(db, user, scopes=None) -> dict:
    from app.mcp.registry import SCOPE_DRAFTS, SCOPE_PUBLISH, SCOPE_READ

    _row, secret = api_keys.create_key(db, user, name="ci", scopes=scopes or [SCOPE_READ, SCOPE_DRAFTS, SCOPE_PUBLISH])
    db.commit()
    return {"Authorization": f"Bearer {secret}"}


def _client():
    from app.main import app

    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_rest_edits_and_deletes_from_the_network(db, admin, mock_http):  # noqa: F811
    user, page = admin
    post = make_post(db, user, content="Old text", status="archived", social_connection_id=page.id)
    row = _published(db, user, page, post, "1000_1")
    db.commit()
    headers = _key(db, user)
    mock_http.route(method="POST", host=GRAPH, path=f"{V}/1000_1").mock(
        return_value=httpx.Response(200, json={"success": True}))
    deleted = mock_http.route(method="DELETE", host=GRAPH, path=f"{V}/1000_1").mock(
        return_value=httpx.Response(200, json={"success": True}))

    async with _client() as client:
        edited = await client.post(f"/api/v1/posts/{post.id}/edit-on-network", headers=headers, json={"text": "New"})
        assert edited.status_code == 200, edited.text
        assert edited.json()["delivery_id"] == str(row.id)

        unknown = await client.post(f"/api/v1/posts/{post.id}/delete-from-network", headers=headers,
                                    json={"delivery_ids": [str(post.id)]})
        assert (unknown.status_code, unknown.json()["code"]) == (404, "not_found")
        assert not deleted.called

        gone = await client.post(f"/api/v1/posts/{post.id}/delete-from-network", headers=headers,
                                 json={"delivery_ids": [str(row.id)]})
        assert gone.status_code == 200, gone.text
        [entry] = gone.json()["deliveries"]
        assert (entry["status"], entry["parts_deleted"], entry["capability"]) == ("deleted", 1, "available")
        assert gone.json()["not_deleted"] == []

        published = await client.get(
            "/api/v1/deliveries/published", headers=headers,
            params={"since": "2020-01-01T00:00:00+00:00", "until": "2100-01-01T00:00:00+00:00",
                    "connection_id": str(page.id)},
        )
        # The note in REST words: the API itself deletes from a network.
        assert "delete-from-network" in published.json()["note"]
    db.expire_all()
    assert db.query(PlatformDeletion).filter(PlatformDeletion.delivery_id == row.id).count() == 1


async def test_rest_leaves_a_threads_post_live_where_the_grant_is_missing(db, fake_redis, mock_http):  # noqa: F811
    user = make_user(db)
    threads = make_connection(db, user, platform="threads", platform_username="me")
    post = make_post(db, user, content="Threads post", status="archived", social_connection_id=threads.id)
    row = _published(db, user, threads, post, "777")
    db.commit()
    headers = _key(db, user)

    async with _client() as client:
        answer = await client.post(f"/api/v1/posts/{post.id}/delete-from-network", headers=headers,
                                   json={"connection_ids": [str(threads.id)]})
    assert answer.status_code == 200, answer.text
    [entry] = answer.json()["deliveries"]
    assert (entry["capability"], entry["status"]) == ("needs_reconnect", "published")  # granted no threads_delete
    assert answer.json()["not_deleted"] == [str(row.id)]


async def test_rest_removes_dead_deliveries_and_refuses_live_ones(db, fake_redis):  # noqa: F811
    from app.main import app  # noqa: F401

    user = make_user(db)
    x = make_x_connection(db, user)
    cancelled_post = make_post(db, user, content="a", status="scheduled", social_connection_id=x.id)
    cancelled = make_scheduled_post(db, user, cancelled_post, x, status="cancelled")
    failed_post = make_post(db, user, content="b", status="scheduled", social_connection_id=x.id)
    failed = make_scheduled_post(db, user, failed_post, x, status="failed")
    pending_post = make_post(db, user, content="c", status="scheduled", social_connection_id=x.id)
    pending = make_scheduled_post(db, user, pending_post, x, status="pending")
    thread_post = make_post(db, user, content="d", status="scheduled", social_connection_id=x.id)
    live_thread = make_scheduled_post(db, user, thread_post, x, status="failed", platform_post_ids=["9"],
                                      published_part_count=1)
    db.commit()
    ids = {name: row.id for name, row in (("cancelled", cancelled), ("failed", failed), ("pending", pending),
                                           ("live_thread", live_thread))}
    headers = _key(db, user)

    async with _client() as client:
        for name, post_id in (("cancelled", cancelled_post.id), ("failed", failed_post.id)):
            done = await client.post(f"/api/v1/deliveries/{ids[name]}/remove", headers=headers)
            assert done.status_code == 200, done.text
            assert done.json() == {**done.json(), "removed": True, "post_id": str(post_id), "post_status": "draft"}
        again = await client.post(f"/api/v1/deliveries/{ids['cancelled']}/remove", headers=headers)
        assert (again.status_code, again.json()["code"]) == (404, "not_found")
        queued = await client.post(f"/api/v1/deliveries/{ids['pending']}/remove", headers=headers)
        assert (queued.status_code, queued.json()["code"], queued.json()["delivery_status"]) == (
            409, "delivery_not_removable", "pending")
        partly = await client.post(f"/api/v1/deliveries/{ids['live_thread']}/remove", headers=headers)
        assert (partly.status_code, partly.json()["code"]) == (409, "thread_part_live")

        from app.mcp.registry import SCOPE_DRAFTS, SCOPE_READ

        drafts_only = _key(db, user, [SCOPE_READ, SCOPE_DRAFTS])
        scoped = await client.post(f"/api/v1/deliveries/{ids['pending']}/remove", headers=drafts_only)
        assert (scoped.status_code, scoped.json()["code"]) == (403, "scope_required")
    db.expire_all()
    assert db.get(ScheduledPost, ids["cancelled"]) is None and db.get(ScheduledPost, ids["failed"]) is None
    assert db.get(ScheduledPost, ids["pending"]) is not None and db.get(ScheduledPost, ids["live_thread"]) is not None
    assert _audits(db, "remove_delivery").count("refused") == 3


def test_the_web_calendar_remove_answers_as_before(db, raw_client, fake_redis):  # noqa: F811
    user = make_user(db)
    x = make_x_connection(db, user)
    post = make_post(db, user, content="a", status="scheduled", social_connection_id=x.id)
    failed = make_scheduled_post(db, user, post, x, status="failed")
    other = make_post(db, user, content="b", status="scheduled", social_connection_id=x.id)
    pending = make_scheduled_post(db, user, other, x, status="pending")
    db.commit()

    queued = raw_client.delete(f"/api/v1/scheduled-posts/{pending.id}", headers=auth_headers(user))
    assert queued.status_code == 400
    assert queued.json()["detail"].startswith("Cannot delete a scheduled post with status 'pending'.")
    removed = raw_client.delete(f"/api/v1/scheduled-posts/{failed.id}", headers=auth_headers(user))
    assert removed.status_code == 204

    from app.database import SessionLocal

    fresh = SessionLocal()
    try:
        assert fresh.get(ScheduledPost, failed.id) is None
        assert fresh.get(Post, post.id).status == "draft"
    finally:
        fresh.close()


async def test_rest_named_refusal_carries_the_post_link_with_its_own_status(db, fake_redis):  # noqa: F811
    """A named delivery on a network that takes no edit answered
    capability_unsupported without post_url (prod mcp_call_logs 3457); its status and
    code stay the web's."""
    from app.main import app  # noqa: F401

    user = make_user(db)
    x = make_x_connection(db, user, platform_username="me")
    post = make_post(db, user, content="X post", status="archived", social_connection_id=x.id)
    row = _published(db, user, x, post, "55")
    db.commit()
    headers = _key(db, user)

    async with _client() as client:
        named = await client.post(f"/api/v1/posts/{post.id}/edit-on-network", headers=headers,
                                  json={"text": "New", "delivery_id": str(row.id)})
        unknown = await client.post(f"/api/v1/posts/{post.id}/edit-on-network", headers=headers,
                                    json={"text": "New", "delivery_id": "00000000-0000-0000-0000-000000000000"})
    assert named.status_code == 422, named.text
    assert named.json()["code"] == "capability_unsupported" and str(post.id) in named.json()["post_url"]
    assert unknown.status_code == 404 and str(post.id) in unknown.json()["post_url"]
    assert _audits(db, "edit_published_post") == ["refused", "refused"]


async def test_rest_remove_after_a_default_cancel_says_the_cancel_removed_it(db, fake_redis):  # noqa: F811
    """A default cancel (return_to_draft) that returned the post to
    draft deleted the delivery, so its remove answered a bare 404. Still not_found; the
    message says why. With return_to_draft false the delivery stays and is removed."""
    from app.main import app  # noqa: F401

    user = make_user(db)
    x = make_x_connection(db, user)
    first = make_post(db, user, content="a", status="scheduled", social_connection_id=x.id)
    queued = make_scheduled_post(db, user, first, x, status="pending")
    second = make_post(db, user, content="b", status="scheduled", social_connection_id=x.id)
    kept = make_scheduled_post(db, user, second, x, status="pending")
    db.commit()
    queued_id, kept_id = queued.id, kept.id
    headers = _key(db, user)

    async with _client() as client:
        cancelled = await client.post(f"/api/v1/deliveries/{queued_id}/cancel", headers=headers)
        assert cancelled.status_code == 200 and cancelled.json()["post_status"] == "draft", cancelled.text
        gone = await client.post(f"/api/v1/deliveries/{queued_id}/remove", headers=headers)
        only = await client.post(f"/api/v1/deliveries/{kept_id}/cancel", headers=headers,
                                 json={"return_to_draft": False})
        assert only.status_code == 200, only.text
        removed = await client.post(f"/api/v1/deliveries/{kept_id}/remove", headers=headers)
    assert (gone.status_code, gone.json()["code"]) == (404, "not_found")
    assert "returned the post to draft" in gone.json()["message"]
    assert removed.status_code == 200 and removed.json()["removed"] is True
