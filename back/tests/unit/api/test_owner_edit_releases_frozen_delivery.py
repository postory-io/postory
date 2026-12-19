"""An owner's web edit hands an MCP-frozen delivery back to the live draft.

``schedule_draft`` freezes the copy it validated (``parts_confirmed_at`` +
``resolved_parts``) so an AI app cannot send an edit nobody confirmed. When
the owner then replaces the image in the web app, a kept snapshot would hold the
deleted media id and every delivery would fail, a web retry re-sending the same
dead snapshot. The owner's own edit or retry in the web app is the owner's
decision, so it releases the freeze; an MCP edit never does, and a row with
parts already live keeps the snapshot that records them.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.models.post_media import PostMedia
from app.models.scheduled_post import ScheduledPost
from app.services.publish.mcp_authorization import mcp_delivery_error
from app.services.publish_credits import PRICING_VERSION
from app.tasks.publisher.parts import resolve_scheduled_parts
from tests.factories import make_post, make_post_media, make_scheduled_post
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.support.images import image_bytes
from tests.unit.mcp._publish_support import solo  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db


def _frozen(db, solo, *, status="pending", post_status="scheduled", published=0):
    """A post with one image and the MCP-confirmed row ``schedule_draft`` writes."""
    from app.services.publish_credits import publish_cost

    user, conn, grant = solo
    post = make_post(db, user, content="approved copy", status=post_status,
                     social_connection_id=conn.id)
    old = make_post_media(db, post)
    snapshot = [{"text": "approved copy", "media_ids": [str(old.id)]}]
    if published:
        snapshot.append({"text": "approved tail", "media_ids": []})
    row = make_scheduled_post(
        db, user, post, conn, status=status, created_via="mcp",
        mcp_grant_id=grant, mcp_grant_token_version=user.token_version or 0,
        parts_confirmed_at=datetime.now(timezone.utc),
        confirmed_settings={"community_id": None, "share_with_followers": True,
                            "credits_per_delivery": publish_cost(user)},
        resolved_parts=snapshot,
        published_part_count=published,
        platform_post_ids=["live-prefix"] if published else None,
    )
    db.commit()
    return post, old, row


def _parts(db, row_id):
    db.expire_all()
    row = db.get(ScheduledPost, row_id)
    return row, resolve_scheduled_parts(db, row, is_ghost=False, scheduled_post_id=row_id)


def _assert_released(db, row):
    assert row.parts_confirmed_at is None
    assert row.resolved_parts is None
    # No approved audience or old price survives: the edit reprices at today's price.
    assert row.confirmed_settings == {"pricing_version": PRICING_VERSION}
    assert row.mcp_grant_id is None and row.created_via == "web"
    # Released to the owner, so the AI-app gate no longer applies to it.
    assert mcp_delivery_error(db, row) is None


def test_web_image_replace_releases_the_frozen_row(db, solo, r2):  # noqa: F811
    """(1) The prod sequence: delete the image, upload a new one, confirm it."""
    from app.api.routes.media import confirm_media_upload, delete_post_media_item
    from app.services import r2_storage

    user, _conn, _grant = solo
    post, old, row = _frozen(db, solo)
    row_id = row.id

    delete_post_media_item(post.id, old.id, current_user=user, db=db, edit_lease_token=None)
    new = make_post_media(db, post, status="pending")
    db.commit()
    # The browser's presigned PUT: confirm finds the object and copies it into the library.
    r2_storage.upload_bytes(new.r2_key, image_bytes(), new.mime_type)
    confirm_media_upload(post.id, new.id, current_user=user, db=db)

    row, (parts, _tail, start) = _parts(db, row_id)
    _assert_released(db, row)
    assert db.get(PostMedia, old.id) is None
    assert start == 0 and parts == [("approved copy", [new.id])]


async def test_web_text_edit_releases_the_frozen_row(db, solo):
    """(2) A PUT from the composer: the owner's new text is what goes out."""
    from app.api.routes.posts import update_post
    from app.schemas.post import UpdatePostRequest

    user, _conn, _grant = solo
    post, old, row = _frozen(db, solo)
    row_id = row.id

    await update_post(post.id, UpdatePostRequest(content="owner rewrote it"),
                      current_user=user, db=db, session_id=None)

    row, (parts, _tail, _start) = _parts(db, row_id)
    _assert_released(db, row)
    assert parts == [("owner rewrote it", [old.id])]


