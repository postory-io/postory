"""The web consent gate, verified pull and resumed TikTok settlement."""
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import UUID, uuid4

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


def test_only_creator_session_can_approve_current_draft(client, db, setup, mock_http):
    user, conn, post, file = setup
    route = f"/api/posts/{post.id}/tiktok/{conn.id}"
    headers = auth_headers(user)
    lookup = creator(mock_http)
    assert client.get(route + "/preview").status_code == 401
    another = make_paid_user(db, plan="pro")  # TikTok is open to them, this post is not theirs
    assert client.get(route + "/preview", headers=auth_headers(another)).status_code == 404
    response = client.get(route + "/preview", headers=headers)
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["media"][0]["id"] == str(file.id)
    body = {"version": preview["version"], "caption": "edited", "media_ids": [str(file.id)],
            "options": {"post_type": "video"}, "music_consent": True, "idempotency_key": str(uuid4())}
    response = client.post(route + "/confirm", headers=headers, json=body)
    assert response.status_code == 422, response.text
    body["options"].update(privacy_level="SELF_ONLY", allow_duet=True)
    assert client.post(route + "/confirm", headers=headers, json=body).status_code == 422
    post.content = "changed after preview"
    db.commit()
    body["options"]["allow_duet"] = False
    response = client.post(route + "/confirm", headers=headers, json=body)
    assert (response.status_code, response.json()["code"]) == (409, "tiktok_preview_changed")
    assert not db.query(ScheduledPost).filter_by(post_id=post.id).count()
    assert lookup.called


def test_photo_order_cover_time_and_creator_settings_are_bound(client, db, setup, mock_http, monkeypatch):
    user, conn, post, video = setup
    db.delete(video)
    a, b = [make_post_media(db, post, position=i, mime_type="image/jpeg") for i in (0, 1)]
    db.commit()
    route = f"/api/posts/{post.id}/tiktok/{conn.id}"
    headers = auth_headers(user)
    creator(mock_http)
    when = (datetime.now(timezone.utc) + timedelta(hours=4)).isoformat()
    suggested = client.post("/api/v1/scheduled-posts/", headers=headers, json={"post_id": str(post.id),
                             "entries": [{"social_connection_id": str(conn.id), "scheduled_at": when}]})
    assert suggested.status_code == 409, suggested.text
    assert suggested.json()["code"] == "tiktok_consent_required" and "at=" in suggested.json()["preview_url"]
    from app.services.publish.preflight import preflight
    issue = preflight(db, user, post, conn, scheduled_at=datetime.fromisoformat(when)).issues[0].to_dict()
    assert issue["preview_url"] == suggested.json()["preview_url"]
    preview = client.get(route + "/preview", headers=headers).json()
    body = {"version": preview["version"], "caption": "gallery", "media_ids": [str(b.id), str(a.id)],
            "photo_title": "Cover title",
            "options": {"post_type": "photo", "privacy_level": "SELF_ONLY", "photo_cover_index": 1, "is_aigc": True},
            "music_consent": True, "scheduled_at": when, "idempotency_key": str(uuid4())}
    sent = client.post(route + "/confirm", headers=headers, json=body)
    assert sent.status_code == 200, sent.text
    row = db.get(ScheduledPost, UUID(sent.json()["delivery_id"]))
    card = client.get(f"/api/v1/scheduled-posts/{row.id}", headers=headers)
    assert card.status_code == 200, card.text
    # The card keeps the delivered order and marks the cover; it never moves the cover to the front.
    assert [m["id"] for m in card.json()["post_media"]] == [str(b.id), str(a.id)]
    assert card.json()["photo_cover_media_id"] == str(a.id) and not card.json()["tiktok_inbox"]
    assert row.confirmed_settings["tiktok"]["media"] == [str(b.id), str(a.id)]
    preview = client.get(route + "/preview", headers=headers).json()
    body.update(scheduled_at=None, idempotency_key=str(uuid4()), previous_delivery=preview["previous_delivery"])
    now = client.post(route + "/confirm", headers=headers, json=body)
    assert now.status_code == 200, now.text
    db.refresh(row)
    assert row.status == "cancelled"
    replacement = db.get(ScheduledPost, UUID(now.json()["delivery_id"]))
    replacement.status = "publishing"
    db.commit()
    monkeypatch.setattr(settings, "frontend_url", "https://postory.io")
    init = mock_http.post(API + "/post/publish/content/init/").mock(return_value=api_response({"publish_id": "photos"}))
    mock_http.post(API + "/post/publish/status/fetch/").mock(return_value=api_response({"status": "PUBLISH_COMPLETE", "publicaly_available_post_id": [123]}))
    publish_scheduled_post.apply(args=[str(replacement.id)]).get()
    db.refresh(replacement)
    assert replacement.status == "published", replacement.last_error
    payload = json.loads(init.calls.last.request.content)
    assert payload["is_aigc"] and payload["post_info"]["title"] == "Cover title"
    assert payload["source_info"]["photo_cover_index"] == 1
    assert str(b.id) in payload["source_info"]["photo_images"][0]
    assert replacement.platform_post_url.endswith("/photo/123")


