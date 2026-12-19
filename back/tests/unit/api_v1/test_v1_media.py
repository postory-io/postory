"""``POST /api/v1/media`` and ``/attach``: a presigned R2 PUT,
then the attach that confirms the object and re-runs the platform rule — and
the archive chip for an API-key delivery. R2 is a dict (``store``)."""

from __future__ import annotations

import httpx
import pytest

from app.mcp import ratelimit
from app.models.post_media import PostMedia
from app.models.publish_task import PublishTask
from app.services import api_keys, media_upload_events
from app.services.x_data.provenance import stamp_content_page
from tests.factories import make_post, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._media_support import store  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db


async def _post(app, path: str, key: str, json=None) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        return await client.post(path, headers={"Authorization": f"Bearer {key}"}, json=json)


@pytest.fixture()
def presigned(monkeypatch):
    monkeypatch.setattr(
        "app.services.r2_storage.generate_presigned_upload_url",
        lambda key, content_type, expires_in=3600: f"https://r2.invalid/{key}",
    )


async def test_presign_then_attach_puts_the_file_on_its_part(fastapi_app, db, fake_redis, store, presigned, monkeypatch):
    user = make_user(db)
    make_x_connection(db, user, platform_user_id="1", platform_username="me")
    _, key = api_keys.create_key(db, user, name="uploader", scopes=[])
    post = make_post(db, user, content="with a picture")
    takes = []
    real = ratelimit.take
    monkeypatch.setattr(ratelimit, "take", lambda *a, **kw: (takes.append(a[1]), real(*a, **kw))[1])

    started = await _post(fastapi_app, "/api/v1/media", key, {
        "post_id": str(post.id), "file_name": "cat.png", "mime_type": "image/png", "file_size": 2048,
    })
    assert started.status_code == 201, started.text
    body = started.json()
    assert body["upload"]["method"] == "PUT" and body["upload"]["headers"] == {"Content-Type": "image/png"}
    row = db.get(PostMedia, body["media_id"])
    assert row.status == "pending"

    # Not uploaded yet: the attach refuses and keeps the row for a retry.
    early = await _post(fastapi_app, f"/api/v1/media/{body['media_id']}/attach", key)
    assert early.status_code == 410, early.text

    store["objects"][row.r2_key] = 1500  # the client's PUT
    attached = await _post(fastapi_app, f"/api/v1/media/{body['media_id']}/attach", key)
    assert attached.status_code == 200, attached.text
    assert attached.json()["media"]["part"] == 1
    db.expire_all()
    row = db.get(PostMedia, body["media_id"])
    assert (row.status, row.file_size) == ("uploaded", 1500)
    assert takes.count(ratelimit.RateClass.MEDIA) == 1


async def test_presign_refuses_what_the_platform_cannot_take(fastapi_app, db, fake_redis, store, presigned, monkeypatch):
    # A video's facts are read from R2 by range: no storage call in a test.
    monkeypatch.setattr("app.services.media_video.inspect_upload", lambda media, size: False)
    user = make_user(db)
    make_x_connection(db, user, platform_user_id="1", platform_username="me")
    _, key = api_keys.create_key(db, user, name="uploader", scopes=[])
    post = make_post(db, user, content="two videos")
    first = (await _post(fastapi_app, "/api/v1/media", key, {
        "post_id": str(post.id), "file_name": "a.mp4", "mime_type": "video/mp4", "file_size": 4096,
    })).json()
    store["objects"][db.get(PostMedia, first["media_id"]).r2_key] = 4096
    assert (await _post(fastapi_app, f"/api/v1/media/{first['media_id']}/attach", key)).status_code == 200

    second = await _post(fastapi_app, "/api/v1/media", key, {
        "post_id": str(post.id), "file_name": "b.mp4", "mime_type": "video/mp4", "file_size": 4096,
    })

    assert second.status_code == 422 and second.json()["code"] == "validation_failed"
    # A full part: free it, its routes named for this draft.
    assert second.json()["hint_id"] == "media_free_part"
    assert f"/api/v1/drafts/{post.id}/media/" in second.json()["hint"] and "{" not in second.json()["hint"]
    assert db.query(PostMedia).filter(PostMedia.post_id == post.id).count() == 1


async def test_a_file_the_network_refuses_leaves_the_library_as_it_was(
    fastapi_app, db, fake_redis, store, presigned, monkeypatch,
):
    """A six-minute video on Threads: refused at the attach with a new-file hint
    naming this draft's routes, and its library copy removed."""
    from app.models.media_asset import MediaAsset
    from app.services.plan_limits.storage import library_used
    from tests.factories import make_connection

    def six_minutes(media, size):
        media.frame_rate, media.width, media.duration_seconds = 30.0, 320, 360.0
        return False

    monkeypatch.setattr("app.services.media_video.inspect_upload", six_minutes)
    user = make_user(db)
    threads = make_connection(db, user, platform="threads")
    _, key = api_keys.create_key(db, user, name="uploader", scopes=[])
    post = make_post(db, user, content="a clip", social_connection_id=threads.id)
    before = library_used(db, user.id)
    started = (await _post(fastapi_app, "/api/v1/media", key, {
        "post_id": str(post.id), "file_name": "clip.mp4", "mime_type": "video/mp4", "file_size": 4096,
    })).json()
    store["objects"][db.get(PostMedia, started["media_id"]).r2_key] = 4096

    refused = await _post(fastapi_app, f"/api/v1/media/{started['media_id']}/attach", key)

    body = refused.json()
    assert refused.status_code == 422 and body["issues"][0]["code"] == "video_too_long"
    assert body["hint_id"] == "media_file_unfit" and "{" not in body["hint"]
    assert "GET /api/v1/platforms/threads/rules" in body["hint"]
    assert f"POST /api/v1/drafts/{post.id}/media/from-url" in body["hint"]
    db.expire_all()
    assert db.query(PostMedia).filter(PostMedia.post_id == post.id).count() == 0
    assert db.query(MediaAsset).filter(MediaAsset.user_id == user.id, MediaAsset.deleted_at.is_(None)).count() == 0
    assert library_used(db, user.id) == before