async def test_a_date_only_save_keeps_the_freeze(db, solo):
    """A calendar drag of the post retimes its timeline anchor (``event_date``)
    only: it changes nothing the approved delivery sends, so the snapshot stays."""
    from app.api.routes.posts import update_post
    from app.schemas.post import UpdatePostRequest

    user, _conn, _grant = solo
    post, old, row = _frozen(db, solo)
    row_id = row.id
    when = datetime.now(timezone.utc) + timedelta(days=3)

    await update_post(post.id, UpdatePostRequest(event_date=when),
                      current_user=user, db=db, session_id=None)

    row, (parts, _tail, _start) = _parts(db, row_id)
    assert row.parts_confirmed_at is not None and row.created_via == "mcp"
    assert row.resolved_parts == [{"text": "approved copy", "media_ids": [str(old.id)]}]
    assert parts == [("approved copy", [old.id])]
    assert db.get(type(post), post.id).event_date == when


async def test_expect_status_refuses_a_post_that_changed(db, solo):
    """A stale calendar draft card (the post was scheduled elsewhere) changes
    nothing: 409 ``post_status_changed``, and the freeze and date stay."""
    from app.api.routes.posts import update_post, update_post_status
    from app.schemas.post import UpdatePostRequest, UpdatePostStatusRequest
    from app.services.coded_http_error import POST_STATUS_CHANGED, CodedHTTPException

    user, _conn, _grant = solo
    post, _old, row = _frozen(db, solo)  # status "scheduled"
    row_id, before = row.id, post.event_date

    with pytest.raises(CodedHTTPException) as exc:
        await update_post(
            post.id,
            UpdatePostRequest(event_date=datetime.now(timezone.utc) + timedelta(days=3), expect_status="draft"),
            current_user=user, db=db, session_id=None,
        )
    assert exc.value.status_code == 409 and exc.value.code == POST_STATUS_CHANGED
    assert exc.value.fields == {"status": "scheduled"}
    db.rollback()

    with pytest.raises(CodedHTTPException) as exc:
        update_post_status(post.id, UpdatePostStatusRequest(status="archived", expect_status="draft"),
                           current_user=user, db=db)
    assert exc.value.code == POST_STATUS_CHANGED
    db.rollback()
    db.expire_all()
    row = db.get(ScheduledPost, row_id)
    assert row.status == "pending" and row.parts_confirmed_at is not None
    fresh = db.get(type(post), post.id)
    assert fresh.status == "scheduled" and fresh.event_date == before


async def test_status_change_reads_expect_status_under_the_post_lock(db, solo, monkeypatch):
    """"Back to draft if still archived": the post is scheduled by another
    request after the route's first, unlocked read. The check reads the post
    again under its lock, held through the change, so it sees the schedule and
    refuses — the new delivery is never deleted (Codex, item C)."""
    from app.api.routes import posts as route
    from app.models.post import Post
    from app.schemas.post import UpdatePostStatusRequest
    from app.services.coded_http_error import POST_STATUS_CHANGED, CodedHTTPException

    user, conn, _grant = solo
    post = make_post(db, user, content="a post", status="archived", social_connection_id=conn.id)
    db.commit()
    real_get_post = route.posts_service.get_post
    locked = []
    scheduled = {}

    def get_post(db_, user_, post_id, **kw):
        found = real_get_post(db_, user_, post_id, **kw)
        locked.append(kw.get("for_update", False))
        if len(locked) == 1:
            # Meanwhile another request schedules it; the object read above
            # still says archived.
            db_.query(Post).filter(Post.id == post_id).update(
                {Post.status: "scheduled"}, synchronize_session=False
            )
            row = make_scheduled_post(db_, user_, found[0], conn, status="pending")
            scheduled["id"] = row.id
        return found

    monkeypatch.setattr(route.posts_service, "get_post", get_post)
    with pytest.raises(CodedHTTPException) as exc:
        route.update_post_status(
            post.id, UpdatePostStatusRequest(status="draft", expect_status="archived"),
            current_user=user, db=db,
        )
    assert exc.value.status_code == 409 and exc.value.code == POST_STATUS_CHANGED
    assert locked == [False, True]
    assert db.get(ScheduledPost, scheduled["id"]) is not None