def test_chat_gallery_video_to_draft_and_creator_preview(client, db, setup, mock_http, r2, fake_adk, fake_redis, dispatched):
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
    assert len(actions) == 1 and actions[0].code == "tiktok_consent_required", actions
    line = result_line({}, actions[0].as_dict(), False)
    assert actions[0].params["preview_url"] in line and "at=" in line
    with acting_for(user):
        results, offer = studio_publish.offer(db, user, draft, [connection.id])
    assert results[0].code == "tiktok_consent_required" and offer is None
    creator(mock_http)
    preview = client.get(f"/api/posts/{draft.id}/tiktok/{connection.id}/preview", headers=headers)
    assert preview.status_code == 200 and preview.json()["media"][0]["id"] == str(media.id)
    assert not db.query(ScheduledPost).filter_by(post_id=draft.id).count()


def test_mutated_gallery_version_requires_fresh_creator_confirmation(client, db, setup, mock_http, r2):
    from tests.integration.api.test_chat_attachments_library import library_file

    user, conn, post, file = setup
    gallery = library_file(db, r2, user, b"stored", mime="video/mp4", media_type="video")
    gallery.content_etag = "v1"
    file.asset_id, file.r2_key, file.public_url = gallery.id, gallery.r2_key, gallery.public_url
    db.commit()
    headers = auth_headers(user)
    route = f"/api/posts/{post.id}/tiktok/{conn.id}"
    creator(mock_http)
    before = client.get(route + "/preview", headers=headers).json()["version"]
    gallery.content_etag = "v2"
    db.commit()
    confirmed = client.post(route + "/confirm", headers=headers, json={
        "version": before, "caption": "final", "media_ids": [str(file.id)], "music_consent": True,
        "options": {"post_mode": "MEDIA_UPLOAD"}, "idempotency_key": str(uuid4()),
    })
    assert confirmed.status_code == 409 and confirmed.json()["code"] == "tiktok_preview_changed"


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
    creator(mock_http)
    monkeypatch.setattr(settings, "frontend_url", "https://postory.io")
    route, headers = f"/api/posts/{post.id}/tiktok/{conn.id}", auth_headers(user)
    version = client.get(route + "/preview", headers=headers).json()["version"]
    confirmed = client.post(route + "/confirm", headers=headers, json={
        "version": version, "caption": "a photo", "media_ids": [str(photo.id)], "music_consent": True,
        "options": {"post_type": "photo", "privacy_level": "SELF_ONLY"}, "idempotency_key": str(uuid4())})
    assert confirmed.status_code == 200, confirmed.text
    row = db.get(ScheduledPost, UUID(confirmed.json()["delivery_id"]))
    row.status = "publishing"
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
