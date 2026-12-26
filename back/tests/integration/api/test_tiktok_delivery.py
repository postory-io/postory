"""TikTok sent from the post's own settings: the choices it needs, the verified pull and the resumed settlement."""
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import UUID

import httpx
import pytest

from app.config import settings
from app.models.scheduled_post import ScheduledPost
from app.services.connectors.tiktok import API
from app.tasks.publisher import publish_scheduled_post
from tests.factories import auth_headers, make_connection, make_paid_user, make_post, make_post_media
from tests.factories.credits import make_credit_purchase
from tests.support.fakes.r2 import r2  # noqa: F401
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.factories.adk_sessions import fake_adk, make_session_state  # noqa: F401
from tests.integration.api.test_chat_photo_turns import dispatched, _graph_dispatch, send, runner_writes_user_event  # noqa: F401


@pytest.fixture
def setup(db):
    user = make_paid_user(db, plan="pro")
    make_credit_purchase(db, user)
    conn = make_connection(db, user, platform="tiktok", granted_scopes="video.upload video.publish",
                           platform_auth_meta=json.dumps({"sandbox": settings.tiktok_use_sandbox}),
                           token_expires_at=datetime.now(timezone.utc) + timedelta(hours=8))
    post = make_post(db, user, content="original", social_connection_id=conn.id)
    media = make_post_media(db, post, media_type="video", duration_seconds=5, mime_type="video/mp4")
    db.commit()
    return user, conn, post, media


def api_response(data):
    return httpx.Response(200, json={"data": data, "error": {"code": "ok"}})


def creator(mock_http, **overrides):
    data = {"creator_username": "creator", "creator_nickname": "Creator", "creator_avatar_url": "",
            "privacy_level_options": ["SELF_ONLY"], "comment_disabled": False, "duet_disabled": True,
            "stitch_disabled": True, "max_video_post_duration_sec": 60}
    return mock_http.post(API + "/post/publish/creator_info/query/").mock(return_value=api_response({**data, **overrides}))