async def test_an_unsupported_type_is_a_422_before_anything(fastapi_app, db, fake_redis):
    user = make_user(db)
    _, key = api_keys.create_key(db, user, name="uploader", scopes=[])
    post = make_post(db, user, content="x")

    response = await _post(fastapi_app, "/api/v1/media", key, {
        "post_id": str(post.id), "file_name": "a.heic", "mime_type": "image/heic", "file_size": 10,
    })

    assert response.status_code == 422 and response.json()["code"] == "validation_failed"


async def test_presign_and_attach_report_the_upload_events(fastapi_app, db, fake_redis, store, presigned, monkeypatch):
    """An API upload reaches the weekly upload metrics as the web's do —
    surface ``api``, a refusal by its status and code (an empty file; the platform rule)."""
    monkeypatch.setattr("app.services.media_video.inspect_upload", lambda media, size: False)
    sent: list[tuple[str, dict]] = []
    monkeypatch.setattr(media_upload_events, "capture", lambda **kw: sent.append((kw["event"], kw["properties"])))
    user = make_user(db)
    make_x_connection(db, user, platform_user_id="1", platform_username="me")
    _, key = api_keys.create_key(db, user, name="uploader", scopes=[])
    post = make_post(db, user, content="a video")

    async def presign():
        return await _post(fastapi_app, "/api/v1/media", key, {
            "post_id": str(post.id), "file_name": "a.mp4", "mime_type": "video/mp4", "file_size": 4096,
        })

    empty = (await presign()).json()
    store["objects"][db.get(PostMedia, empty["media_id"]).r2_key] = 0  # an empty PUT
    refused = await _post(fastapi_app, f"/api/v1/media/{empty['media_id']}/attach", key)
    assert refused.status_code == 422, refused.text
    good = (await presign()).json()
    store["objects"][db.get(PostMedia, good["media_id"]).r2_key] = 4096
    assert (await _post(fastapi_app, f"/api/v1/media/{good['media_id']}/attach", key)).status_code == 200
    assert (await presign()).status_code == 422  # X takes one video a post

    assert [(name, p["surface"], p["outcome"], p.get("refusal_code") or p.get("failure_code"),
             p["upload_id"] and str(p["upload_id"]))
            for name, p in sent] == [
        ("media_upload_requested", "api", "presigned", None, empty["media_id"]),
        ("media_upload_confirmed", "api", "failed", "422:empty_file", empty["media_id"]),
        ("media_upload_requested", "api", "presigned", None, good["media_id"]),
        ("media_upload_confirmed", "api", "ok", None, good["media_id"]),
        ("media_upload_requested", "api", "refused", "422:validation_failed", None),
    ]
    assert sent[3][1]["media_type"] == "video" and sent[3][1]["size_bytes"] == 4096



async def test_presign_counts_a_refusal_of_the_post_itself(fastapi_app, db, fake_redis, store, presigned, monkeypatch):
    """An unknown post (404) or one that is no editable draft (409) is
    a refused upload request too, so the per-surface rate counts it."""
    import uuid

    sent: list[tuple[str, dict]] = []
    monkeypatch.setattr(media_upload_events, "capture", lambda **kw: sent.append((kw["event"], kw["properties"])))
    user = make_user(db)
    make_x_connection(db, user, platform_user_id="1", platform_username="me")
    _, key = api_keys.create_key(db, user, name="uploader", scopes=[])
    scheduled = make_post(db, user, content="queued", status="scheduled")

    async def presign(post_id):
        return await _post(fastapi_app, "/api/v1/media", key, {
            "post_id": str(post_id), "file_name": "a.png", "mime_type": "image/png", "file_size": 2048,
        })

    unknown = await presign(uuid.uuid4())
    locked = await presign(scheduled.id)

    assert unknown.status_code == 404 and locked.status_code == 409, (unknown.text, locked.text)
    assert [(name, p["surface"], p["outcome"], p.get("refusal_code")) for name, p in sent] == [
        ("media_upload_requested", "api", "refused", "404"),  # the service's plain 404: status alone
        ("media_upload_requested", "api", "refused", "409:conflict"),
    ]
    assert db.query(PostMedia).count() == 0

def test_the_archive_chip_carries_an_api_delivery(db):
    user = make_user(db)
    connection = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    post = make_post(db, user, content="sent by a script")
    db.add(PublishTask(
        user_id=user.id, post_id=post.id, social_connection_id=connection.id, platform="x",
        status="success", platform_post_id="777", created_via="api",
    ))
    db.flush()
    page = {"items": [{"id": "777"}, {"id": "778"}]}

    stamp_content_page(db, connection, "posts", page)

    assert page["items"][0]["created_via"] == "api"
    assert "created_via" not in page["items"][1]