async def test_expect_status_lets_a_draft_through(db, solo):
    from app.api.routes.posts import update_post, update_post_status
    from app.schemas.post import UpdatePostRequest, UpdatePostStatusRequest

    user, conn, _grant = solo
    post = make_post(db, user, content="a draft", status="draft", social_connection_id=conn.id)
    db.commit()
    when = datetime.now(timezone.utc) + timedelta(days=2)
    await update_post(post.id, UpdatePostRequest(event_date=when, expect_status="draft"),
                      current_user=user, db=db, session_id=None)
    update_post_status(post.id, UpdatePostStatusRequest(status="archived", expect_status="draft"),
                       current_user=user, db=db)
    db.expire_all()
    fresh = db.get(type(post), post.id)
    assert fresh.status == "archived" and fresh.event_date == when


async def test_a_failed_web_edit_keeps_the_freeze(db, solo):
    """The release rides the edit's transaction: a refused save releases nothing."""
    from fastapi import HTTPException

    from app.api.routes.posts import update_post
    from app.schemas.post import UpdatePostRequest

    user, _conn, _grant = solo
    post, _old, row = _frozen(db, solo)
    row_id = row.id
    with pytest.raises(HTTPException):
        await update_post(post.id, UpdatePostRequest(social_connection_id=uuid.uuid4()),
                          current_user=user, db=db, session_id=None)
    db.rollback()
    db.expire_all()
    assert db.get(ScheduledPost, row_id).parts_confirmed_at is not None


async def test_mcp_update_draft_does_not_release(db, fake_redis, solo):
    """(3) An AI edit is exactly what the freeze keeps out."""
    from app.mcp.tools_drafts import update_draft

    post, old, row = _frozen(db, solo, status="failed", post_status="draft")
    row_id = row.id

    await update_draft(post_id=str(post.id), parts=[{"text": "the AI changed it"}])

    row, (parts, _tail, _start) = _parts(db, row_id)
    assert row.parts_confirmed_at is not None and row.created_via == "mcp"
    assert parts == [("approved copy", [old.id])]
    assert db.get(type(post), post.id).content == "the AI changed it"


@pytest.mark.parametrize("action", ["retry", "publish-now"])
def test_web_retry_of_a_failed_row_whose_media_is_gone(db, solo, raw_client, monkeypatch, action):
    """(4) The three prod rows: the snapshot names deleted media; the owner's
    retry sends the current image instead of failing again."""
    from tests.factories import auth_headers

    user, _conn, _grant = solo
    post, old, row = _frozen(db, solo, status="failed")
    row_id = row.id
    db.delete(old)
    new = make_post_media(db, post)
    db.commit()
    monkeypatch.setattr(
        "app.tasks.publisher.publish_scheduled_post.delay",
        lambda *_args, **_kwargs: SimpleNamespace(id="fake-worker"),
    )
    headers = auth_headers(user)
    db.commit()
    if action == "retry":
        soon = (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat()
        response = raw_client.patch(f"/api/v1/scheduled-posts/{row_id}",
                                    headers=headers, json={"scheduled_at": soon})
    else:
        response = raw_client.post(f"/api/v1/scheduled-posts/{row_id}/publish-now",
                                   headers=headers)
    assert response.status_code == 200, response.text

    row, (parts, _tail, start) = _parts(db, row_id)
    _assert_released(db, row)
    assert start == 0 and parts == [("approved copy", [new.id])]


async def test_a_row_with_live_parts_keeps_its_snapshot(db, solo):
    """(5) Part 1 is live: the snapshot is its record, so a web edit leaves the
    row frozen (still the AI app's, sending the approved tail)."""
    from app.api.routes.posts import update_post
    from app.schemas.post import UpdatePostRequest

    user, _conn, _grant = solo
    post, old, row = _frozen(db, solo, status="failed", published=1)
    row_id = row.id

    await update_post(post.id, UpdatePostRequest(content="owner rewrote it"),
                      current_user=user, db=db, session_id=None)

    row, (parts, _tail, start) = _parts(db, row_id)
    assert row.parts_confirmed_at is not None and row.created_via == "mcp"
    assert start == 1
    assert parts == [("approved copy", [old.id]), ("approved tail", [])]