def ask(client, setup, *, hours=3):
    """The post put on the schedule as the composer does it."""
    user, conn, post, _ = setup
    when = (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()
    return client.post("/api/v1/scheduled-posts/", headers=auth_headers(user), json={
        "post_id": str(post.id), "entries": [{"social_connection_id": str(conn.id), "scheduled_at": when}]})


def choose(db, setup, **options):
    _user, conn, post, _file = setup
    post.per_connection_settings = {str(conn.id): options}
    db.commit()


def queued(client, db, setup, **options):
    """A delivery the scheduler just claimed, its post set up with ``options``."""
    _user, conn, post, _file = setup
    choose(db, setup, **options)
    response = ask(client, setup)
    assert response.status_code == 201, response.text
    row = db.query(ScheduledPost).filter_by(post_id=post.id, social_connection_id=conn.id, status="pending").one()
    row.scheduled_at = datetime.now(timezone.utc)
    row.status = "publishing"
    db.commit()
    return row


def test_a_post_goes_out_with_the_choices_its_owner_made_last_time(client, db, setup, mock_http):
    """Nothing chosen yet: the audience is asked for, once. From then on every post starts at the last choice,
    and a post already queued keeps what it was queued with."""
    user, conn, post, _file = setup
    headers = auth_headers(user)
    first = ask(client, setup)
    assert first.status_code == 400 and first.json()["code"] == "setting_required", first.text
    assert not db.query(ScheduledPost).filter_by(post_id=post.id).count()
    choose(db, setup, privacy_level="PUBLIC_TO_EVERYONE", allow_comment=True, brand_organic_toggle=True)
    assert ask(client, setup).status_code == 201
    prefs = client.get(f"/api/accounts/{conn.id}/publish-prefs", headers=headers).json()
    # The disclosure is this post's fact, never the account's habit.
    assert prefs["last_settings"] == {"privacy_level": "PUBLIC_TO_EVERYONE", "allow_comment": True}

    later = make_post(db, user, content="the next one", social_connection_id=conn.id)
    make_post_media(db, later, media_type="video", duration_seconds=5, mime_type="video/mp4")
    db.commit()
    assert ask(client, (user, conn, later, None), hours=6).status_code == 201
    db.refresh(later)
    assert later.per_connection_settings[str(conn.id)] == {"privacy_level": "PUBLIC_TO_EVERYONE", "allow_comment": True}

    third = make_post(db, user, content="for friends", social_connection_id=conn.id)
    make_post_media(db, third, media_type="video", duration_seconds=5, mime_type="video/mp4")
    choose(db, (user, conn, third, None), privacy_level="MUTUAL_FOLLOW_FRIENDS", allow_comment=False)
    assert ask(client, (user, conn, third, None), hours=9).status_code == 201
    db.refresh(later)
    assert later.per_connection_settings[str(conn.id)]["privacy_level"] == "PUBLIC_TO_EVERYONE"
    prefs = client.get(f"/api/accounts/{conn.id}/publish-prefs", headers=headers).json()
    assert prefs["last_settings"] == {"privacy_level": "MUTUAL_FOLLOW_FRIENDS", "allow_comment": False}


@pytest.mark.parametrize("options,scopes,status,code", [
    ({"privacy_level": "SELF_ONLY", "brand_content_toggle": True}, "video.upload video.publish", 400, "branded_content_private"),
    ({"privacy_level": "SELF_ONLY"}, "video.upload", 409, "tiktok_publish_scope_missing"),
    ({"post_mode": "MEDIA_UPLOAD"}, "video.upload", 201, None),  # the inbox needs no audience
])
def test_what_tiktok_would_refuse_is_said_before_it_is_queued(client, db, setup, options, scopes, status, code):
    _user, conn, _post, _file = setup
    conn.granted_scopes = scopes
    choose(db, setup, **options)
    response = ask(client, setup)
    assert (response.status_code, response.json().get("code")) == (status, code), response.text


def test_the_composer_reads_what_the_account_allows(client, db, setup, mock_http):
    user, conn, _post, _file = setup
    creator(mock_http, privacy_level_options=["PUBLIC_TO_EVERYONE", "SELF_ONLY"])
    route = f"/api/accounts/tiktok/{conn.id}/creator"
    assert client.get(route).status_code == 401
    assert client.get(route, headers=auth_headers(make_paid_user(db, plan="pro"))).status_code == 404
    answer = client.get(route, headers=auth_headers(user)).json()
    assert [o["value"] for o in answer["options"]] == ["PUBLIC_TO_EVERYONE", "SELF_ONLY"]
    assert answer["creator"]["nickname"] == "Creator" and answer["creator"]["duet_disabled"]


def test_what_the_account_no_longer_allows_goes_out_off(client, db, setup, mock_http, monkeypatch):
    """Duet picked while the account allowed it: sent off. An audience it dropped is never replaced: refused."""
    monkeypatch.setattr(settings, "frontend_url", "https://postory.io")
    creator(mock_http)
    init = mock_http.post(API + "/post/publish/video/init/").mock(return_value=api_response({"publish_id": "t"}))
    mock_http.post(API + "/post/publish/status/fetch/").mock(return_value=api_response({"status": "PROCESSING_DOWNLOAD"}))
    row = queued(client, db, setup, privacy_level="SELF_ONLY", allow_comment=True, allow_duet=True)
    publish_scheduled_post.apply(args=[str(row.id)]).get()
    sent = json.loads(init.calls.last.request.content)["post_info"]
    assert not sent["disable_comment"] and sent["disable_duet"] and sent["disable_stitch"]

    user, conn, _post, _file = setup
    other = make_post(db, user, content="public", social_connection_id=conn.id)
    make_post_media(db, other, media_type="video", duration_seconds=5, mime_type="video/mp4")
    row = queued(client, db, (user, conn, other, None), privacy_level="PUBLIC_TO_EVERYONE")
    publish_scheduled_post.apply(args=[str(row.id)]).get()
    db.refresh(row)
    assert (row.status, row.media_reason) == ("failed", "tiktok_privacy_changed"), row.last_error
    assert init.call_count == 1


@pytest.mark.parametrize("then", ["id", "dead_grant", "timeout"])
def test_public_post_waits_for_its_public_id_and_never_fails(client, db, setup, mock_http, monkeypatch, then):
    """TikTok says PUBLISH_COMPLETE before its moderation names the public id: the link is waited for, bounded."""
    from app.services.publish import tiktok_delivery

    user, conn, post, file = setup
    conn.platform_username = "creator"
    db.commit()
    creator(mock_http, privacy_level_options=["PUBLIC_TO_EVERYONE", "SELF_ONLY"])
    monkeypatch.setattr(settings, "frontend_url", "https://postory.io")
    row = queued(client, db, setup, privacy_level="PUBLIC_TO_EVERYONE")
    init = mock_http.post(API + "/post/publish/video/init/").mock(return_value=api_response({"publish_id": "transfer"}))
    dead = httpx.Response(401, json={"error": {"code": "access_token_invalid"}})
    mock_http.post(API + "/post/publish/status/fetch/").mock(side_effect=[
        api_response({"status": "PUBLISH_COMPLETE"}),
        dead if then == "dead_grant" else api_response({"status": "PUBLISH_COMPLETE", "publicaly_available_post_id": [42]})])
    publish_scheduled_post.apply(args=[str(row.id)]).get()
    db.refresh(row)
    assert row.status == "publishing" and row.next_part_at, row.last_error
    assert row.confirmed_settings["tiktok_state"]["phase"] == "live"
    if then == "timeout":
        monkeypatch.setattr(tiktok_delivery, "PUBLIC_ID_WAIT_SECONDS", 0)
    row.next_part_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    row.continuation_attempts = 1
    db.commit()
    publish_scheduled_post.apply(args=[str(row.id)], kwargs={"generation": 1, "part_index": 0}).get()
    db.refresh(row)
    assert row.status == "published" and row.published_part_count == 1, row.last_error
    assert row.platform_post_url == ("https://www.tiktok.com/@creator/video/42" if then == "id" else None)
    assert init.call_count == 1


def test_photos_go_out_in_the_posts_order_with_its_cover_and_title(client, db, setup, mock_http, monkeypatch):
    user, conn, post, video = setup
    db.delete(video)
    a, b = [make_post_media(db, post, position=i, mime_type="image/jpeg") for i in (1, 0)]
    creator(mock_http)
    monkeypatch.setattr(settings, "frontend_url", "https://postory.io")
    row = queued(client, db, setup, privacy_level="SELF_ONLY", photo_cover_index=1, is_aigc=True, photo_title="Cover title")
    card = client.get(f"/api/v1/scheduled-posts/{row.id}", headers=auth_headers(user))
    assert card.status_code == 200, card.text
    # The card keeps the delivered order and marks the cover; it never moves the cover to the front.
    assert [m["id"] for m in card.json()["post_media"]] == [str(b.id), str(a.id)]
    assert card.json()["photo_cover_media_id"] == str(a.id) and not card.json()["tiktok_inbox"]
    init = mock_http.post(API + "/post/publish/content/init/").mock(return_value=api_response({"publish_id": "photos"}))
    mock_http.post(API + "/post/publish/status/fetch/").mock(return_value=api_response({"status": "PUBLISH_COMPLETE", "publicaly_available_post_id": [123]}))
    publish_scheduled_post.apply(args=[str(row.id)]).get()
    db.refresh(row)
    assert row.status == "published", row.last_error
    payload = json.loads(init.calls.last.request.content)
    assert payload["is_aigc"] and payload["post_info"]["title"] == "Cover title"
    assert payload["source_info"]["photo_cover_index"] == 1
    assert str(b.id) in payload["source_info"]["photo_images"][0]
    assert row.platform_post_url.endswith("/photo/123")
    card = client.get(f"/api/v1/scheduled-posts/{row.id}", headers=auth_headers(user)).json()
    assert card["photo_cover_media_id"] == str(a.id)


def test_a_delivery_confirmed_on_the_old_page_still_goes_out(client, db, setup, mock_http, monkeypatch):
    """Rows approved before 2026-12-25 hold their choices in ``confirmed_settings["tiktok"]`` and a frozen part."""
    _user, _conn, _post, file = setup
    creator(mock_http)
    monkeypatch.setattr(settings, "frontend_url", "https://postory.io")
    row = queued(client, db, setup, privacy_level="SELF_ONLY")
    options = {"post_type": "video", "post_mode": "DIRECT_POST", "privacy_level": "SELF_ONLY", "allow_comment": True}
    row.resolved_parts = [{"text": "as approved", "media_ids": [str(file.id)], "network_settings": options}]
    row.parts_confirmed_at = datetime.now(timezone.utc)
    row.confirmed_settings = {"tiktok": {"options": options, "media": [str(file.id)], "caption": "as approved",
                                         "photo_title": "", "version": "0" * 64},
                              "community_id": None, "share_with_followers": True}
    db.commit()
    init = mock_http.post(API + "/post/publish/video/init/").mock(return_value=api_response({"publish_id": "t"}))
    mock_http.post(API + "/post/publish/status/fetch/").mock(return_value=api_response({"status": "PUBLISH_COMPLETE"}))
    publish_scheduled_post.apply(args=[str(row.id)]).get()
    db.refresh(row)
    assert row.status == "published", row.last_error
    sent = json.loads(init.calls.last.request.content)["post_info"]
    assert sent["title"] == "as approved" and not sent["disable_comment"]


def test_publish_now_sends_the_video_and_settles_its_task(client, db, setup, mock_http, monkeypatch):
    from app.models.publish_task import PublishTask
    from app.services.publish import batch as publish_batch
    from app.tasks.publisher import publish_post_task

    user, conn, post, file = setup
    conn.platform_username = "creator"
    choose(db, setup, privacy_level="PUBLIC_TO_EVERYONE", allow_comment=True)
    creator(mock_http, privacy_level_options=["PUBLIC_TO_EVERYONE"])
    monkeypatch.setattr(settings, "frontend_url", "https://postory.io")
    calls = []
    monkeypatch.setattr(publish_batch.publish_post_task, "delay",
                        lambda **kwargs: calls.append(kwargs) or SimpleNamespace(id="celery-1"))
    monkeypatch.setattr(publish_batch, "try_acquire_publish_task", lambda *_args: True)
    response = client.post("/api/publish-tasks/batch", headers=auth_headers(user), json={
        "post_id": str(post.id), "connection_ids": [str(conn.id)]})
    assert response.status_code == 200, response.text
    task = db.query(PublishTask).filter_by(post_id=post.id).one()
    init = mock_http.post(API + "/post/publish/video/init/").mock(return_value=api_response({"publish_id": "now"}))
    mock_http.post(API + "/post/publish/status/fetch/").mock(side_effect=[
        api_response({"status": "PROCESSING_DOWNLOAD"}),
        api_response({"status": "PUBLISH_COMPLETE", "publicaly_available_post_id": [7]})])
    publish_post_task.apply(kwargs=calls[0]).get()
    db.refresh(task)
    assert task.status == "publishing" and task.next_part_at, task.error
    # TikTok pulls the file meanwhile, by a link this delivery signed.
    from unittest.mock import Mock

    storage = Mock()
    storage.head_object.return_value = {"ContentLength": file.file_size}
    monkeypatch.setattr("app.api.routes.tiktok_media.get_r2_client", lambda: storage)
    url = urlsplit(json.loads(init.calls.last.request.content)["source_info"]["video_url"])
    path = url.path + "?" + url.query
    assert client.head(path).status_code == 200
    task.next_part_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    task.continuation_attempts = 1
    db.commit()
    publish_post_task.apply(kwargs={**calls[0], "generation": 1, "part_index": 0}).get()
    db.refresh(task)
    assert task.status == "success", task.error
    assert init.call_count == 1 and task.platform_post_url == "https://www.tiktok.com/@creator/video/7"
    assert client.head(path).status_code == 404


def test_chat_gallery_video_asks_who_can_view_it_then_schedules(client, db, setup, mock_http, r2, fake_adk, fake_redis, dispatched):
    from app.agents.graph.pipeline.chat_photos import plan_reads
    from app.agents.graph.pipeline.photo_notes import photos_planner_block
    from app.agents.graph.schedule_finalize import result_line
    from app.models.chat_attachment import ChatAttachment
    from app.services import studio_actions, studio_publish
    from app.services.networks.registry import acting_for
    from app.services.sessions.messages import invalidate_messages_cache
    from app.services.chat_attachments.attach import attach_chat_photo
    from tests.integration.api.test_chat_attachments_library import library_file

    user, connection, draft, previous = setup
    db.delete(previous)
    asset = library_file(db, r2, user, b"video fixture", mime="video/mp4", media_type="video")
    asset.duration_seconds = 4
    db.commit()
    headers = auth_headers(user)
    picked = client.post("/api/chat-attachments/from-library", headers=headers, json={"asset_id": str(asset.id)})
    assert picked.status_code == 200, picked.text
    attachment_id = UUID(picked.json()["id"])
    sid = fake_adk.seed(user.id, state=make_session_state())
    message = "Write a TikTok caption for my pottery video and suggest a time tomorrow."
    sent = send(client, sid, headers, message=message, attachment_ids=[str(attachment_id)], client_turn_id="film-1")
    assert sent.status_code == 200, sent.text
    runner_writes_user_event(fake_adk, user.id, sid, message)
    invalidate_messages_cache(sid)
    bubble = client.get(f"/api/sessions/{sid}", headers=headers).json()["messages"][0]
    assert bubble["attachments"][0]["media_type"] == "video"
    state = fake_adk.raw_state(user.id, sid)
    state["_turn_meta"] = {"photos": [str(attachment_id)]}
    assert plan_reads(state, [1])[0] == []
    assert "Attached video" in photos_planner_block(state)
    attachment = db.get(ChatAttachment, attachment_id)
    media = attach_chat_photo(db, user, draft.id, attachment, number=1, platform="tiktok")
    assert media.asset_id == asset.id and media.r2_key == asset.r2_key == attachment.r2_key
    assert media.duration_seconds == 4
    when = datetime.now(timezone.utc) + timedelta(hours=1)
    with acting_for(user):  # The actual run_agent guest/admin/reviewer context.
        actions = studio_actions.schedule(db, user, draft, [connection.id], when)
    assert len(actions) == 1 and "setting_required" in actions[0].issues, actions
    assert result_line({}, actions[0].as_dict(), False)
    with acting_for(user):
        results = studio_publish.publish(db, user, draft, [connection.id])
    assert [r.issues for r in results] == [["setting_required"]]
    assert not db.query(ScheduledPost).filter_by(post_id=draft.id).count()
    choose(db, (user, connection, draft, None), privacy_level="SELF_ONLY")
    with acting_for(user):
        actions = studio_actions.schedule(db, user, draft, [connection.id], when)
    assert [a.ok for a in actions] == [True], actions
    assert db.query(ScheduledPost).filter_by(post_id=draft.id).count() == 1


@pytest.mark.parametrize("mime,side,sent,mime_sent", [
    ("image/png", (600, 800), (600, 800), "image/jpeg"),       # TikTok takes no PNG
    ("image/jpeg", (3024, 4032), (1080, 1440), "image/jpeg"),  # nor a photo past 1080p
    ("image/webp", (1080, 1920), (1080, 1920), "image/webp"),  # as it is
])
def test_photos_reach_tiktok_in_a_form_it_takes(client, db, setup, mock_http, monkeypatch, mime, side, sent, mime_sent):
    import io
    from unittest.mock import Mock

    from PIL import Image

    from app.services.publish.tiktok_delivery import transfer_url

    user, conn, post, video = setup
    db.delete(video)
    photo = make_post_media(db, post, mime_type=mime)
    db.commit()
    monkeypatch.setattr(settings, "frontend_url", "https://postory.io")
    row = queued(client, db, setup, privacy_level="SELF_ONLY")
    # What the send leaves on the row before TikTok pulls: the files it named.
    row.confirmed_settings = {"tiktok_state": {"phase": "processing", "media": {str(photo.id): None}}}
    db.commit()
    stored = io.BytesIO()
    Image.new("RGB", side, "teal").save(stored, mime.split("/")[1].upper())
    storage = Mock()
    storage.get_object.side_effect = lambda **_: {"Body": io.BytesIO(stored.getvalue())}
    monkeypatch.setattr("app.api.routes.tiktok_media.get_r2_client", lambda: storage)
    url = urlsplit(transfer_url(row, photo))
    got = client.get(url.path + "?" + url.query)
    assert got.status_code == 200 and got.headers["content-type"] == mime_sent
    with Image.open(io.BytesIO(got.content)) as image:
        assert image.size == sent and image.format == mime_sent.split("/")[1].upper()
    head = client.head(url.path + "?" + url.query)
    assert head.status_code == 200 and head.headers["content-length"] == str(len(got.content))
